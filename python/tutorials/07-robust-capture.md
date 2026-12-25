# 07 · Robust capture

Examples: [`threaded_capture.py`](../examples/threaded_capture.py), [`handle_stall.py`](../examples/handle_stall.py), [`recovery_preview.py`](../examples/recovery_preview.py)

## What you will do

Read frames on one thread and process the latest one on another, so processing never falls behind the
camera. Then handle `DeviceError` — including one eye stopping — by closing the camera, asking for the USB
cable to be re-inserted, and opening it again. Last, let the SDK do the waiting and reopening itself
(`DeviceConfig.recovery`, a preview, off by default).

## Before you start

- [02 · Live view and frame rate](02-live-view-and-frame-rate.md) runs on your setup.
- `threaded_capture.py` and `handle_stall.py` were added in 0.0.4, `recovery_preview.py` in 0.0.13. `threaded_capture.py`:
  run with the camera once (one unit, Windows 11, published 0.0.12, USB direct): 300 frames processed; `handle_stall.py`: run with the camera once (one unit, Windows 11, published 0.0.12, USB direct): 900 frames, 0 reopens — the reopen path has not met a real stall; `recovery_preview.py`: run with the camera with reopening off (`--reopens 0`): 300 frames, nothing to recover was detected (one unit, Windows 11, USB 3 direct, SDK 0.0.14, 2026-12-24). Holding frames back and reopening have been run without a camera only. `DeviceConfig.recovery` is a preview, off by default.
- None of the examples writes a camera control.
- Run the commands from the `python/` folder of the repository — see the [tutorials README](README.md) for
  which version to check out and which `python` to use.

## Run it

With the camera:

```bash
python examples/threaded_capture.py                 # 300 processed frames, 20 ms of work each
python examples/threaded_capture.py --work-ms 5     # lighter processing
python examples/handle_stall.py                     # read 900 frames, up to 3 reopens
python examples/handle_stall.py --retries 5 --wait 10
python examples/recovery_preview.py                 # read 300 frames with DeviceConfig.recovery on
```

Without a camera:

```bash
python examples/threaded_capture.py --synthetic --frames 60
python examples/handle_stall.py --synthetic --frames 200 --wait 0
python examples/recovery_preview.py --synthetic
```

With `--synthetic`, `handle_stall.py` uses a fake capture (not a camera) in which one eye repeats one image
after 10 frames on the first open only, so the error and the reopen run without hardware. With `--synthetic`,
`recovery_preview.py` uses a fake capture in which one eye is dark (every pixel 0) for 40 frames and then comes back.

## What you should see

Output with `--synthetic` (generated frames); with the camera the numbers differ.

```text
$ python examples/threaded_capture.py --synthetic --frames 60
negotiated: {'width': 640, 'height': 200, 'fps': 90.0, 'fourcc': 'SYNT', 'backend_name': 'synthetic'}
processed 60 frames, skipped 50 (frames read while the previous one was still being processed)

$ python examples/handle_stall.py --synthetic --frames 200 --wait 0
Camera error after 99 frames: The right eye has sent the same image for 90 frames in a row: its stream has stopped. Re-insert the USB cable: unplug it and plug it back in. stall_frames=0 in DeviceConfig turns this check off.
Camera closed. If an eye stopped or the camera is gone, re-insert the USB cable now: unplug it and plug it back in. Reopening in 0 s (reopen 1 of 3).
read 200 frames, 1 reopen(s)

$ python examples/recovery_preview.py --synthetic
DeviceConfig.recovery (preview): The right eye sent a dark image (every pixel 0 or 1) while the left eye did not. Frames like this are held back from read() for up to 5 s to see whether the stream comes back; after that the camera is reopened, up to 3 time(s). Nothing to do yet.
recovery event: detected (reopen 0) The right eye sent a dark image (every pixel 0 or 1) while the left eye did not.
DeviceConfig.recovery (preview): ended: both eyes sent images again for 10 frame(s) in a row, after 0 reopen(s). Nothing to do now; if it keeps happening, run `python -m opticmix_vision.doctor --open` and paste its output into an issue.
recovery event: recovered_in_stream (reopen 0)
read 300 frames; recovery counts: {'detected': 1, 'withheld_frames': 40, 'reopens': 0, 'recovered': 1, 'failed': 0}
```

The first line of `handle_stall.py` is printed to stderr. The fake capture freezes the first half of the
frame, and `DeviceConfig.weevia_s1()` treats the first half as the right eye, so the message names the right
eye. The `DeviceConfig.recovery (preview):` lines of `recovery_preview.py` are warnings of the `opticmix_vision.device` logger
(stderr); the `recovery event:` lines are the example's own `on_event`.

## How it works

`threaded_capture.py`: the reader thread keeps only the newest frame in a queue that holds one, throwing
away a frame nobody has taken yet:

```python
def reader(cam, latest: queue.Queue, stop: threading.Event, error: list) -> None:
    """Reads until stop is set. Keeps only the newest frame in `latest`."""
    try:
        while not stop.is_set():
            frame = cam.read()
            try:
                latest.get_nowait()          # drop the frame nobody has taken yet
            except queue.Empty:
                pass
            latest.put_nowait(frame)         # one producer: the slot is free now
    except Exception as exc:                 # noqa: BLE001 — handed to the main thread, which reports it
        error.append(exc)
        stop.set()
```

The processing thread counts skipped frames from gaps in `frame.index`. `--work-ms` stands in for your own
processing.

`handle_stall.py`: leaving the `with` block closes the camera, and every attempt opens a new `Device`.
`Device.open()` also starts the stall count afresh, so opening the same `Device` again judges the new stream
on its own frames, not on the count of the stream before:

```python
while got < a.frames:
    try:
        with open_camera(a.synthetic, reopens) as cam:
            while got < a.frames:
                cam.read()                     # your processing goes here
                got += 1
    except DeviceError as exc:                 # leaving the with-block closed the camera
        print(f"Camera error after {got} frames: {exc}", file=sys.stderr)
        if reopens >= a.retries:
            ...
            return 2
        reopens += 1
        ...
        time.sleep(a.wait)
```

- On the units we have tested, one eye's stream has occasionally stopped; re-inserting the USB cable brought
  it back. `read()` raises `DeviceError` saying which eye once it has sent the byte-identical image 90 frames
  in a row. `DeviceConfig.weevia_s1(stall_frames=0)` turns the check off.
- `read()` also raises `DeviceError` when a frame cannot be read (timeout or camera unplugged), and opening the
  camera raises it while the cable is out ("Weevia S1 … not found").

`recovery_preview.py`: instead of catching the error yourself, pass a `Recovery` and let `read()` hold back
frames in which one eye is dark, wait up to `hold_s` for the stream to come back, and then reopen the camera
itself, up to `max_reopens` times:

```python
policy = Recovery(hold_s=5.0, max_reopens=3, on_event=show)
cam = Device(DeviceConfig.weevia_s1(recovery=policy))
```

(`--synthetic` also passes `settle_frames=10`, so that its short fake run ends the incident; leave it at the
default 90 with the camera.)

- `read()` blocks while it waits and reopens (with the defaults, up to about 27 s plus the opens);
  `cam.recovering` tells another thread that this is going on.
- When it gives up, `read()` raises `RecoveryFailed` (a `DeviceError`) whose last line says what to do.
- A single-threaded loop (a robot control loop, for example) that must not wait long can cap the wait:
  `Recovery(hold_s=1, max_reopens=0)` holds faulty frames back for about 1 s and then raises
  `RecoveryFailed` without reopening; a failed read raises at once. Handle it like any `DeviceError`.
- A camera found by name (`DeviceConfig.weevia_s1()`) is looked up by name again before each reopen. With
  two or more Weevia S1 connected, pass `usb_location=`: without it the reopen does not pick one: it counts a
  `reopen_failed` that says to pass `usb_location=`.
- Whether a reopen brings a dark or stopped eye back has not been established. See `Recovery` in the
  [API reference](../API.md).

## If it does not work

See [When something goes wrong](../README.md#when-something-goes-wrong) in the package README:

- **One eye goes black or stops moving** — re-insert the USB cable.
- **"Weevia S1 not found"** while reopening — the cable is still out, or Windows does not see the camera yet;
  raise `--wait`.
- **"frame read failed (timeout or camera unplugged)"** — check that the camera is still connected.
- **`handle_stall.py` ends with "Gave up after N reopen(s)"** (exit code 2) — re-insert the USB cable and run
  again.
- **`recovery_preview.py` ends with "DeviceConfig.recovery gave up"** (exit code 2) — do what its last line says:
  re-insert the USB cable; if it keeps happening, run `python -m opticmix_vision.doctor --open`.

## Next

[08 · Calibration file](08-calibration-file.md): install the calibration file for your camera and read it.

More examples (each takes `--synthetic`; see `--help`): `examples/health_monitor.py`
prints what `Device.health()` reports and what to do next, and `examples/stream_frames.py` sends both eyes over TCP
to another computer. Both were run with the camera: no problem in 900 frames, and 300 frames sent and
received on one computer (one unit, Windows 11, USB 3 direct, SDK 0.0.14, 2026-12-24).

## Rust

The Rust crate has `threaded_capture` and `handle_stall`. In a checkout of the repository, from
`rust/opticmix-vision`, without a camera:

```bash
cargo run --release --features test-support --example threaded_capture -- --synthetic --frames 60
cargo run --release --features test-support --example handle_stall -- --synthetic --frames 200 --wait 0
```

Output with `--synthetic` (generated frames); with the camera the numbers differ.

```text
$ cargo run --release --features test-support --example threaded_capture -- --synthetic --frames 60
negotiated: 1600x800 MJPG 90.0 fps (synthetic)
processed 60 frames, skipped 50 (frames read while the previous one was still being processed)
reader thread: late_frames 0, estimated_missed_frames 0, actual_fps 90.0 (frames the reader itself got late or not at all)

$ cargo run --release --features test-support --example handle_stall -- --synthetic --frames 200 --wait 0
Camera error after 99 frames: The right eye has sent the same image for 90 frames in a row: its stream has stopped. Re-insert the USB cable: unplug it and plug it back in. stall_frames=0 in DeviceConfig turns this check off.
Camera closed. If an eye stopped or the camera is gone, re-insert the USB cable now: unplug it and plug it back in. Reopening in 0 s (reopen 1 of 3).
read 200 frames, 1 reopen(s)
```

- `threaded_capture` moves the `Device` into a reader thread (`Device` is `Send`). Beside the processed and
  skipped frames it prints the reader's `Device` statistics, returned when its thread is joined.
- `handle_stall` prints its first line to stderr, as the Python example does.
- The Rust crate has nothing like `DeviceConfig.recovery` yet.
- With the camera: `threaded_capture` — same calls run on Windows on one camera in an internal check of this
  crate (not the statistics line); the example itself not yet. `handle_stall`: run with the camera once (one unit, Windows 11, published 0.0.12, USB direct): 900 frames, 0 reopens — the reopen path has not met a real stall.
