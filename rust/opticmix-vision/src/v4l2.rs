//! Linux capture — V4L2 mmap. Sets FOURCC (with size) first and FPS after — the order the Python package uses on V4L2.
//! This module has been run with the camera once with crate 0.0.6 (one PC, one camera, 2026-11-25), and in two USB
//! re-insert cycles with crates.io 0.0.9 (one PC, one camera, USB connected directly, 2026-11-28): measure_fps,
//! record_video, play_recording. A read fails if no frame arrives for 2 seconds.

use std::path::{Path, PathBuf};
use std::time::Duration;

use v4l::buffer::Type;
use v4l::io::mmap::Stream;
use v4l::io::traits::CaptureStream;
use v4l::video::Capture as _;
use v4l::{Device as VDev, FourCC, Fraction};

use crate::backend::Backend;
use crate::capture::{Capture, SampleInfo};
use crate::config::{DeviceConfig, DeviceSelector, NegotiatedMode};
use crate::devices::{pick_by_usb_location, repr, v4l2_usb_location, DeviceInfo};
use crate::dshow::name_matches;
use crate::error::{Result, SdkError};

fn io(what: &str, e: std::io::Error) -> SdkError {
    SdkError::Device(format!("{what} failed: {e}"))
}

fn no_access(p: &Path) -> SdkError {
    SdkError::Device(format!(
        "cannot open {}: your user cannot read and write it, so the camera cannot be opened without sudo. See the \
         Python package's README (python/README.md), section 'Linux permissions', for the ways to get access; of \
         those, only access from the desktop seat has been run with the camera.",
        p.display()
    ))
}

fn open_err(p: &Path, e: std::io::Error) -> SdkError {
    if e.kind() == std::io::ErrorKind::PermissionDenied {
        no_access(p)
    } else {
        io("open", e)
    }
}

/// If no frame arrives for this long, `read()` fails — it does not block.
const READ_TIMEOUT: Duration = Duration::from_secs(2);

/// Read error. A timeout (`v4l` reports poll 0 as `TimedOut`) is a stalled stream — the message says to reopen.
fn read_err(e: std::io::Error) -> SdkError {
    if e.kind() == std::io::ErrorKind::TimedOut {
        SdkError::Device(format!(
            "no frame for {} s — the stream has stopped. Close the device; {}",
            READ_TIMEOUT.as_secs(),
            crate::error::STOPPED_NEXT
        ))
    } else {
        io("VIDIOC_DQBUF", e)
    }
}

/// `Stream` holds only the device handle (`Arc`) and the mmap buffer (`&mut [u8]`), so it is `Send` automatically — no `unsafe impl` needed.
/// Drops in field order: the stream (STREAMOFF, munmap) first, the device after.
pub struct V4l2Capture {
    stream: Stream<'static>,
    _dev: VDev,
    mode: NegotiatedMode,
    path: PathBuf,
    name: String,
}

impl V4l2Capture {
    pub fn open(cfg: &DeviceConfig) -> Result<V4l2Capture> {
        let (path, name) = pick(cfg)?;
        let dev = VDev::with_path(&path).map_err(|e| open_err(&path, e))?;
        // 경로·번호로 열었으면 이름을 모른다 — 드라이버가 보고하는 카드 이름으로 채운다.
        let name = if name.is_empty() { dev.query_caps().map(|c| c.card).unwrap_or_default() } else { name };
        let mut fmt = dev.format().map_err(|e| io("VIDIOC_G_FMT", e))?;
        fmt.width = cfg.width;
        fmt.height = cfg.height;
        fmt.fourcc = FourCC::new(b"MJPG");
        let fmt = dev.set_format(&fmt).map_err(|e| io("VIDIOC_S_FMT", e))?; // FOURCC 먼저
        let fourcc = fmt.fourcc.str().unwrap_or("????").to_string();
        if fmt.fourcc != FourCC::new(b"MJPG") {
            // 드라이버는 S_FMT 에서 오류 대신 다른 형식을 돌려줄 수 있다 — 복호기는 MJPG 만 읽는다.
            return Err(SdkError::Device(format!(
                "the camera gave {fourcc} instead of MJPG at {}x{}",
                cfg.width, cfg.height
            )));
        }
        let mut p = dev.params().map_err(|e| io("VIDIOC_G_PARM", e))?;
        p.interval = Fraction::new(1, cfg.fps.round() as u32);
        let p = dev.set_params(&p).map_err(|e| io("VIDIOC_S_PARM", e))?; // 그다음 FPS
        let fps = p.interval.denominator as f64 / p.interval.numerator.max(1) as f64;
        let mut stream = Stream::with_buffers(&dev, Type::VideoCapture, 4).map_err(|e| io("VIDIOC_REQBUFS", e))?;
        stream.set_timeout(READ_TIMEOUT);
        let mode = NegotiatedMode {
            width: fmt.width,
            height: fmt.height,
            fps,
            fourcc,
            backend_name: "v4l2".into(),
        };
        Ok(V4l2Capture { stream, _dev: dev, mode, path, name })
    }
}

fn pick(cfg: &DeviceConfig) -> Result<(PathBuf, String)> {
    match &cfg.device {
        DeviceSelector::Path(p) => Ok((PathBuf::from(p), String::new())),
        DeviceSelector::Index(i) => {
            // As on Windows: an index with no device is NoMatch, not an open failure (Device).
            let p = PathBuf::from(format!("/dev/video{i}"));
            if !p.exists() {
                return Err(SdkError::NoMatch(format!("no video device at index {i} ({} does not exist)", p.display())));
            }
            Ok((p, String::new()))
        }
        DeviceSelector::Name(needle) => choose_named(needle, named_nodes(), capture_node, v4l2_usb_location),
        DeviceSelector::UsbLocation { name, usb_location } => {
            // The capture nodes with the name (in path order), each with its USB device's sysfs name.
            let mut nodes = named_nodes();
            nodes.sort();
            let hits = capture_nodes(name, &nodes, capture_node)?;
            let list: Vec<DeviceInfo> = hits
                .iter()
                .enumerate()
                .map(|(index, (p, n))| DeviceInfo::new(index, n.clone(), v4l2_usb_location(p)))
                .collect();
            let d = pick_by_usb_location(name, usb_location, &list)?;
            Ok(hits[d.index].clone())
        }
    }
}

fn named_nodes() -> Vec<(PathBuf, String)> {
    v4l::context::enum_devices()
        .iter()
        .map(|n| (n.path().to_path_buf(), n.name().unwrap_or_default()))
        .collect()
}

fn capture_node(p: &Path) -> std::io::Result<bool> {
    VDev::with_path(p)
        .and_then(|d| d.query_caps())
        .map(|c| c.capabilities.contains(v4l::capability::Flags::VIDEO_CAPTURE))
}

fn capture_nodes(
    needle: &str,
    nodes: &[(PathBuf, String)],
    is_capture: impl Fn(&Path) -> std::io::Result<bool>,
) -> Result<Vec<(PathBuf, String)>> {
    let mut hits = Vec::new();
    let mut refused = None;
    for (p, n) in nodes.iter().filter(|(_, n)| name_matches(n, &[needle])) {
        match is_capture(p) {
            Ok(true) => hits.push((p.clone(), n.clone())),
            Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => refused = refused.or(Some(p)),
            _ => {}
        }
    }
    match refused {
        Some(p) if hits.is_empty() => Err(no_access(p)),
        _ => Ok(hits),
    }
}

/// Several nodes share a name (video and metadata), so only nodes whose name matches and that can capture video count (in path order).
/// One gives that node, none gives `NoMatch`, more than one gives `MultipleMatches` — it does not open either of two identical cameras;
/// its message gives each node's USB location (`locate`, None when it cannot be read).
fn choose_named(
    needle: &str,
    mut nodes: Vec<(PathBuf, String)>,
    is_capture: impl Fn(&Path) -> std::io::Result<bool>,
    locate: impl Fn(&Path) -> Option<String>,
) -> Result<(PathBuf, String)> {
    nodes.sort();
    let mut hits = capture_nodes(needle, &nodes, is_capture)?;
    match hits.len() {
        0 => Err(SdkError::NoMatch(format!(
            "no video capture node named {needle:?} — have: {}",
            nodes.iter().map(|(p, n)| format!("{} {n}", p.display())).collect::<Vec<_>>().join(", ")
        ))),
        1 => Ok(hits.remove(0)),
        n => Err(SdkError::MultipleMatches(format!(
            "{n} video capture nodes match {needle:?} — they cannot be told apart by name (no USB serial number). \
             Unplug the others, pass DeviceSelector::Path, or pick one by USB location with \
             DeviceSelector::UsbLocation (the USB device's sysfs name, e.g. 1-4.2: the port it is plugged into, not \
             a serial number): [{}]",
            hits.iter()
                .map(|(p, _)| format!(
                    "({}, {})",
                    repr(&p.display().to_string()),
                    locate(p).map_or("None".into(), |l| repr(&l))
                ))
                .collect::<Vec<_>>()
                .join(", ")
        ))),
    }
}

impl Capture for V4l2Capture {
    fn mode(&self) -> NegotiatedMode {
        self.mode.clone()
    }

    fn device_name(&self) -> &str {
        &self.name
    }

    fn read_jpeg(&mut self) -> Result<Vec<u8>> {
        self.read_sample().map(|(b, _)| b)
    }

    /// The buffer's time stamp (kept only when flagged `CLOCK_MONOTONIC`) and sequence number go into `SampleInfo`.
    fn read_sample(&mut self) -> Result<(Vec<u8>, SampleInfo)> {
        // 시간 초과 뒤 v4l 의 Stream 은 다시 쓸 수 없다(같은 버퍼를 또 QBUF) — 오류 문구가 다시 열라고 한다.
        let (buf, meta) = CaptureStream::next(&mut self.stream).map_err(read_err)?;
        let n = (meta.bytesused as usize).min(buf.len());
        // time_t is i64 on 64-bit Linux and i32 on some 32-bit targets; both widen to i64 without loss.
        #[allow(clippy::unnecessary_cast)]
        let (sec, usec) = (meta.timestamp.sec as i64, meta.timestamp.usec as i64);
        let info = SampleInfo::from_v4l2(sec, usec, meta.flags.bits(), meta.sequence);
        Ok((buf[..n].to_vec(), info))
    }

    fn controls_backend(&self) -> Result<Box<dyn Backend>> {
        Ok(Box::new(crate::v4l2_ctrl::V4l2Controls::new(self.path.clone(), self.name.clone())))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn nodes(list: &[(&str, &str)]) -> Vec<(PathBuf, String)> {
        list.iter().map(|(p, n)| (PathBuf::from(p), n.to_string())).collect()
    }

    /// /dev/video0 and 2 = video, the rest = metadata (same name).
    fn video_0_and_2(p: &Path) -> std::io::Result<bool> {
        Ok(p == Path::new("/dev/video0") || p == Path::new("/dev/video2"))
    }

    const NO_ACCESS: &str = "cannot open /dev/video0: your user cannot read and write it, so the camera cannot be \
                             opened without sudo. See the Python package's README (python/README.md), section \
                             'Linux permissions', for the ways to get access; of those, only access from the desktop \
                             seat has been run with the camera.";

    fn denied(p: &Path) -> std::io::Result<bool> {
        if p == Path::new("/dev/video0") {
            Err(std::io::Error::from(std::io::ErrorKind::PermissionDenied))
        } else {
            Ok(false)
        }
    }

    #[test]
    fn a_named_node_the_user_cannot_open_says_so_instead_of_no_match() {
        let have = nodes(&[("/dev/video1", "WN Dual Camera"), ("/dev/video0", "WN Dual Camera")]);
        let e = choose_named("WN Dual Camera", have, denied, located).unwrap_err();
        assert_eq!(e, SdkError::Device(NO_ACCESS.into()));
        let have = nodes(&[("/dev/video0", "USB webcam")]);
        let e = choose_named("WN Dual Camera", have, denied, located).unwrap_err();
        assert!(matches!(&e, SdkError::NoMatch(_)), "{e:?}");
    }

    #[test]
    fn opening_a_node_the_user_cannot_open_says_so() {
        let e = open_err(Path::new("/dev/video0"), std::io::Error::from_raw_os_error(13));
        assert_eq!(e, SdkError::Device(NO_ACCESS.into()));
        let other = open_err(Path::new("/dev/video0"), std::io::Error::from_raw_os_error(16));
        assert!(matches!(&other, SdkError::Device(m) if m.starts_with("open failed: ")), "{other:?}");
    }

    /// A made-up sysfs: /dev/video0 and 1 on the USB device 1-2, /dev/video2 on 1-4.2, the rest not on USB.
    fn located(p: &Path) -> Option<String> {
        match p.to_str()? {
            "/dev/video0" | "/dev/video1" => Some("1-2".into()),
            "/dev/video2" => Some("1-4.2".into()),
            _ => None,
        }
    }

    #[test]
    fn the_one_capture_node_with_the_name_is_chosen_over_its_metadata_node() {
        let have = nodes(&[("/dev/video1", "WN Dual Camera"), ("/dev/video0", "WN Dual Camera")]);
        let got = choose_named("WN Dual Camera", have, video_0_and_2, located).unwrap();
        assert_eq!(got, (PathBuf::from("/dev/video0"), "WN Dual Camera".to_string()));
    }

    #[test]
    fn two_capture_nodes_with_the_name_are_refused() {
        let have = nodes(&[
            ("/dev/video2", "WN Dual Camera"),
            ("/dev/video1", "WN Dual Camera"),
            ("/dev/video0", "WN Dual Camera"),
        ]);
        let e = choose_named("WN Dual Camera", have, video_0_and_2, located).unwrap_err();
        let SdkError::MultipleMatches(m) = &e else { panic!("{e:?}") };
        // each node with its USB location, as the Python find_v4l2_node lists them
        assert_eq!(
            m,
            "2 video capture nodes match \"WN Dual Camera\" — they cannot be told apart by name (no USB serial \
             number). Unplug the others, pass DeviceSelector::Path, or pick one by USB location with \
             DeviceSelector::UsbLocation (the USB device's sysfs name, e.g. 1-4.2: the port it is plugged into, not \
             a serial number): [('/dev/video0', '1-2'), ('/dev/video2', '1-4.2')]"
        );
        // a node whose USB location cannot be read shows None
        let have = nodes(&[("/dev/video0", "WN Dual Camera"), ("/dev/video2", "WN Dual Camera")]);
        let e = choose_named("WN Dual Camera", have, video_0_and_2, |_| None).unwrap_err();
        let SdkError::MultipleMatches(m) = &e else { panic!("{e:?}") };
        assert!(m.ends_with("[('/dev/video0', None), ('/dev/video2', None)]"), "{m}");
    }

    /// Opens nothing: no node has this number.
    #[test]
    fn an_index_with_no_device_is_no_match() {
        let cfg = DeviceConfig { device: DeviceSelector::Index(usize::MAX), ..DeviceConfig::weevia_s1() };
        let Err(SdkError::NoMatch(m)) = pick(&cfg) else { panic!("{:?}", pick(&cfg)) };
        assert_eq!(m, format!("no video device at index {0} (/dev/video{0} does not exist)", usize::MAX));
    }

    #[test]
    fn a_read_timeout_says_the_stream_stopped() {
        let e = read_err(std::io::Error::new(std::io::ErrorKind::TimedOut, "VIDIOC_DQBUF"));
        assert_eq!(
            e,
            SdkError::Device(
                "no frame for 2 s — the stream has stopped. Close the device; try re-inserting the USB cable, then \
                 open the device again; if it happens again, attach the report of python -m opticmix_vision.doctor \
                 --open (Python package) to an issue"
                    .into()
            )
        );
        let other = read_err(std::io::Error::from_raw_os_error(19));
        assert!(matches!(&other, SdkError::Device(m) if m.starts_with("VIDIOC_DQBUF failed")), "{other:?}");
    }

    #[test]
    fn no_capture_node_with_the_name_lists_what_is_there() {
        let have = nodes(&[("/dev/video0", "USB webcam"), ("/dev/video1", "WN Dual Camera")]);
        let e = choose_named("WN Dual Camera", have, video_0_and_2, located).unwrap_err();
        let SdkError::NoMatch(m) = &e else { panic!("{e:?}") };
        assert!(m.contains("/dev/video0 USB webcam, /dev/video1 WN Dual Camera"), "{m}");
    }
}
