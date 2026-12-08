//! Windows capture — Media Foundation source reader in asynchronous mode, compressed MJPG samples as is. The format is
//! chosen once (the native MJPG format matching the requested width, height and fps).
//!
//! Each camera has a thread of its own: it initializes COM there as multithreaded (MTA) and makes every Media
//! Foundation call for the camera, so the calling thread's COM is not touched and any thread may open and read. A read
//! asks that thread for one sample and waits for the reply with a time limit (`Capture::read_sample_timeout`).

use std::sync::{mpsc, Once};
use std::thread;
use std::time::{Duration, Instant};

use windows::core::{implement, Ref, GUID, HRESULT};
use windows::Win32::Media::MediaFoundation::*;
use windows::Win32::System::Com::{CoIncrementMTAUsage, CoInitializeEx, CoUninitialize, COINIT_MULTITHREADED};

use crate::backend::Backend;
use crate::capture::{Capture, SampleInfo};
use crate::config::{DeviceConfig, DeviceSelector, NegotiatedMode};
use crate::devices::mf_enum::{dev_err, sources};
use crate::devices::{pick_by_name, pick_by_usb_location, repr, DeviceInfo};
use crate::dshow::{name_matches, DShowBackend};
use crate::error::{Result, SdkError};
use crate::spec::EXPECTED_NAMES;

const STREAM: u32 = MF_SOURCE_READER_FIRST_VIDEO_STREAM.0 as u32;

/// The reply to one read request: the sample and what the driver reported with it, `None` for a stream tick (no
/// sample: ask again), or why there is none.
type Reply = Result<Option<(Vec<u8>, SampleInfo)>>;

/// The opened camera: its mode, its name, and the USB location it was opened at.
type Opened = (NegotiatedMode, String, Option<String>);

pub struct MfCapture {
    worker: Worker,
    mode: NegotiatedMode,
    name: String,
    /// Set when opened by `DeviceSelector::UsbLocation`: the controls find the camera at the same location.
    usb_location: Option<String>,
}

impl MfCapture {
    /// Opens the camera on a thread of its own (COM initialized there as multithreaded), which makes every Media
    /// Foundation call for it: the calling thread's COM is not touched, so any thread may open it — a UI (STA) thread
    /// too. Returns when the camera is open or could not be opened.
    pub fn open(cfg: &DeviceConfig) -> Result<MfCapture> {
        let (tell, told) = mpsc::channel();
        let cfg = cfg.clone();
        let worker = Worker::start(move |requests, replies| camera_thread(&cfg, requests, replies, tell))?;
        let (mode, name, usb_location) =
            told.recv().map_err(|_| SdkError::Device("the camera's capture thread has ended".into()))??;
        Ok(MfCapture { worker, mode, name, usb_location })
    }
}

/// The camera's thread: COM (MTA), the camera opened as a source reader in asynchronous mode, then one `ReadSample`
/// per request until the requests end. `ReadSample` returns at once; the reader's callback sends the reply. Closing
/// shuts the camera's media source down on this thread — also when a request is still out (after a timeout), which
/// could otherwise keep the reader, and so the camera, alive until Media Foundation answers it.
fn camera_thread(
    cfg: &DeviceConfig,
    requests: mpsc::Receiver<()>,
    replies: mpsc::Sender<Reply>,
    tell: mpsc::Sender<Result<Opened>>,
) {
    // A new thread, so this initializes it; paired with CoUninitialize below.
    let com = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
    // Media Foundation objects live in the multithreaded apartment; keep it for the process (as MFStartup is kept)
    // so it does not end when the last camera thread does. Once per process.
    static KEEP_MTA: Once = Once::new();
    KEEP_MTA.call_once(|| {
        let _ = unsafe { CoIncrementMTAUsage() };
    });
    match unsafe { open_reader(cfg, replies.clone()) } {
        Err(e) => {
            let _ = tell.send(Err(e));
        }
        Ok((reader, source, opened)) => {
            let _ = tell.send(Ok(opened));
            while requests.recv().is_ok() {
                if let Err(e) = unsafe { reader.ReadSample(STREAM, 0, None, None, None, None) } {
                    let _ = replies.send(Err(dev_err("ReadSample", e)));
                }
            }
            // The reader would shut the source down when released; a pending request can delay that release.
            let _ = unsafe { source.Shutdown() };
            drop(reader);
        }
    }
    if com.is_ok() {
        unsafe { CoUninitialize() };
    }
}

/// Picks the camera, opens it as a source reader in asynchronous mode — its callback sends every sample to `replies`
/// — and sets the MJPG mode.
unsafe fn open_reader(
    cfg: &DeviceConfig,
    replies: mpsc::Sender<Reply>,
) -> Result<(IMFSourceReader, IMFMediaSource, Opened)> {
    let (act, name, usb_location) = pick(cfg)?; // also runs MFStartup (once per process)
    let mut attrs: Option<IMFAttributes> = None;
    MFCreateAttributes(&mut attrs, 1).map_err(|e| dev_err("MFCreateAttributes", e))?;
    let attrs = attrs.ok_or_else(|| SdkError::Device("MFCreateAttributes gave nothing".into()))?;
    let callback: IMFSourceReaderCallback = OnSample(replies).into();
    attrs.SetUnknown(&MF_SOURCE_READER_ASYNC_CALLBACK, &callback).map_err(|e| dev_err("SetUnknown", e))?;
    let source: IMFMediaSource = act.ActivateObject().map_err(|e| dev_err("ActivateObject", e))?;
    let reader = match MFCreateSourceReaderFromMediaSource(&source, &attrs) {
        Ok(r) => r,
        Err(e) => {
            // 리더가 소스를 넘겨받지 못했다 — 장치를 쥔 채로 두지 않게 직접 닫는다.
            let _ = source.Shutdown();
            return Err(dev_err("MFCreateSourceReaderFromMediaSource", e));
        }
    };
    let mode = choose_type(&reader, cfg)?;
    Ok((reader, source, (mode, name, usb_location)))
}

/// The source reader's callback: hands each sample, or why there is none, to the waiting read. Media Foundation calls
/// it on its own worker threads, once for each `ReadSample`.
#[implement(IMFSourceReaderCallback)]
struct OnSample(mpsc::Sender<Reply>);

impl IMFSourceReaderCallback_Impl for OnSample_Impl {
    fn OnReadSample(
        &self,
        hr: HRESULT,
        _stream: u32,
        flags: u32,
        time_100ns: i64,
        sample: Ref<IMFSample>,
    ) -> windows::core::Result<()> {
        let _ = self.0.send(reply(hr, flags, time_100ns, sample.as_ref())); // a closed camera has no reader left
        Ok(())
    }

    fn OnFlush(&self, _stream: u32) -> windows::core::Result<()> {
        Ok(())
    }

    fn OnEvent(&self, _stream: u32, _event: Ref<IMFMediaEvent>) -> windows::core::Result<()> {
        Ok(())
    }
}

/// What one `OnReadSample` means, as the synchronous `ReadSample` gave it before: a failure or the end of the stream is
/// an error, no sample (a stream tick) is `None`, otherwise the bytes copied out and the sample time.
fn reply(hr: HRESULT, flags: u32, time_100ns: i64, sample: Option<&IMFSample>) -> Reply {
    hr.ok().map_err(|e| dev_err("ReadSample", e))?;
    if flags & (MF_SOURCE_READERF_ENDOFSTREAM.0 as u32 | MF_SOURCE_READERF_ERROR.0 as u32) != 0 {
        return Err(SdkError::Device(format!("the camera stream ended (flags 0x{flags:X}) — unplugged?")));
    }
    let Some(sample) = sample else { return Ok(None) };
    unsafe {
        let buf = sample.ConvertToContiguousBuffer().map_err(|e| dev_err("ConvertToContiguousBuffer", e))?;
        let mut p: *mut u8 = std::ptr::null_mut();
        let mut len = 0u32;
        buf.Lock(&mut p, None, Some(&mut len)).map_err(|e| dev_err("Lock", e))?;
        // Lock 과 Unlock 사이에 ? 를 두지 않는다 — 복사 뒤 바로 Unlock.
        let out = if p.is_null() { Vec::new() } else { std::slice::from_raw_parts(p, len as usize).to_vec() };
        buf.Unlock().map_err(|e| dev_err("Unlock", e))?;
        Ok(Some((out, SampleInfo::from_media_foundation(time_100ns))))
    }
}

/// The thread a camera lives on, and the replies to the reads asked of it. What the thread runs is given, so the time
/// limit and closing are tested without a camera.
struct Worker {
    /// One message = one read request. Dropping it ends the thread's loop.
    requests: Option<mpsc::Sender<()>>,
    replies: mpsc::Receiver<Reply>,
    /// A request is out whose reply has not been taken: a read that timed out leaves it so, and the next read takes
    /// that reply instead of asking again — one request at a time.
    pending: bool,
    thread: Option<thread::JoinHandle<()>>,
}

impl Worker {
    /// Runs `body` on a new thread with the requests and a sender for the replies; `body` returns when the requests
    /// end.
    fn start(body: impl FnOnce(mpsc::Receiver<()>, mpsc::Sender<Reply>) + Send + 'static) -> Result<Worker> {
        let (requests, asked) = mpsc::channel();
        let (answer, replies) = mpsc::channel();
        let thread = thread::Builder::new()
            .name("opticmix-mf-camera".into())
            .spawn(move || body(asked, answer))
            .map_err(|e| SdkError::Device(format!("could not start the camera's capture thread: {e}")))?;
        Ok(Worker { requests: Some(requests), replies, pending: false, thread: Some(thread) })
    }

    /// The next sample; after `timeout` (`None`: no limit) `SdkError::Timeout`.
    fn read(&mut self, timeout: Option<Duration>) -> Result<(Vec<u8>, SampleInfo)> {
        let ended = || SdkError::Device("the camera's capture thread has ended".into());
        let deadline = timeout.and_then(|t| Instant::now().checked_add(t));
        loop {
            if !self.pending {
                self.requests.as_ref().ok_or_else(ended)?.send(()).map_err(|_| ended())?;
                self.pending = true;
            }
            let reply = match deadline {
                None => self.replies.recv().map_err(|_| ended())?,
                Some(d) => match self.replies.recv_timeout(d.saturating_duration_since(Instant::now())) {
                    Ok(r) => r,
                    Err(mpsc::RecvTimeoutError::Disconnected) => return Err(ended()),
                    Err(mpsc::RecvTimeoutError::Timeout) => {
                        // No number: this wait is what is left of the caller's limit, not the limit itself.
                        return Err(SdkError::Timeout(format!(
                            "no frame within the read's time limit — the camera sent nothing; read again. If it goes \
                             on, close the device; {}",
                            crate::error::STOPPED_NEXT
                        )));
                    }
                },
            };
            self.pending = false;
            if let Some(s) = reply? {
                return Ok(s);
            } // None: a stream tick — ask for the next sample
        }
    }
}

impl Drop for Worker {
    /// Ends the thread's loop and waits for it to release the camera. It does not wait for an outstanding sample:
    /// the thread only asks for samples (`ReadSample` returns at once) and is back at its loop.
    fn drop(&mut self) {
        self.requests = None;
        if let Some(t) = self.thread.take() {
            let _ = t.join();
        }
    }
}

/// Picks one from the video device list (`devices::enumerate_mf_video_devices` order) by `choose`.
unsafe fn pick(cfg: &DeviceConfig) -> Result<(IMFActivate, String, Option<String>)> {
    let named = sources(false)?; // the USB location only: opening needs no IDs or link speed
    let list: Vec<DeviceInfo> = named.iter().map(|(_, d)| d.clone()).collect();
    let (i, usb_location) = choose(&cfg.device, &list)?;
    Ok((named[i].0.clone(), list[i].name.clone(), usb_location))
}

/// The entry of the Media Foundation list `sel` names, and the USB location the controls look for (only with
/// `UsbLocation`). Name match is a case-insensitive substring; more than one is an error.
fn choose(sel: &DeviceSelector, list: &[DeviceInfo]) -> Result<(usize, Option<String>)> {
    let have = || list.iter().map(|d| d.name.as_str()).collect::<Vec<_>>().join(", ");
    match sel {
        DeviceSelector::Index(i) if *i < list.len() => Ok((*i, None)),
        DeviceSelector::Index(i) => {
            Err(SdkError::NoMatch(format!("no video device at index {i} — have: {}", have())))
        }
        DeviceSelector::Name(needle) => {
            let hits: Vec<_> = list.iter().filter(|d| name_matches(&d.name, &[needle.as_str()])).collect();
            match hits.len() {
                1 => Ok((hits[0].index, None)),
                0 => Err(SdkError::NoMatch(format!("no video device named {needle:?} — have: {}", have()))),
                n => Err(SdkError::MultipleMatches(format!(
                    "{n} video devices match {needle:?} — unplug the others, pass DeviceSelector::Index, or pick one \
                     by USB location with DeviceSelector::UsbLocation (the port it is plugged into, not a serial \
                     number): [{}]",
                    hits.iter()
                        .map(|d| d.usb_location.as_deref().map_or("None".into(), repr))
                        .collect::<Vec<_>>()
                        .join(", ")
                ))),
            }
        }
        DeviceSelector::UsbLocation { name, usb_location } => {
            let d = pick_by_usb_location(name, usb_location, list)?;
            Ok((d.index, d.usb_location))
        }
        DeviceSelector::Path(p) => Err(SdkError::InvalidValue(format!(
            "DeviceSelector::Path({p:?}) is for Linux; use Name or Index on Windows"
        ))),
    }
}

/// The DirectShow device the controls use: at the USB location the camera was opened at, otherwise by name.
fn controls_device(name: &str, usb_location: Option<&str>, dshow: &[DeviceInfo]) -> Result<DeviceInfo> {
    match usb_location {
        Some(l) => pick_by_usb_location(name, l, dshow),
        None => pick_by_name(name, dshow),
    }
}

/// An MF video subtype is a FOURCC GUID (Data1 = four characters) — the characters if printable, otherwise Data1 in hex.
fn subtype_name(g: &GUID) -> String {
    let b = g.data1.to_le_bytes();
    if b.iter().all(u8::is_ascii_graphic) {
        String::from_utf8_lossy(&b).into_owned()
    } else {
        format!("{:08x}", g.data1)
    }
}

/// Picks the native format that is MJPG with the requested size and fps (±0.5). If none, the error lists every format there is.
unsafe fn choose_type(reader: &IMFSourceReader, cfg: &DeviceConfig) -> Result<NegotiatedMode> {
    let mut seen = Vec::new();
    for i in 0.. {
        let Ok(mt) = reader.GetNativeMediaType(STREAM, i) else { break };
        // 형식 하나의 속성을 못 읽으면 그 형식만 건너뛴다 — 맞는 형식은 뒤에 있을 수 있다.
        let (Ok(sub), Ok(size), Ok(rate)) =
            (mt.GetGUID(&MF_MT_SUBTYPE), mt.GetUINT64(&MF_MT_FRAME_SIZE), mt.GetUINT64(&MF_MT_FRAME_RATE))
        else {
            continue;
        };
        let (w, h) = ((size >> 32) as u32, size as u32);
        let (num, den) = ((rate >> 32) as u32, (rate as u32).max(1));
        let fps = num as f64 / den as f64;
        seen.push(format!("{} {w}x{h}@{fps:.1}", subtype_name(&sub)));
        if sub == MFVideoFormat_MJPG && w == cfg.width && h == cfg.height && (fps - cfg.fps).abs() <= 0.5 {
            reader
                .SetCurrentMediaType(STREAM, None, &mt)
                .map_err(|e| dev_err("SetCurrentMediaType", e))?;
            return Ok(NegotiatedMode { width: w, height: h, fps, fourcc: "MJPG".into(), backend_name: "msmf".into() });
        }
    }
    Err(SdkError::Device(format!(
        "the camera has no MJPG {}x{}@{} mode — it has: {}",
        cfg.width,
        cfg.height,
        cfg.fps,
        seen.join(", ")
    )))
}

impl Capture for MfCapture {
    fn mode(&self) -> NegotiatedMode {
        self.mode.clone()
    }

    fn device_name(&self) -> &str {
        &self.name
    }

    fn read_jpeg(&mut self) -> Result<Vec<u8>> {
        self.read_sample().map(|(b, _)| b)
    }

    /// The sample time Media Foundation gives (100 ns units) goes into `SampleInfo::driver_ns` as ns. No time limit:
    /// if the camera sends nothing, this does not return — `read_sample_timeout` has one.
    fn read_sample(&mut self) -> Result<(Vec<u8>, SampleInfo)> {
        self.worker.read(None)
    }

    /// `read_sample` that gives up after `timeout` with `SdkError::Timeout`. The camera stays open: the sample asked
    /// for is the next read's when it comes.
    fn read_sample_timeout(&mut self, timeout: Option<Duration>) -> Result<(Vec<u8>, SampleInfo)> {
        self.worker.read(timeout)
    }

    /// Controls use the existing DirectShow backend — the MF list order can differ from DirectShow's, so the camera is found again by name
    /// (and by USB location when it was opened by one). Enumerates DirectShow directly (no ffmpeg child process). Two or more with the
    /// same name, opened by name, give `MultipleMatches`.
    fn controls_backend(&self) -> Result<Box<dyn Backend>> {
        let list = crate::devices::list_dshow_devices_with(false)?; // the USB location only
        let info = controls_device(&self.name, self.usb_location.as_deref(), &list)?;
        Ok(Box::new(DShowBackend::new(info.index, &EXPECTED_NAMES)?))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
    use std::sync::Arc;

    #[test]
    fn subtypes_read_as_their_fourcc_or_a_short_guid() {
        assert_eq!(subtype_name(&MFVideoFormat_MJPG), "MJPG");
        assert_eq!(subtype_name(&MFVideoFormat_YUY2), "YUY2");
        assert_eq!(subtype_name(&MFVideoFormat_RGB24), "00000014"); // D3DFMT_R8G8B8 = 20, 글자가 아니다
    }

    // ---- made-up device lists only: nothing is enumerated or opened ----------------------------------------
    const LOC1: &str = "PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(1)";
    const LOC2: &str = "PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(4)#USB(2)";

    fn listed(v: &[(&str, Option<&str>)]) -> Vec<DeviceInfo> {
        v.iter().enumerate().map(|(i, (n, l))| DeviceInfo::new(i, *n, l.map(str::to_string))).collect()
    }

    fn at(usb_location: &str) -> DeviceSelector {
        DeviceSelector::UsbLocation { name: "WN Dual Camera".into(), usb_location: usb_location.into() }
    }

    #[test]
    fn opening_by_usb_location_picks_that_entry_and_keeps_its_location() {
        let mf = listed(&[("WN Dual Camera", Some(LOC2)), ("Example Webcam", None), ("WN Dual Camera", Some(LOC1))]);
        assert_eq!(choose(&at(LOC1), &mf), Ok((2, Some(LOC1.to_string()))));
        assert_eq!(choose(&at(&LOC2.to_lowercase()), &mf), Ok((0, Some(LOC2.to_string())))); // case does not matter
        assert!(matches!(choose(&at("PCIROOT(0)#USB(9)"), &mf), Err(SdkError::NoMatch(_))));
        assert!(matches!(choose(&at(" "), &mf), Err(SdkError::InvalidValue(_))));
        // by name or index no location is kept: the controls look the camera up by name, as before
        assert_eq!(choose(&DeviceSelector::Name("webcam".into()), &mf), Ok((1, None)));
        assert_eq!(choose(&DeviceSelector::Index(2), &mf), Ok((2, None)));
        assert!(matches!(choose(&DeviceSelector::Index(3), &mf), Err(SdkError::NoMatch(_))));
        let Err(SdkError::MultipleMatches(m)) = choose(&DeviceSelector::Name("wn dual".into()), &mf) else { panic!() };
        assert!(m.ends_with(&format!("number): ['{LOC2}', '{LOC1}']")), "{m}");
    }

    /// Media Foundation and DirectShow list the two cameras in a different order: the controls find, in DirectShow's
    /// list, the camera at the location capture opened.
    #[test]
    fn the_controls_find_the_camera_at_the_location_it_was_opened_at() {
        let mf = listed(&[("WN Dual Camera", Some(LOC2)), ("Example Webcam", None), ("WN Dual Camera", Some(LOC1))]);
        let dshow = listed(&[("WN Dual Camera", Some(LOC1)), ("WN Dual Camera", Some(LOC2))]);
        for (loc, mf_index, dshow_index) in [(LOC1, 2, 0), (LOC2, 0, 1)] {
            let (i, kept) = choose(&at(loc), &mf).unwrap();
            assert_eq!(i, mf_index);
            assert_eq!(controls_device("WN Dual Camera", kept.as_deref(), &dshow).unwrap().index, dshow_index);
        }
        // opened by name or index: two of one name in DirectShow's list are refused, not guessed
        assert!(matches!(controls_device("WN Dual Camera", None, &dshow), Err(SdkError::MultipleMatches(_))));
        // the location is not in DirectShow's list (read differently there): NoMatch, never the other camera
        let one = listed(&[("WN Dual Camera", Some(LOC1)), ("WN Dual Camera", None)]);
        assert!(matches!(controls_device("WN Dual Camera", Some(LOC2), &one), Err(SdkError::NoMatch(_))));
    }

    // ---- the camera's thread, with a made-up body: what Media Foundation would do is played by the test ----------

    /// A worker whose thread counts the requests it gets and answers none: the test sends the replies, as the
    /// source reader's callback does from a thread of its own.
    fn started() -> (Worker, mpsc::Sender<Reply>, Arc<AtomicUsize>) {
        let (give, given) = mpsc::channel();
        let asked = Arc::new(AtomicUsize::new(0));
        let a = Arc::clone(&asked);
        let w = Worker::start(move |requests, replies| {
            give.send(replies).unwrap();
            while requests.recv().is_ok() {
                a.fetch_add(1, Ordering::SeqCst);
            }
        })
        .unwrap();
        (w, given.recv().unwrap(), asked)
    }

    fn sample(b: u8) -> Reply {
        Ok(Some((vec![b], SampleInfo::from_media_foundation(b as i64))))
    }

    /// `w.read(timeout)` on another thread, given back with what it returned and how long it took. A read that has not
    /// returned in 5 s fails the test (a lost time limit would otherwise hang it).
    fn read_on_a_thread(w: Worker, timeout: Option<Duration>) -> (Worker, Result<(Vec<u8>, SampleInfo)>, Duration) {
        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let mut w = w;
            let t = Instant::now();
            let r = w.read(timeout);
            let _ = tx.send((w, r, t.elapsed()));
        });
        rx.recv_timeout(Duration::from_secs(5)).expect("the read did not return within 5 s: no time limit")
    }

    #[test]
    fn no_sample_in_time_is_a_timeout_and_the_late_one_is_the_next_reads() {
        let (w, reply, asked) = started();
        let (mut w, r, waited) = read_on_a_thread(w, Some(Duration::from_millis(200)));
        let e = r.unwrap_err();
        assert_eq!(
            e,
            SdkError::Timeout(
                "no frame within the read's time limit — the camera sent nothing; read again. If it goes on, close \
                 the device; try re-inserting the USB cable, then open the device again; if it happens again, \
                 attach the report of python -m opticmix_vision.doctor --open (Python package) to an issue"
                    .into()
            )
        );
        assert!(waited >= Duration::from_millis(200) && waited < Duration::from_secs(2), "{waited:?}");
        reply.send(sample(7)).unwrap(); // the camera sends again
        assert_eq!(w.read(Some(Duration::from_secs(5))).unwrap(), (vec![7], SampleInfo::from_media_foundation(7)));
        drop(w); // joins the thread: every request it got is counted
        assert_eq!(asked.load(Ordering::SeqCst), 1, "the read after the timeout took the first request's sample");
    }

    #[test]
    fn a_stream_tick_is_not_a_sample_and_an_error_comes_as_it_is() {
        let (mut w, reply, asked) = started();
        reply.send(Ok(None)).unwrap(); // a stream tick: no sample — ask again
        reply.send(sample(3)).unwrap();
        assert_eq!(w.read(Some(Duration::from_secs(5))).unwrap().0, [3]);
        reply.send(Err(SdkError::Device("the camera stream ended".into()))).unwrap();
        assert_eq!(w.read(None), Err(SdkError::Device("the camera stream ended".into())));
        drop(w);
        assert_eq!(asked.load(Ordering::SeqCst), 3);
    }

    #[test]
    fn closing_with_a_read_outstanding_does_not_wait_for_its_sample() {
        let (w, _reply, _) = started();
        let (w, r, _) = read_on_a_thread(w, Some(Duration::from_millis(50)));
        assert!(matches!(r, Err(SdkError::Timeout(_))), "{r:?}");
        let t = Instant::now();
        drop(w);
        assert!(t.elapsed() < Duration::from_secs(2), "{:?}", t.elapsed());
    }

    /// Drop waits for the thread: here it takes 50 ms after its loop ends (as releasing the camera takes a while) and
    /// then says so — right after drop it must have.
    #[test]
    fn dropping_the_worker_waits_for_its_thread_to_end() {
        let ended = Arc::new(AtomicBool::new(false));
        let e = Arc::clone(&ended);
        let w = Worker::start(move |requests, _replies| {
            while requests.recv().is_ok() {}
            thread::sleep(Duration::from_millis(50));
            e.store(true, Ordering::SeqCst);
        })
        .unwrap();
        drop(w);
        assert!(ended.load(Ordering::SeqCst), "drop returned before the camera's thread ended");
    }

    #[test]
    fn a_thread_that_has_ended_is_a_device_error_not_a_hang() {
        let mut w = Worker::start(|_, _| {}).unwrap();
        let e = w.read(None).unwrap_err();
        assert_eq!(e, SdkError::Device("the camera's capture thread has ended".into()));
    }

    /// Opening (here: the device list, then no match) runs on the camera's own thread and leaves the caller's COM as
    /// it was — an uninitialized thread can still become single-threaded (STA, a UI thread) afterwards, and an STA
    /// thread stays STA. A name no camera has: the list is read, nothing is opened.
    #[test]
    fn opening_leaves_the_calling_threads_com_as_it_was() {
        use windows::Win32::System::Com::{
            CoGetApartmentType, CoUninitialize, APTTYPE, APTTYPEQUALIFIER, APTTYPE_MAINSTA, APTTYPE_STA,
            COINIT_APARTMENTTHREADED,
        };
        let cfg = DeviceConfig {
            device: DeviceSelector::Name("opticmix test: no camera has this name".into()),
            ..DeviceConfig::weevia_s1()
        };
        let no_match = |cfg: &DeviceConfig| matches!(MfCapture::open(cfg), Err(SdkError::NoMatch(_)));
        let c = cfg.clone();
        std::thread::spawn(move || unsafe {
            assert!(no_match(&c));
            // RPC_E_CHANGED_MODE here = opening left this thread in the multithreaded apartment
            let hr = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
            assert!(hr.is_ok(), "{hr:?}");
            CoUninitialize();
        })
        .join()
        .unwrap();
        std::thread::spawn(move || unsafe {
            assert!(CoInitializeEx(None, COINIT_APARTMENTTHREADED).is_ok());
            assert!(no_match(&cfg));
            let (mut t, mut q) = (APTTYPE::default(), APTTYPEQUALIFIER::default());
            CoGetApartmentType(&mut t, &mut q).unwrap();
            assert!(t == APTTYPE_STA || t == APTTYPE_MAINSTA, "{t:?}"); // the process's first STA is the main STA
            CoUninitialize();
        })
        .join()
        .unwrap();
    }
}
