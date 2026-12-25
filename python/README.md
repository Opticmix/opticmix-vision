# opticmix-vision

Python SDK for the **Weevia S1** stereo infrared camera — a close-range stereo IR
camera with its own 850 nm (vendor spec) flood illuminator, presented to the host as a standard
UVC device.

No vendor driver, no GPU runtime. Two Python dependencies: `numpy` and `opencv-python`.
Camera controls and device listing run in a compiled extension that ships inside
the wheel, so there is nothing to build.

Install it from PyPI:

```bash
pip install opticmix-vision
```

On Windows x64 this installs a wheel — one abi3 wheel for Python 3.10 and newer;
installed and tested on 3.10, 3.12 and 3.14 (no camera). The same file is
attached to the GitHub release [v0.0.14](https://github.com/Opticmix/opticmix-vision/releases/tag/v0.0.14).
On Windows, verified on Windows 11 only. On Linux x86_64 it installs a
manylinux wheel — capture and reading the numeric controls' ranges and defaults supported on one verified setup (the published 0.0.9 wheel and crate), control writes not supported; see Linux below.
On Linux ARM64 (aarch64) it installs a `manylinux2014_aarch64` wheel (glibc 2.17 or newer), new in 0.0.13: installed and tested without a camera in emulated containers only (QEMU, Ubuntu 22.04 and 24.04); not run on an ARM computer (e.g. Jetson), and not run with the camera.
Known issue, on Windows and on Linux: one eye sometimes stops when the stream is reopened; cause not established — see [When something goes wrong](#when-something-goes-wrong).
There is no wheel for macOS, and macOS has not been run. Elsewhere pip tries to
build from source: Rust 1.88 or newer (on Windows also the Microsoft C++ Build
Tools). A source install has been checked on Linux x86_64 only (Debian 12
container, Python 3.11, Rust 1.88.0, no camera).

### Linux

**Supported on Linux x86_64, on one setup only (below): capture, and reading the ranges and defaults of the 10 numeric camera controls. Not supported: writing camera controls and the illuminator.** "Supported" means verified, on one setup only: one Weevia S1 unit,
Ubuntu 26.04.1 (kernel 7.0.0-44), x86_64, USB connected directly, the published 0.0.9 wheel and crate, two USB
re-insert cycles (2026-11-28; what was run is below). Not verified: a second unit, other distributions or kernels,
a USB hub, ARM (e.g. Jetson). Finding the camera by name (`DeviceConfig.weevia_s1()` without `device=`) ran in the same two cycles with one camera connected; refusing two cameras of the same name has not been run.
Known issue, on Windows and on Linux: one eye sometimes stops when the stream is reopened; cause not established — see [When something goes wrong](#when-something-goes-wrong).

From 0.0.4, PyPI also has a Linux
x86_64 wheel (`manylinux2014_x86_64`: glibc 2.17 or newer, Python 3.10 or newer),
so `pip install opticmix-vision` installs on Linux x86_64 without compiling
anything. The 0.0.6 manylinux wheel has been run with the camera once (one PC,
one camera, 2026-11-25): open, frames, recording and playback, read-only.

On a minimal system (a server, a slim container image) OpenCV needs `libGL.so.1`
from the system: on Debian/Ubuntu, `sudo apt install libgl1 libglib2.0-0`. Without it
`import opticmix_vision` still works, but everything that uses OpenCV, opening
the camera included, fails with `libGL.so.1: cannot open shared object file`.
In our container tests, installing `libgl1` and `libglib2.0-0` removed those
failures.

#### Linux permissions

To open the camera without `sudo`, your user needs read and write access to the
camera's `/dev/videoN`. On Ubuntu 26.04.1 the system's udev rules give every video
device the group `video` with mode 0660, and also give access to the user logged in
at the desktop. Over SSH or from a service, add the user to the `video` group. In a
container, the user also needs the host's video group ID (`--group-add`); not run
with the camera.

```bash
sudo usermod -aG video $USER     # then log out and back in; `id` lists video
```

[`linux/99-opticmix-weevia.rules`](https://github.com/Opticmix/opticmix-vision/blob/main/linux/99-opticmix-weevia.rules)
sets the same group and mode for the Weevia S1 only, for systems whose own rules
do not:

```bash
sudo cp linux/99-opticmix-weevia.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules   # then unplug the camera and plug it back in
```

The rule matches the USB IDs `1d6b:0200` together with a V4L2 name containing
`WN Dual Camera`: 1d6b is the Linux Foundation's vendor ID, which other devices
use too, so the IDs alone are not enough.

Opening the camera as a user other than root, with access from the desktop seat:
verified on 2026-12-02, on one setup only (Ubuntu 26.04, one PC, one Weevia S1
unit, four runs): a user not in the `video` group, with access from the desktop
seat (an ACL on `/dev/video0`) and no Weevia rule installed, read frames without
`sudo`. Not run with the
camera: access through the `video` group, through the rule, or in a container. The rule was checked without the camera: `udevadm test`
(systemd 259, Ubuntu 26.04.1) on a made-up sysfs tree laid out like the camera's
applied its group and mode, and did not apply them when the V4L2 name or the USB
product ID differed.

What has been run: on 2026-11-22, on an Ubuntu 26.04 (kernel 7.0) mini PC with
one Weevia S1 (firmware version not recorded) connected directly over USB
SuperSpeed, a candidate build of 0.0.3 from the same source negotiated
1600×800 MJPG at 90 fps. Over 20 seconds both
eyes changed on every frame: about 85.6 unique frames per second by our
measurement script, 88.95 per second by the kernel's buffer count, with no
kernel USB errors. The measurement opened the camera with
`DeviceConfig(layout="sbs", lr_order="first_is_right", backend="v4l2", device=0,
width=1600, height=800, fps=90, fourcc="MJPG", stall_frames=0)`
(`device` is the N of `/dev/videoN`; `stall_frames=0` because the script counted
repeated images itself).

From 0.0.4, `DeviceConfig.weevia_s1()` also finds the camera by name on Linux:
it picks the `/dev/videoN` capture node whose name contains `WN Dual Camera` in
`/sys/class/video4linux` (the node whose `index` is 0) and uses
`backend="v4l2"`. As on Windows, it stops when two match. Linux name lookup:
run with the camera once (one PC, one camera, 2026-11-25), and in the two USB re-insert cycles of 2026-11-28
below, with one camera connected; refusing two cameras of the same name has not been run with two cameras. To name the node yourself —
`DeviceConfig.weevia_s1(device="/dev/video0", backend="v4l2")`, with the
Weevia's own `/dev/videoN` (on a laptop `/dev/video0` may be the built-in
webcam).

From 0.0.7, `devices.list_devices()` lists the cameras on Linux too
(`backend="v4l2"`, the default there): one entry per video capture node, with the
N of `/dev/videoN` as its index, the USB device's sysfs name as its USB location
(e.g. `2-1`) and the USB IDs and link speed read from sysfs, as the doctor reads
them; `python examples/list_devices.py --verbose` prints them. It opens no device.
Run without a camera only (made-up sysfs trees); not run with the camera on Linux.

From 0.0.8, the explorer (`python -m opticmix_vision.explorer`) lists the cameras
on Linux too, from that list, and opens the one chosen with `backend="v4l2"` at its
`/dev/videoN`; `--usb-location` takes the sysfs name. It opens 1600×800 MJPG (the
mode list is not read on Linux). Its Settings window shows the controls, their
ranges and defaults, and writes nothing: every control, Reset to defaults and Load
preset are disabled.
Run without a camera only (made-up sysfs trees, fake widgets); not run with the
camera on Linux, and not run with a display on Linux.

Reading control ranges and defaults from the V4L2 driver (`Controls.describe()`, `Controls.driver_names`,
from 0.0.7; the defaults are shown, not written) has been run with the camera on Linux in two USB re-insert
cycles (one Weevia S1 unit, Ubuntu 26.04, one PC, USB connected directly, the published 0.0.9 wheel and crate,
2026-11-28): for the 10 numeric controls (brightness, contrast, hue, saturation, sharpness, gamma,
white_balance, backlight_compensation, gain, exposure) the Python package and the Rust crate printed, before
and while streaming, the minimum, maximum, step and default the camera sent, and wrote no control.
`auto_white_balance` and `auto_exposure` are printed with their current value only, as the auto switch of
`white_balance` and `exposure`; no default is printed for them, although the camera sends one. Capture on Linux
in the same cycles: 1600x800 MJPG at 90 fps negotiated; by the host clock 89.6 and 87.4 frames per second over
300 frames (Python, the camera opened with `DeviceConfig.weevia_s1()`, found by name) and 91.0 over 450 frames
(Rust), no repeated frame.

Verified on Linux on 2026-12-02, on one setup only (one Weevia S1 unit, Ubuntu 26.04, one PC, USB connected directly, x86_64, the published 0.0.10 wheel and crate, two runs after separate USB re-inserts):

- `python -m opticmix_vision.doctor --open`: 265 and 260 frames in 3 s, neither eye repeating the previous
  image, control writes by the SDK 0 before and after;
- recording and playback: `record_video.py` wrote 854 and 892 frames (MJPG, 10 s) and 188 and 205 frames
  (FFV1); each recording's `.json` frame count equalled its `.csv` rows and the frames `play_recording.py`
  read back. The Rust `record_video` wrote 449 and 448 frames; Rust `play_recording`, Python
  `play_recording.py` and `DeviceConfig.recording` read the same count back, and its `.csv` names the clock
  `v4l2_monotonic`;
- frame statistics: the `Device` and `Recorder` statistics in Python and Rust equalled a recount of the same
  run in both runs (the camera part of that check only);
- 2D export: `save_stereo_pairs.py`, `capture_dataset_npz.py`, `export_recording.py` (MJPG and FFV1
  recordings) and the Rust `export_recording` wrote 800x800 8-bit images, as many pairs as `pairs.csv` rows;
  in one connection with the left lens covered and one with the right, the covered eye showed no scene on
  all five (which lens was covered is the operator's statement).

This does not cover the recorders of later releases (0.0.11 and later): they have not been run with the camera
on Linux.

Not verified on Linux:

- writing camera controls, and the illuminator — not verified and not supported;
- listing the cameras with their USB IDs and link speed (`devices.list_devices()`,
  from 0.0.7) — not run with the camera on Linux;
- the viewer, the explorer and the other examples — `measure_fps.py` and `open_by_usb_location.py` have been run once with one camera (2026-11-25) (`list_controls.py`: see the paragraph above);
- a second unit, other distributions or kernels, a USB hub, ARM (e.g. Jetson), and more than one camera.

#### Docker

**Preview, not run with the camera.**
[`docker/Dockerfile`](https://github.com/Opticmix/opticmix-vision/blob/main/docker/Dockerfile) (no ROS; for ROS 2
see `ros2/README.md`, Docker) installs this package from PyPI, at the version pinned in the file
(`OPTICMIX_VISION_VERSION`), in a virtual environment on Docker's official Ubuntu image: 24.04 by default, 22.04
with `--build-arg UBUNTU=22.04`. It adds `libgl1` and `libglib2.0-0` for OpenCV; numpy and OpenCV are the versions
pip picks, not pinned. It runs as the user `weevia`, not root, and its command is the doctor. From the top folder
of this repository:

```bash
docker build -t opticmix-vision docker/
docker run --rm opticmix-vision
```

With the camera at `/dev/videoN` on the host (not run with the camera):

```bash
docker run --rm -it --device /dev/videoN --group-add "$(getent group video | cut -d: -f3)" \
    opticmix-vision python -m opticmix_vision.doctor --open
```

`--group-add` gives the container's user the host's numeric ID of the `video` group, which can differ from the
image's own. Run without a camera only (2026-12-07, no device passed in, Ubuntu 22.04 and 24.04 images): the
image built, and the doctor said `No Weevia S1 in the video device list.`

## Quickstart

```python
from opticmix_vision import Device, DeviceConfig

with Device(DeviceConfig.weevia_s1()) as cam:
    print(cam.mode.to_dict())   # what the driver actually negotiated
    frame = cam.read()          # raises on failure, never returns an empty frame
    left, right = frame.left, frame.right   # each (800, 800) uint8
```

`DeviceConfig.weevia_s1()` finds the camera **by name** and applies the settings
measured on it: both eyes side by side, the first half is the **right** eye
(measured on one unit, 2026-09-16), 1600×800 MJPG at 90 fps. It does not pick a camera by index — plugging in any
other camera shifts the order, and a laptop webcam is often listed first.
Override any field, e.g. `DeviceConfig.weevia_s1(fps=60)`. Finding the camera by name (in the Rust core since 0.0.3): verified with the published 0.0.7 wheel on one Weevia S1 unit, Windows 11, one PC, two-level USB hub, two USB re-insertions, read-only, with one camera of that name connected; refusing two cameras of the same name has not been run with two cameras. On Linux it reads `/sys/class/video4linux` instead (run with the camera once, one PC, one camera, 2026-11-25, and in two USB re-insert cycles, one unit, Ubuntu 26.04.1, USB connected directly, the published 0.0.9 wheel, 2026-11-28).

Each frame carries `host_ns`, the host clock when it was read. For the capture driver's own time stamp
(`frame.driver_ns`), open with `DeviceConfig.weevia_s1(backend="msmf")` on Windows — the camera is found by
name in the Media Foundation list, and its controls are then the OpenCV fallback (no ranges or defaults) — or
use V4L2 on Linux; DirectShow, the Windows default, gives none. `python examples/measure_fps.py --backend msmf`
prints both. On one PC (Windows 11) with one camera (2026-11-24, once) the first Media Foundation time was about 364,400 s — not the start of streaming; on this PC it was within a few seconds of Python's `time.perf_counter_ns()` (compared across two runs by file times, not within one process), but what the clock's zero is has not been established. Use differences between frames, not the absolute value. Through MSMF, OpenCV asks Media Foundation for RGB, and the time is that converted sample's; run with the camera once (one PC, one camera, 2026-11-24): through MSMF 276 of 900 frames per eye repeated the previous image while the driver-time intervals were 11.11 ms (mean, min and max) — `driver_ns` does not show whether a new image arrived; cause not established. With the published 0.0.11 wheel (one Weevia S1 unit, Windows 11, one PC, two-level USB hub, two USB re-insert cycles, 2026-12-04): `measure_fps.py --backend msmf` printed driver-time intervals of 11.11 ms in both cycles while 281 and 277 of 900 frames repeated the previous image in both eyes — through this Python path the driver time does not show when a frame arrived. DirectShow: 0 of 900 and 0 of 450; Rust (Media Foundation, no conversion): 0 of 450, driver-time intervals 0.01 to 16.90 ms (mean 11.23). See `StereoFrame` in `API.md`.
V4L2 (Linux): `examples/measure_fps.py` has been run with the camera once (one PC, one camera, 2026-11-25,
the 0.0.6 wheel).

`examples/quickstart.py` runs this end to end; `python -m opticmix_vision.viewer`
and `python -m opticmix_vision.explorer` open the same camera in a window.
Step-by-step: the [tutorials](https://github.com/Opticmix/opticmix-vision/blob/main/python/tutorials/README.md)
(the `tutorials/` folder next to this README).

The explorer takes `--frames N` (the window closes itself after N frames, exit code 0; 2 if the stream fails, no
camera is found, or the window is closed before N frames), `--read-only` (the Settings window shows every control and
writes none — refused writes say `read-only: not written` — the top bar shows READ-ONLY next to LIVE or IDLE (not
while it shows ERROR); always on on Linux; a write count other than 0 exits with code 2) and `--seconds S` (the
window closes after S seconds, even while reading a frame hangs, exit code 2, `last_error: time limit`; no limit by
default, 120 seconds with `--frames`). When it closes it prints one summary line in the viewer's form,
`[explorer] frames N saved S fps F elapsed T s writes W`, with ` repeated R`, ` read-only` and ` last_error: ...`
when they apply; `writes` counts the camera control writes this process sent, failed ones included
(`controls.write_counts()["_attempts"]`) — only the control writes the SDK sends; it does not include the format
negotiation when the stream opens, or the writes the Linux kernel driver sends when it opens the camera. An unknown
or abbreviated option exits with code 2 before any window or camera opens. Run without a camera only
(`--synthetic`); not run with a camera.

In the viewer, `s` saves a left/right PNG pair and `v` starts and stops a
recording (the files `examples/record_video.py` writes, in `--out`, default
`captures`); `h` lists the other keys. A key held down saves, records or toggles
once: the same key again within 0.6 s is ignored (the window says so once per
press), so press it again after a pause. A keyboard repeat delay set longer than
0.6 s in the OS lets one repeat through.
`--read-only` (from 0.0.11; always on on Linux, where writing camera controls is not supported) writes no
camera control: only `q`/`Esc`, `s`, `v`, `n`, `p`, `c`, `h` and the playback keys act; `l`/`L`, `e`/`E`,
`g`/`G`, `a`, `P` and any other key are refused before they reach the controls (`read-only: … not written` on
screen and in the console), `--preset` is refused, and the top line shows `READ-ONLY`. Run with the camera twice, 3000
frames each, without an error (one unit, Windows 11, USB 3 direct, SDK 0.0.14, 2026-12-24); refusing a key or `--preset`:
simulated controls only.
Each save and recording gets a `.json` next to it with the negotiated mode, the
camera's layout and left/right order, device name, installed calibration files,
every control value and the SDK version (`opticmix_vision.recording.capture_info`); a recording's `.json` also lists the
LED, exposure and gain changes made while recording and the values at the end. A
compressed (MJPG, the default) recording does not have the camera's pixel values.
With `--lossless` the viewer records FFV1 `.mkv`: the lossless file keeps the pixel values the SDK delivered (generated frames only; not run with the camera).
With the opencv-python 4.12 and 4.13 wheels FFV1 writing failed now and then (one Windows PC, generated
frames; not with 4.14 or 5.1): see `opticmix_vision.recording` in `API.md`.
Lossless takes longer per frame to write than MJPG, so it may not keep up with
90 fps; the REC line and the `.json` count the frames missed while recording.
The viewer's `v` runs alongside the preview and may not keep up with 90 fps even
with MJPG: to record every frame, use `examples/record_video.py` first (it records
with no window), then a lower `--fps` or `examples/capture_dataset_npz.py`.
A thread encodes while the window draws; a frame that finds its queue full is not
recorded, and the REC line, the `.json` (`dropped_frames`) and the message when
recording stops count it. `dropped_frames` is an exact count; `estimated_missed_frames` is estimated from the recorded frame times and can be lower than `dropped_frames` (with the camera, one Weevia S1 unit, Windows 11, one PC, two-level USB hub, 2026-11-26, Rust `record_video`: dropped 8 and 25, estimated missed 6 and 21). Read them separately. A queue does not make lossless keep up with 90 fps: the frames it
cannot take are dropped and counted. Stopping writes the frames still queued first. The
`.json` says where its control values come from and when the viewer read them
(`controls_source`, `controls_read_at`).
Recording with `v` was checked with the camera in two runs with `--read-only`, with the cable re-inserted before
each: 1170 and 1438 frames recorded, about 46 and 45 missed, none dropped by the queue (one unit,
Windows 11, USB 3 direct, SDK 0.0.14, 2026-12-24). A full queue in the viewer: generated frames only. An earlier run (one PC, one camera, 2026-11-24; 0.0.5, before the
writing thread) recorded 392 frames, about 130 missed, with no stall error. Lossless recording and the `s` key's `.json`:
generated frames only; not run with the camera. The Rust crate records and plays the same MJPG
`.avi` files; lossless recording is Python only. Rust recording and playback on Windows: verified with the camera in two USB re-insert cycles (one Weevia S1 unit, Windows 11, one PC, two-level USB hub, from the 0.0.10 source before release, 2026-11-26 and 2026-11-29): `record_video --seconds 5` wrote 433 and 413 frames with their `.csv` and `.json`; late 8 and 13, estimated missed 13 and 22, dropped by the write queue 14 and 31 (files written to an external USB disk; cause not established); Rust `play_recording` and Python `play_recording.py` read 433 and 413 frames back with the same late and missed counts. Not verified: pausing, left and right by covering a lens, a direct USB connection, a second unit. An earlier run (2026-11-25, 10 s, 881 frames, estimated missed 5, dropped 0) was made with the capture code before 0.0.10.

The viewer's top line shows the frame index, frames per second over the last 30
frames, and how many frames came late or are estimated missing:
`Device.actual_fps`, `Device.late_frames` (an interval over 1.5 frame periods) and
`Device.estimated_missed_frames`. They are estimated from host times (`host_ns`),
not read from a device frame counter, so a late frame can be delivery jitter rather
than a lost frame. With the camera, the `Device` and `Recorder` statistics in Python and Rust equalled a recount of the same run in separate USB re-insert cycles (one Weevia S1 unit, Windows 11, one PC, two-level USB hub, Python with the published 0.0.8 wheel, Rust from source, 2026-11-26). Not verified: a second unit, a direct USB connection on Windows, a USB hub on Linux. Verified on Linux, on one setup only: on 2026-12-02 (one Weevia S1 unit, Ubuntu 26.04, one PC, USB connected directly, the published 0.0.10 wheel and crate, two USB re-insert cycles) the four equalled the recount in both runs — the camera part of that check only.
The `LED …  exp …  gain …` line shows the values the viewer knows, and ends with
`(as opened + viewer's writes)`: every control is read from the camera once when the viewer opens, then changed only by the viewer's
own keys and presets (the value read back after each write). The `.json` of `s` and
`v` has the same values. A control whose write was refused is read once again, and
`n`, `p` and `P` read every control; a change made by another program shows when the
viewer is opened again.

The next line shows each eye's share of saturated pixels (value 255, or
`--saturation-level N` and above), for setting the LED and exposure. `n` saves every
control as a new preset (`--preset-name`, default `viewer_<time>`; an existing one
is not replaced), `p` steps through the presets saved from this camera's model,
then `defaults` (the camera's own defaults, as the explorer's Reset to defaults and
`presets load defaults`), and shows what loading one would change without writing,
and `P` writes it in one `set_many()` (`reset_to_defaults()` for the defaults);
`--preset NAME` loads one before the first frame. `c` shows the installed
calibration file — serial, file, each eye's size, fx fy cx cy and distortion, and the
baseline, t and rotation between the eyes — read from the file, not the camera
(`c` again hides it). A preset that does
not fit the camera is refused with the reason and nothing written; each write's
result (written, refused, or a value the camera did not keep) is shown and logged,
and a load made while recording goes into the recording's `.json`. Presets, the
defaults and `c`: Run on generated frames only; not run with the camera.

For another camera, build `DeviceConfig(layout=..., lr_order=..., device=...)`
yourself (`device` is then an index; plugging in another camera changes it). `layout` and `lr_order` then have no defaults — the SDK will not guess
how two eyes are packed into one frame, because guessing wrong silently mirrors
everything downstream. To check the order, stand behind the camera, looking where
it looks, cover the lens on your left with a finger, and see which image goes dark.

### Capture modes

The camera reports these itself:

| Format | Resolutions | fps |
|---|---|---|
| MJPG | 2560×800, 1600×800, 1280×400, 800×400 | 30 – 90 |
| YUY2 | same four | 10 – 45 |

At 1600×800 each eye is 800×800. The driver may not give you the mode you asked
for — read `cam.mode` rather than assuming. Request the fourcc: without
`fourcc="MJPG"` taking effect, the stream has run at 9.3 fps (measured 2026-09-13, one unit).

### Stereo packing

| `layout` | frame shape | split |
|---|---|---|
| `sbs` | (H, 2W) | left half / right half |
| `tb` | (2H, W) | top half / bottom half |
| `plane_pack` | (H, W, 2) raw, needs `CAP_PROP_CONVERT_RGB=0` | channel 0 / channel 1 |

`lr_order` is `first_is_left` or `first_is_right`.

## Camera controls

`cam.controls` covers every control the camera advertises — the same set the Windows driver's property
page (and the vendor's AMCap tool) shows. Ranges and defaults come from the device, not from this package.
Reading the controls, with the ranges and defaults the camera reports: verified with the published 0.0.7 wheel and again with the published 0.0.11 wheel (2026-12-04), each on one Weevia S1 unit, Windows 11, one PC, two-level USB hub, two USB re-insertions, read-only. Writing them: measured with the earlier Python implementation. Writes through the Rust core (since 0.0.3; the 0.0.11 wheel uses it) are not counted as verified; what they have been run for with the camera is listed below the table.

```python
cfg = DeviceConfig.weevia_s1()
with Device(cfg) as cam:
    c = cam.controls
    c.describe("gain")          # current, min/max/step, device default, units, verification status
    c.set("gain", 28)           # does not wait — returns WriteResult(status="pending")
    c.set_many({"auto_exposure": "manual", "exposure": -5})   # mode and value in one write
    c.flush()                   # wait for queued writes
```

| control | kind | on this camera |
|---|---|---|
| brightness, contrast, gamma | int | 0–100; image effect not verified |
| sharpness | int | 0–100. An effect on the image has not been confirmed: in one measurement (one Weevia S1 unit, Windows 11, the 0.0.11 wheel, 2026-12-03) writes of 100, 0 and 28 read back equal, and the image statistic measured (Laplacian variance) changed by at most 1.0 %, less than the 5 % the test required |
| gain | int | 0–255. Once, 8 was accepted and read back as 0 while auto exposure was on (one unit, earlier Python implementation); the cause is not known. Gain writes with manual exposure are not counted as verified (see the Rust-core writes under the table) |
| backlight_compensation | int | the IR illuminator — see below |
| exposure | int | −13–0 in the driver's units (`log2_s_nominal`); not converted to time, because −3 ran at 35–38 fps where 125 ms would give 8 |
| auto_exposure | `manual`/`auto` | readable here (OpenCV reports −1). Switching back to `auto` once froze one eye for about 1 s; it recovered by itself |
| auto_exposure_priority | bool | only matters in auto. The camera reports 5 (range 5–5) instead of 0/1; writing it is untested |
| power_line_frequency | `disabled`/`50hz`/`60hz` | the device default is `disabled`; the 60 Hz seen at start appears to come from the Windows driver |
| hue, saturation, white_balance, auto_white_balance | — | advertised, but no effect is expected on this mono sensor |

Focus, zoom, pan, tilt and iris are not advertised — the lens is mechanically fixed. The driver still answers
for iris, which is why AMCap shows that row; the SDK does not expose it.

The table was measured with the earlier Python implementation, except the sharpness row. Writes through the Rust core, not counted as verified: on 2026-12-03 (one Weevia S1 unit, Windows 11, one PC, two-level USB hub; the published 0.0.11 wheel through DirectShow, and for `gain` 28 → 40 the 0.0.11 C library) these writes read back as written — `backlight_compensation` 24, 16 and 0 in one open; `sharpness` 100, 0 and 28 in two runs; `gain` 28 → 40 in two USB re-insert cycles; and once, a preset load back to the earlier values (50 → 96, 0 → 28, −3 → −5). The `reset_to_defaults()` write of the same day (`backlight_compensation` 96 → 50, `gain` 28 → 0, `exposure` −5 → −3) is verified on one setup only (see below). Only for the illuminator and sharpness writes was the image measured, one control at a time (see IR illuminator; for sharpness an effect on the image has not been confirmed — see its row).

**Writing is risky on this camera.** On the units we have tested, a control write has occasionally been
followed by one eye's stream stopping until the USB cable was re-inserted. Every write goes through one guard: equal values are skipped, requests inside
the interval collapse to the latest value, and writes are spaced at least 50 ms apart (the camera
vendor's minimum between exposure commands is 12 ms; 50 ms leaves margin; used for every control). The explorer's sliders
write once when released and the viewer's keys once you stop pressing, so a drag is one write, not dozens.
The guard does not make writes safe. **Write once at startup.** Right after an exposure change the two eyes can
disagree in brightness for about 90 ms (measured on one unit) — drop those frames before stereo matching or
training. Writing exposure while
`auto_exposure` is `auto` raises `ControlStateError`; give both in one `set_many`. The 90 ms figure was measured with the earlier Python implementation and has not been re-measured through the Rust core. Through the Rust core (the 0.0.11 wheel, one unit, 2026-12-03, once), the open after a preset load that wrote three controls stopped with the SDK left eye all 0; the same stop has also followed opens with no write (see "One eye goes black or stops moving").

A `written` result only means the driver accepted the value. Every write is read back:
`result.readback` is what the camera reports afterwards and `result.kept` says whether it matches — on
this camera a gain of 8 was accepted and read back as 0 while auto exposure was on (measured with the earlier Python implementation). Through the Rust core, the writes listed under the table read back as written.

`plan_reset()` lists what differs and writes nothing; `reset_to_defaults()` writes those values — verified on
one setup only (one Weevia S1 unit, Windows 11, two-level USB hub, the published 0.0.11 wheel, 2026-12-03, once,
`python -m opticmix_vision.presets load defaults`): it wrote the three values that differed, each read back as
written, and the next open read the same three values, at 32.7 frames per second. Not run: Linux, a second unit,
a direct USB connection, the C library's reset. It leaves auto/manual modes alone. `snapshot()`/`restore()` undo your own changes.

Presets keep a set of values in a file. `c.save_preset(path)` reads every control (value, units, the
auto/manual modes) into JSON with the camera model and the SDK version; `c.plan_preset(path)` lists what
loading it would change; `c.load_preset(path)` writes what differs in one `set_many()` and returns each
result with `kept`. The whole file is checked first — another model, a control this camera lacks, other
units or a value out of range raise `PresetError` with nothing written. Controls with no effect on the mono
sensor are saved but not written unless `include_mono=True`, as with `plan_reset()`. On the command line,
`python -m opticmix_vision.presets save NAME` / `load NAME` / `list` / `show NAME` use a preset folder beside
the calibration folder; the explorer's Settings window has Save preset… and Load preset…, and the viewer has
the `n` / `p` / `P` keys and `--preset NAME` (below). With the camera, not counted as verified: loading a
preset equal to the camera's values wrote nothing (one unit, Windows 11, from source, 2026-11-24, once); loading
one that differed in three controls wrote them and they read back as written (one unit, Windows 11, the published
0.0.11 wheel, 2026-12-03, once), and the next open stopped with the SDK left eye all 0. The viewer's and the
explorer's preset keys and buttons: not run with the camera. Writing a preset to the camera writes several
controls at once — see **Write once at startup** above.

The old OpenCV-style `cam.set_prop("CAP_PROP_EXPOSURE", -5)` goes through the same guard. It takes whole
numbers for integer controls: `set_prop("CAP_PROP_GAIN", 28.5)` raises `ValueError`.

On Windows the SDK talks to DirectShow directly (no extra dependency), and it reads controls while OpenCV
streams. If that fails, it falls back to OpenCV, which has no power line frequency, no
low-light compensation and no ranges — `cam.controls.backend_note` says so. The property page opened by
AMCap or `CAP_PROP_SETTINGS` writes outside the guard. Reading through DirectShow with the Rust core: verified with the published 0.0.7 wheel (above); the fallback to OpenCV: measured with the earlier Python implementation.

## IR illuminator

The illuminator is exposed as the UVC backlight-compensation control.

```python
from opticmix_vision import LedControl

led = LedControl(cam)    # cam is an open Device
led.set(96)              # writes, and returns the driver's readback
```

The ceiling of 96 was seen on two units; the dead zone and the onset were swept
on one. **0–16 is off** — no pixel rose more than 10 DN above the off frame.
Light first appears at **24** and grows to **96**. Values above 96 are ignored; 112, 128 and
255 all read back as 96. So the usable range is 24–96, and the normalized
0.0–1.0 interface takes `value_range=(0, 96)` and rounds to a whole number before writing.
The figures in this paragraph: measured with the earlier Python implementation. Through the Rust core (the published 0.0.11 wheel, one unit, Windows 11, one open, 2026-12-03; not counted as verified): 24, 16 and 0 read back as written; at 24 part of the scene was lit (3.3 % and 4.5 % of the left and right image, against the image at 0) and at 16 next to none (under 0.01 %); values above 96 were not written. Switching on from 0 within one open was not shown: 96 written over 0 read back 96 and the image did not change in that open; a later open was lit.

A readback only means the driver accepted the number. Check the image — and note
that frame mean is a poor check here, because the illuminator lights part of a
185° (vendor spec) field: on one unit a lit patch went from 62 to 238 DN while the
frame mean moved 1.7 DN.

Illuminance, working distance and beam coverage have **not** been measured, so
this package publishes no such figures.

## Without a camera

`opticmix_vision.synthetic` drives the viewer and the explorer with generated
frames (`python -m opticmix_vision.explorer --synthetic`): the window, keys and
saving run with nothing attached; the camera's own capture path does not. It is a
generator, not measured data. The examples
that open a camera, other than `quickstart.py` and `lerobot_record.py`
(which takes a recording, `--recording`), take `--synthetic` as well;
`torch_dataloader.py` needs no camera — see [examples/README.md](https://github.com/Opticmix/opticmix-vision/blob/main/python/examples/README.md).

A recording written by `examples/record_video.py` or the viewer's `v` key can be read
back the same way as the camera: `Device(DeviceConfig.recording("recording.avi"))` — see
`examples/play_recording.py`. `cam.playback` seeks (by frame or by seconds), plays
at the recorded pace (`real_time`, from the recording's CSV) at any `set_speed`,
loops and pauses; `cam.mode` and `cam.recording_info` give the mode and control
values it was recorded with, and `playback.recorded_time` makes `host_ns` the
recorded time (and `driver_ns`/`driver_clock` the driver time stamp the CSV kept, where the
capture backend gave one — not with DirectShow; run without a camera only, not run with the camera). Watch one in the viewer with
`python -m opticmix_vision.viewer --recording recording.avi`: space pauses, `,`/`.`
step one frame, `[`/`]` jump one second, `-`/`+` change the speed, the bar under the
image seeks, and the window stays on the last frame until `q`. `cam.playback` also
gives the late / missed estimates over the whole recording, and `status`
(`"playing"`, `"paused"`, `"ended"`). `play_recording.py` reading a recording back, seeking and
looping: verified with the published 0.0.7 wheel and again with the published 0.0.11 wheel (2026-12-04), each on one Weevia S1 unit, Windows 11, one PC, two-level USB hub,
two USB re-insertions, read-only (the files were written and read back with the same frame count — not that both eyes showed the scene in every recording: see "One eye goes black or stops moving"); real-time pacing and the speed factor at 2: run with the published 0.0.11 wheel in the same two cycles (2026-12-04), ending without an error — the pace was not timed; pausing and playback in the viewer:
generated recordings only (`record_video.py --synthetic`). With the published 0.0.11 wheel (same scope, 2026-12-04),
`record_video.py` recorded 832 and 855 MJPG frames in 10 s (83 and 85 per second), and with `--lossless` 325 and 336 FFV1 frames — about
33 per second, the read-and-record loop rate; `play_recording.py` read each back with the same count. Every public name is in
[API.md](https://github.com/Opticmix/opticmix-vision/blob/main/python/API.md).

### Recordings as MCAP (ROS 2 profile)

`opticmix_vision.mcap_export` converts a recording (the video, `.csv` and `.json`
a `Recorder` wrote) to one MCAP file in the ROS 2 profile, without ROS installed. A camera recording was converted
and read back: 888 frames per eye (one unit, Windows 11, USB 3 direct, SDK 0.0.14, 2026-12-24). It needs the `mcap` package,
which `opticmix-vision` does not install:

```bash
pip install mcap
python -m opticmix_vision.mcap_export recording.avi recording.mcap
python -m opticmix_vision.mcap_export recording.avi recording.mcap --camera-info left.yaml right.yaml
```

| Topic | Message | `frame_id` |
|---|---|---|
| `/weevia/left/image_raw` | `sensor_msgs/msg/Image`, `mono8`, CDR | `weevia_left_optical_frame` |
| `/weevia/right/image_raw` | `sensor_msgs/msg/Image`, `mono8`, CDR | `weevia_right_optical_frame` |
| `/weevia/left/camera_info`, `/weevia/right/camera_info` | `sensor_msgs/msg/CameraInfo`, only with `--camera-info` | as the image |

- Left and right: the left topic is the left half of the recording, the left eye after the camera's `lr_order` was
  applied when it was recorded — the same split `DeviceConfig.recording` plays back.
- Time: each message's `log_time`, `publish_time` and `header.stamp` are the frame's `host_ns` from the recording's
  `.csv` — the host's monotonic clock when the SDK read the frame, not a camera or exposure time and not wall-clock
  time (a bag's start shows a date near 1970). Both eyes of a frame share it. `driver_ns` and `driver_clock` are not
  exported. The file's `opticmix_vision` metadata record and each channel's metadata say so.
- Pixels: the frames as playback decodes them. An MJPG recording does not have the camera's pixel values; an FFV1
  recording has the values the SDK delivered.
- `--camera-info` takes two camera_info YAML files (the camera_calibration_parsers format, `data: [...]` lists), left then right,
  and copies them as they are into every frame, with that frame's stamp.
- Without `mcap` it stops with exit code 2 and says what to install; a recording without frames, without its
  `.csv`, or that cannot be read stops with exit code 1 and leaves no output file.
- Which to use: this module for one `.mcap` file with the uncompressed `Image` per eye (and `camera_info`, needs
  `mcap`); `examples/to_ros2_bag.py` for a rosbag2 folder (MCAP or SQLite 3) with a `CompressedImage` per eye (PNG,
  or JPEG with `--jpeg`), no `camera_info` (needs `rosbags`).

Checked without the camera, `--camera-info` included: generated recordings read back with the `mcap` reader (frame count, times, left and
right, pixel bytes); `ros2 bag info` (ROS 2 Jazzy, Docker) listed the four topics with their counts.

## Calibration

A calibration file belongs to one unit: a fisheye (Kannala-Brandt, `cv2.fisheye`)
model per eye and the left-to-right rotation and translation (mm), in JSON. The
camera does not report a serial number, so you install the file for your camera
once:

```
python -m opticmix_vision.calib add D:/S1-NNNN.json   # install the file for your camera
python -m opticmix_vision.calib list                  # what is installed, and where
```

A calibration file can be downloaded at opticmix.kr/calib by the label on the front of the camera: enter its
12 characters (S1-NNNN-XXXX), and the file made for that label is saved as `S1-NNNN.json`; install it with
`calib add` as above. Not every camera's file is stored there yet. Preview: checked without the camera, with one unit's file (2026-12-20) — downloaded and
installed with `calib add`; the downloaded file has not been run through `calib check` on its camera.
`calib add` takes the file, not the label.

The file is checked before it is installed (format, and that it carries an
S1-NNNN serial) and stored under that serial: `%APPDATA%\opticmix\calib\` on
Windows; on Linux `$XDG_CONFIG_HOME/opticmix/calib/` or `~/.config/opticmix/calib/`
(on Linux, installing a file and reading it back through `cam.calibration` has been run on one unit,
2026-12-05 — see the end of this section). After that:

```python
from opticmix_vision import Device, DeviceConfig

with Device(DeviceConfig.weevia_s1()) as cam:
    c = cam.calibration              # StereoCalibration
    print(c.left.K, c.left.D, c.extrinsics.R, c.extrinsics.t)
```

`cam.calibration` uses the installed file when there is exactly one; with more
than one it raises and lists them — keep only the file for the camera you use.
Using two cameras at the same time is not supported; with two connected, open one by
its USB location (see "Two Weevia S1 are connected" under When something goes wrong).
The installed file is still not matched to the camera (no USB serial). The video does not need a
calibration — without one, only `cam.calibration` raises, and its message says
what to do.

`calib show` prints what a file holds, read from the file (the camera is not opened):

```
python -m opticmix_vision.calib show                    # the installed file
python -m opticmix_vision.calib show S1-NNNN            # one of several installed files
python -m opticmix_vision.calib show D:/S1-NNNN.json    # a file, installed or not
python -m opticmix_vision.calib show --json             # the same as JSON (calib.show() in Python)
```

For each eye: the model, the eye size (and the mode it is for), fx, fy, cx, cy and the
distortion k1..k4. Between the eyes (left to right, `p_right = R @ p_left + t`, mm):
the baseline, t, all nine values of the rotation matrix R, its Rodrigues vector in
rad and in degrees, and the rotation angle and axis. Also the file's sha256 (the
value a recording's `.json` lists), its `meta` block, and whether `cam.calibration`
uses it. It says `installed file, not matched to this camera (no USB serial)`: the
camera cannot confirm the file is its own. With no file installed, or several and no
serial named, it says what to do. `calib show` has been run without a camera only
(made-up calibration files); not run with the camera.

**The SDK cannot check that a file belongs to the camera you opened** — the camera
does not send a USB serial number, so another unit's file loads without an error.
`calib check` shows in numbers whether a file fits the connected camera:

```
python -m opticmix_vision.calib check                         # the installed file
python -m opticmix_vision.calib check --file D:/S1-NNNN.json  # a file that is not installed
python -m opticmix_vision.calib check --pairs-dir captures/x  # saved PNG pairs instead of the camera
```

Point the camera at a textured scene in view of both eyes, such as printed text or
a bookshelf. It reads 10 pairs of frames, matches features between the eyes and
prints how far the matches lie from the epipolar lines the file predicts (median,
95th percentile, share within 1 px and 2 px), and the share of points with positive
disparity — near 0 means the file's left and right are swapped against the
camera's. **It shows the numbers only; there is no pass/fail threshold.** With too
few matches it says so and exits with code 2. From Python, `calib.check(cam)`
returns the same numbers as a `CheckResult`; `examples/calibration_check.py` shows
it. If the median is far above the 0.44 px below, the file may be another unit's:
compare its serial with the label on the camera. `calib check` with the camera:
verified on Linux, on one setup only (one Weevia S1 unit, Ubuntu, one PC, USB connected
directly, 2026-12-05, two runs after separate USB re-inserts, no control written by the SDK) — see the
end of this section. On Windows it has been run without a camera only (generated frames and
generated PNG pairs); not run with the camera.

**When more than one file is installed** (or with `--all`, or `--file` given more
than once), `calib check` reads the frames once and prints one row per file —
serial, median, 95th percentile, share within 1 px, share of positive disparity —
and names the file with the smallest median. The smallest is not necessarily this
camera's file: if every median is far above 0.44 px, none of them may be. Keep
only the file whose serial matches the label on the camera
(`calib.compare_pairs` does the same in Python).

Run against the camera (Windows, once each): on one camera, a file that had fit
it in an earlier check, installed with `calib add <file>` and read back through
`cam.calibration`, gave a median epipolar error of 0.44 px (USB 2 link). Its
`left` and `right` are the same eyes as `cam.read().left` and `.right` (on that
camera, 97.9 % of matches had positive disparity; with the eyes swapped, 7.9 %).
On one other camera the same file gave 30.4 px. Both values came from the
calculation `calib check` runs, before the command existed; they tell a file that
fits from one that does not, and are not a precision figure. Downloading a file by
its label and installing it has been checked without the camera only (one unit's
file, 2026-12-20).

Run against the camera on Linux (one Weevia S1 unit, Ubuntu, one PC, USB connected directly,
2026-12-05, two runs after separate USB re-inserts, no control written by the SDK), with a file made for
that unit as the only installed file. `calib check` read it through `cam.calibration` and gave
medians of 0.48 and 0.71 px, with 98.9 and 99.4 % of matches at positive disparity (0.4 % with
the eyes swapped). Installing and reading the file this way is not counted as verified.
`calib check --all`, with two other units' files given by `--file`, printed 0.58 and 0.76 px for
that unit's file and 11.90 and 11.00 px and 24.95 and 24.32 px for the other two, and named that
unit's file as the smallest median in both runs — verified on that setup only. These, too, are
not a precision figure.

### Rectification (preview, not run with the camera)

Rectification turns both fisheye eyes into flat (pinhole) images in which a point of the scene lies on the
same row in the left and the right image. It reads the calibration file; it does not make one.

```python
from opticmix_vision import Device, DeviceConfig
from opticmix_vision.rectify import remap_pair, stereo_rectify_maps

with Device(DeviceConfig.weevia_s1()) as cam:
    maps = stereo_rectify_maps(cam.calibration)       # once: the installed file
    f = cam.read()
    left, right = remap_pair(f.left, f.right, maps)  # every frame
```

- `stereo_rectify_maps(calib, *, rectified_hfov_deg=90.0, new_size=None, map_type=None)`: `calib` is a
  `StereoCalibration`, the path of a calibration file, or `None` for the installed file. `rectified_hfov_deg` is
  the horizontal field of view of the flat images (above 0 and below 180 degrees): smaller keeps more detail in
  the middle, larger keeps more of the edges; what lies outside it is cut off. `new_size` is their (width,
  height), the eye size by default. `map_type` `cv2.CV_16SC2` gives smaller (fixed-point) maps than the default
  `cv2.CV_32FC1`. The result holds the maps and `R1`, `R2`, `P1`, `P2`, `Q` in OpenCV's `stereoRectify` form.
- `remap_pair(left, right, maps)` applies them (`cv2.remap`). Frames of another size than the calibration's eyes
  are refused with a message naming the mode to open. It works the same on frames from a recording
  (`DeviceConfig.recording`) and from `opticmix_vision.synthetic`.
- If rows do not line up after rectification, the file may be for another camera:
  `python -m opticmix_vision.calib check`.

The maps are computed in the Rust core and match OpenCV's `cv2.fisheye.initUndistortRectifyMap` in the tests
(made-up calibrations). Run without a camera only (generated frames and made-up calibrations); not run with
the camera, and no accuracy is claimed.

## When something goes wrong

- **Opening an issue?** Paste the output of `python -m opticmix_vision.doctor` into it:
  OS, Python, SDK and OpenCV versions, the video devices, each camera's USB details
  (VID:PID, USB device revision, link speed) and the installed calibration — without
  opening the camera. `python -m opticmix_vision.doctor --open` also opens it and adds
  the mode, 3 s of frame timing, stalled eyes and every control's value and range; it
  writes no control. `doctor --open` (its report includes everything the doctor prints without `--open`): verified with the published 0.0.7 wheel and again with the published 0.0.11 wheel (2026-12-04), each on one Weevia S1 unit, Windows 11, one PC, two-level USB hub, two USB re-insertions, read-only. On Linux: verified on 2026-12-02, on one setup only (one Weevia S1 unit, Ubuntu 26.04, one PC, USB connected directly, the published 0.0.10 wheel, two USB re-insert cycles): 265 and 260 frames in 3 s, neither eye repeating the previous image, control writes by the SDK 0 before and after.
- **One eye goes black or stops moving.** On the units we have tested, one eye's
  stream has occasionally stopped; re-inserting the USB cable brought it back.
  `read()` raises `DeviceError` saying which eye once it has sent the byte-identical
  image 90 frames in a row. Turn the check off with
  `DeviceConfig.weevia_s1(stall_frames=0)`.
  The check needs 90 frames: a shorter capture can end without an error with one eye black, or both. Seen on
  one unit and one PC: on 2026-11-25 (the published 0.0.7 wheel), on the third and fourth opens after a USB
  re-insertion, two 0.6 s recordings made with `examples/record_video.py` (48 and 33 frames) had the left eye
  at 0 in every pixel from the first frame; on 2026-11-26 (the published 0.0.8 wheel), on the third open after
  a USB re-insertion, a 10 s recording made with `examples/record_video.py` had 11 frames, about one a second,
  with both eyes at 0 in every pixel from the second frame - the example printed the arrival rate (1.0 per
  second) and the estimated missed frames, exited normally and raised no error; the recording after the next
  re-insertion had 906 frames at 90.5 per second. The cause has not been established. Look at both eyes and
  the arrival rate of a recording before relying on it.
  Seen on Linux too: on 2026-12-05 (one Weevia S1 unit, Ubuntu 26.04, one PC, USB connected directly, the
  published 0.0.11 wheel, no control written by the SDK), while the camera was opened and closed repeatedly, the left eye
  was black on consecutive opens and `read()` raised `DeviceError` for the left eye; it came back during a later
  open without a USB re-insert. The cause has not been established.
- **The frame rate is far below 90.** `python -m opticmix_vision.doctor --open` shows the mode, the USB link speed and
  the rate at which it reads frames (close your program first: it opens the camera itself). Check in this order:
  1. The mode is MJPG (`cam.mode`). `open()` logs a warning once when the driver gives another size than asked for,
     or, through DirectShow or V4L2, another format.
  2. The USB link speed is `Super` or `Super+` (the doctor prints it) — see "Which USB port" below.
  3. Your own loop: a loop that takes longer than one frame period (11 ms at 90 fps) between two `read()` calls
     lowers the rate too. If the doctor's rate is near 90 and yours is not, look there;
     `examples/threaded_capture.py` reads on one thread and processes on another.
  4. The PC: if the screen is off, or the PC is on battery or in a power-saving mode, change that and run the doctor
     again; close other programs that use the camera or the processor.

  When frames arrive slowly, their arrival times alone do not say whether the camera sent fewer frames or the PC did
  not keep up with reading and decoding them. If the rate stays low, paste the doctor's report into an issue.
- **"… frames repeated the previous image in both eyes, read through OpenCV's Media Foundation
  backend".** On one PC with one camera (2026-11-24), 276 of 900 frames per eye read with
  `backend="msmf"` repeated the previous image; repeats were not seen through DirectShow
  (`DeviceConfig.weevia_s1()`'s default on Windows; 0 of 900) or the Rust crate (0 of 450); the cause has not
  been established. `read()` warns once per `open()` when more than 5 % of the last 300 frames do, and
  `cam.repeated_frames` counts them (with any backend).
  `python -m opticmix_vision.doctor --open --backend msmf` reports it as a finding. The count and the
  warning have been run with the camera once through each backend (one PC, one camera, 2026-11-25;
  `examples/measure_fps.py`, whose output does not record the OpenCV version): through `msmf` the warning
  came once and the count was 271 of 900; through DirectShow 0 of 900, no warning. The doctor's
  `--open --backend msmf` once (same PC and camera, OpenCV 4.13.0): its finding said 276 of 904. The doctor's
  other `--backend` values: run without a camera only.
- **"Weevia S1 not found".** The message lists the cameras Windows reported.
  Re-insert the cable; if the camera is missing from the list, Windows does not
  see it either. On Linux the message lists the video nodes it found; you can
  also pass `device="/dev/videoN"` — see Linux.
- **A setting did not stick.** Look at `result.kept` — see Camera controls.
- **Two Weevia S1 are connected.** Finding the camera by name stops (the camera
  reports no USB serial number); the error begins "Weevia S1 ... not found" and ends
  with the two USB locations — or, where they could not be read, the list
  ['WN Dual Camera', 'WN Dual Camera'] (on Linux, their `/dev/video` paths). Open one
  of them by its USB location: `DeviceConfig.weevia_s1(usb_location="...")`, with a
  location `python examples/list_devices.py` prints (`examples/open_by_usb_location.py`;
  on Linux the USB device's sysfs name, e.g. `1-4.2`, which the doctor prints) — or
  connect one at a time. The viewer, the explorer, `doctor --open`, `presets save` and `load` and
  `calib check` take it as `--usb-location LOCATION` (the controls they read and write are that camera's; run without a camera only).
  A USB location is not a serial number: it names the port the camera is plugged into, and it changes when the camera is plugged into another port. Using two cameras at the same time is not supported. Picking a camera by USB location has been run with the camera once (one PC, one camera, 2026-11-25): with one camera connected, the list showed its USB location, and given that location it opened at 1600x800 MJPG and read one frame; a location no device has was refused (Python DirectShow, Rust Media Foundation); not run with two cameras.
- **An index opens another camera with `backend="msmf"`.** OpenCV's Media Foundation
  backend (`CAP_MSMF`) counts indexes in Media Foundation's device list and DirectShow
  (`CAP_DSHOW`) in its own. The two lists can be in a different order: on one PC with one camera (2026-11-24), `devices.list_devices(backend="msmf")` and `list_devices()` returned the same three cameras in a different order, once.
  `python examples/list_devices.py --backend msmf` prints the Media Foundation list, and
  `python -m opticmix_vision.doctor` prints both and a line when the Weevia S1's index
  differs. `DeviceConfig.weevia_s1(backend="msmf")` finds the camera by name in the
  Media Foundation list. `examples/list_devices.py --backend msmf` and the doctor's Media Foundation list have been run with the camera in two USB re-insert cycles (one Weevia S1 unit, one PC, 2026-11-25, the published 0.0.7 wheel): they listed the Weevia S1 by name.
- **Which USB port.** Connect to a USB 3 port directly. The figures on this page whose
  USB link was recorded were measured over SuperSpeed; USB 2 is not qualified.
- **pip finds no version, or tries to build.** Python older than 3.10: pip finds no
  version (3.10 or newer is required). Otherwise, when no wheel fits — Windows
  without x64 Python, Linux other than x86_64 and ARM64 (aarch64), Linux without glibc
  (musl, e.g. Alpine) or with glibc older than 2.17 — pip tries to build from source (see the top of this page). The ARM64
  wheel (new in 0.0.13) has been installed and tested without a camera in emulated
  containers only (QEMU, Ubuntu 22.04 and 24.04); not run on an ARM computer (e.g.
  Jetson), and not run with the camera.
- **"ControlsUnavailable: opticmix_vision._core (the compiled extension) is not installed".**
  The package was imported without its compiled extension, as from a source checkout; frames can
  still be read, but finding the camera by name on Windows, the camera controls and reading a
  calibration file cannot. Install
  the wheel — `pip install opticmix-vision` — instead of using a checkout on its own.
- **"failed to open the camera: device=… backend=… (unplugged, wrong index, or in use by another
  app?)".** OpenCV could not open the device named in the message; the SDK cannot tell which of the
  three it was. Check the cable, the `device` you passed, and any other program that may have the
  camera open — close it and try again. On Linux, your user also needs read and write access to
  the camera's `/dev/videoN` — see Linux permissions; `python -m opticmix_vision.doctor` names the
  node when your user cannot open it.
- **"frame read failed (timeout or camera unplugged)".** `read()` raises this when OpenCV returns
  no image. Check that the camera is still connected; re-insert the USB cable, then open it again.
  If it happens again, paste the output of `python -m opticmix_vision.doctor --open` into an issue.
- **"ControlStateError: auto_exposure is on — set it to 'manual' in the same call" or "exposure
  cannot be set in the same call that turns auto_exposure on".** An exposure value is refused while
  `auto_exposure` is `auto`, or in the same call that switches it to `auto`. Give the mode and the
  value in one call: `set_many({"auto_exposure": "manual", "exposure": -5})` — see Camera controls.
- **"… is not a camera control — set resolution, fps and format in DeviceConfig", or "… must not be
  set through extra_props".** Resolution, frame rate and format are set when the camera opens;
  `set_prop()` and `extra_props` refuse them. Pass them to the config instead, e.g.
  `DeviceConfig.weevia_s1(fps=60)`, and read `cam.mode` for what the driver gave.
- **Left and right look swapped.** `lr_order` decides which half of the frame is the left eye;
  `DeviceConfig.weevia_s1()` uses `first_is_right`, measured on one unit. Check the order with the
  finger test under Quickstart and pass the matching `lr_order` (`DeviceConfig.weevia_s1(lr_order=...)`
  takes it too).
- **"value_range not set — the normalized (0..1) API needs a range".** `LedControl.set_level()` and
  `get_level()` need the control's range, and `LedControl` has none unless you give it. Create it as
  `LedControl(cam, value_range=(0, 96))`, or use `set()`/`get()` with raw values — see IR illuminator.
- **"No calibration installed" or "N calibrations installed (…)".** `cam.calibration` uses the
  installed file only when there is exactly one. Install the file for your camera with
  `python -m opticmix_vision.calib add <file.json>`, or delete the other files from the folder the
  message names; `python -m opticmix_vision.calib check --all` shows which of them fits the connected
  camera, and `python -m opticmix_vision.calib show S1-NNNN` what one of them holds — see Calibration.
- **"This calibration is for 800x800 eyes. Open the 1600x800 mode."** `cam.calibration` compares
  the eye size in the file with the mode the camera was opened in (half the frame width, the full
  height). Open the mode the message names; `DeviceConfig.weevia_s1()` opens 1600×800 unless you
  override `width` or `height`.
- **"… is not a preset", "Not controls of this camera", or "… on this camera: …. Nothing was
  written."** The preset file does not fit this camera, and no control was written. Change or delete
  the entry the message names (a control left out of a preset is not touched), or save a preset
  again from the camera: `python -m opticmix_vision.presets save NAME`.
- **"OpenCV could not open the recording …".** A recording that was not closed (the process stopped
  while recording) cannot be opened when it is an MJPG `.avi`; an FFV1 `.mkv` plays up to where it
  was written. Otherwise check that the file is a recording and that your OpenCV build has its codec
  (MJPG with `.avi`, FFV1 with `.mkv` or `.avi`, mp4v with `.mp4`).
- **"libGL.so.1: cannot open shared object file" (Linux).** OpenCV needs `libGL.so.1` from the
  system; without it `import opticmix_vision` still works, but everything that uses OpenCV, opening
  the camera included, fails. On Debian/Ubuntu, `sudo apt install libgl1 libglib2.0-0` — see
  Linux.

## Getting help

- Bugs and questions about the SDK: open an issue at
  https://github.com/Opticmix/opticmix-vision/issues and paste the output of
  `python -m opticmix_vision.doctor` (add `--open` if the camera opens) — see
  When something goes wrong.
- Questions, ideas and show-and-tell: GitHub Discussions,
  https://github.com/Opticmix/opticmix-vision/discussions
- Anything else, or if you cannot post publicly: contact@opticmix.kr

We reply to issues and email within 2 business days (Korea time).

We aim to release about once a month; what changed in each release is in
[CHANGELOG.md](https://github.com/Opticmix/opticmix-vision/blob/main/python/CHANGELOG.md).

## What is in this package, and what is not

Run against the camera: capture, stereo split, the illuminator, and camera
controls — all fourteen read through the native path on one unit (with ranges
and defaults, while streaming). Native writes have been checked on one unit for power line
frequency and the auto-exposure mode; writes of exposure, gain and the
illuminator were checked earlier through OpenCV. Reading the fourteen controls, with the ranges and defaults the camera reports: also verified with the published 0.0.7 wheel and again with the published 0.0.11 wheel (2026-12-04), each on one Weevia S1 unit, Windows 11, one PC, two-level USB hub, two USB re-insertions, read-only. The published 0.0.8 wheel, installed from PyPI into a new environment (its sha256 checked against PyPI's), has been run with the camera once (one Weevia S1 unit, Windows 11, one PC, two-level USB hub, 2026-11-26, after one USB re-insertion, read-only): it opened the camera by name at 1600x800 MJPG, read 300 frames at 90.7 frames per second with neither eye repeating, read the fourteen controls with their ranges and defaults, and wrote none. The published 0.0.11 Windows wheel has been run with the camera for the control writes of 2026-12-03 (one Weevia S1 unit, Windows 11, one PC, two-level USB hub), and, writing no control, in two USB re-insert cycles on 2026-12-04 (the same unit, PC and hub; the examples of the v0.0.11 release, and for the capture an internal check): the doctor (with `--open`), MJPG and FFV1 recording and reading back (the same frame count; seeking, looping), capture through DirectShow (300 frames at about 90 frames per second) with the controls read, and the fourteen controls' ranges and defaults — verified. Control writes are not part of that. The writes: measured with the earlier Python implementation; through the Rust core, what has been run is listed under Camera controls (not counted as verified, except `reset_to_defaults()`, verified on one setup only).
2D export (left/right PNG pairs from save_stereo_pairs.py and the viewer's s key, an .npz from capture_dataset_npz.py, PNG pairs from MJPG and FFV1 camera recordings with export_recording.py, PGM pairs from an MJPG camera recording with the Rust export_recording): verified with the published 0.0.7 wheel (Rust: the crates.io 0.0.7 source) on one Weevia S1 unit, Windows 11, one PC, two-level USB hub, two USB re-insertions, read-only. Every image was one eye at 800x800, 8-bit gray; the counts equalled the rows of pairs.csv where there is one and, for the exports, the rows of the recording's CSV; covering one lens at a time (left and right as seen from behind the camera, looking where it looks) removed the scene from the SDK eye of the same name. Not verified: a second unit, a direct USB connection on Windows, a USB hub on Linux. Verified on Linux, on one setup only (2026-12-02, one Weevia S1 unit, Ubuntu 26.04, one PC, USB connected directly, the published 0.0.10 wheel and crate, two USB re-insert cycles): the same read-back for all of these but the viewer's s key, and covering the left, then the right lens removed the scene from the SDK eye of the same name (which lens was covered is the operator's statement).
Calibration files (install and read): run on two cameras on Windows, once each, and on
one unit on Linux (2026-12-05, two USB re-insert cycles; not counted as verified) — see
Calibration. The calibration check (`calib check`): verified on Linux, on one setup only (one
Weevia S1 unit, 2026-12-05, two USB re-insert cycles) — see Calibration; on Windows run without
a camera only (generated frames). `calib show`: run without a camera
only (made-up calibration files); not run with the camera.

Rectification (`opticmix_vision.rectify`, `examples/rectify_pair.py`): preview, not run with the camera — see
Rectification.

**Not in this package:** depth and hand tracking.
The code for them exists but has not been validated for release, so it is
withheld rather than shipped with a warning label. Each returns when it has been.

## Tests

From a checkout of the repository, in this folder (`python/`):

```bash
pip install -e ".[dev]"     # compiles the extension: needs Rust 1.88 or newer (and the MSVC build tools on Windows)
python -m pytest -q
```

Hardware tests are skipped unless `OPTICMIX_HW=1` and a camera is attached.

### Working from a checkout

Camera controls and device listing run in a compiled extension,
`opticmix_vision._core`, built from `../rust` with maturin. `pip install -e .`
compiles it. If this source tree is on the path without having been installed,
`import opticmix_vision` and frame capture still work, but camera controls and
device listing raise `ControlsUnavailable` with a message naming the missing
extension. Install the wheel into that environment as well.

## License

Apache-2.0. See [LICENSE](https://github.com/Opticmix/opticmix-vision/blob/main/python/LICENSE). The compiled extension also contains Rust
crates under MIT / Apache-2.0; their notices are in
[THIRD_PARTY_NOTICES.txt](https://github.com/Opticmix/opticmix-vision/blob/main/python/THIRD_PARTY_NOTICES.txt).
