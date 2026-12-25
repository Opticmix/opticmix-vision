# Tutorials

Eight short tutorials for the Weevia S1 Python SDK, in order. Each one runs examples that are already in
[`examples/`](../examples/README.md) and follows the same steps: what you will do, before you start, the
commands, what you should see, how the code works, what to do if it does not work, and where to go next.

**New to the camera? Do 1 → 2 → 3.** That is finding the camera, watching both eyes, and saving frames.

| # | Tutorial | What you learn | Examples | Camera needed | Writes to the camera |
|---|---|---|---|---|---|
| 1 | [Hello Weevia](01-hello-weevia.md) | find the camera by name, open it, read the negotiated mode, split left and right | `list_devices.py`, `quickstart.py` | `quickstart.py` only; `list_devices.py --synthetic` runs without one | none |
| 2 | [Live view and frame rate](02-live-view-and-frame-rate.md) | show both eyes; measure the intervals between frames and repeated images | `live_preview.py`, `measure_fps.py` | no — `--synthetic` | none |
| 3 | [Saving frames](03-saving-frames.md) | PNG pairs with a CSV of frame times; an `.npz` dataset; a PyTorch `DataLoader` | `save_stereo_pairs.py`, `capture_dataset_npz.py`, `torch_dataloader.py`, `lerobot_record.py` | no — `--synthetic` (`lerobot_record.py`: `--recording FILE`) | none |
| 4 | [Recording and playback](04-recording-and-playback.md) | record both eyes to video (MJPG or lossless) with a JSON of what was capturing; play it back through `Device`, from a frame or a time, at a speed, in a loop; write its frames out as PNG pairs | `record_video.py`, `play_recording.py`, `export_recording.py` | no — `--synthetic` | none |
| 5 | [Camera controls](05-camera-controls.md) | read every control; write exposure and gain once at startup and check what was kept; save every control to a preset and load it back | `list_controls.py`, `set_controls_once.py`, `brightness_stats.py`, `presets.py` | no — `--synthetic` (simulated controls) | one `set_many()` call (`set_controls_once.py`, `presets.py --load`) |
| 6 | [IR illuminator](06-ir-illuminator.md) | set the illuminator level once and check it in the image | `led_level.py` | no — `--synthetic` (simulated control) | one write |
| 7 | [Robust capture](07-robust-capture.md) | process the latest frame on another thread; reopen after a read error or a stopped eye | `threaded_capture.py`, `handle_stall.py` | no — `--synthetic` | none |
| 8 | [Calibration file](08-calibration-file.md) | install your camera's calibration file, print it, and check in numbers whether it fits the camera | `calibration_info.py`, `calibration_check.py`, `rectify_pair.py` | `calibration_check.py` and `rectify_pair.py` (or `--recording FILE`); `--synthetic` needs no camera and no file | none |

The commands run from the `python/` folder of the repository, where `examples/` is. Check out the tag of the
version you installed (`python -m pip show opticmix-vision`, then for example `git checkout v0.0.14`) and use
the same `python` you ran `pip install` with: the examples load the package from this folder and the compiled
extension from the installed wheel, so both must be the same version. With `--synthetic` an
example uses generated frames and simulated controls with made-up ranges: it shows that the code runs, and its
frame rate, ranges and brightness say nothing about the camera. Of the six examples added in 0.0.4,
`play_recording.py`, reading a recording back, seeking and looping: verified with the published 0.0.7 wheel and again with the published 0.0.11 wheel (2026-12-04), each on one Weevia S1 unit, Windows 11, one PC, two-level USB hub, two USB re-insertions, read-only; real-time pacing and the speed factor at 2: run with the published 0.0.11 wheel in the same two cycles (2026-12-04), ending without an error — the pace was not timed. `threaded_capture.py` and `handle_stall.py`: run with the camera once (one unit, Windows 11, published 0.0.12, USB direct): 300 frames processed; 900 frames, 0 reopens — the reopen path has not met a real stall. `brightness_stats.py` (300 frames) and
`presets.py` (saving only, 14 controls): run with the camera (one unit, Windows 11, USB 3 direct, SDK 0.0.14, 2026-12-24).
`calibration_info.py` and `calibration_check.py` (added in 0.0.5) have been run without a camera only; `list_devices.py`: its DirectShow list has been run with the camera once (one PC, one camera, 2026-11-25, with the 0.0.6 code): with one camera connected, the list showed its USB location. Platform: Windows; on Linux `measure_fps.py`, `record_video.py`, `play_recording.py`, `save_stereo_pairs.py`, `list_controls.py` and `open_by_usb_location.py` have been run once with one camera (2026-11-25), and `export_recording.py` with a camera recording once, from source before release; `record_video.py`, `play_recording.py`, `save_stereo_pairs.py`, `capture_dataset_npz.py` and `export_recording.py` also in two USB re-insert cycles (2026-12-02, one Weevia S1 unit, Ubuntu 26.04, one PC, USB connected directly, the published 0.0.10 wheel; verified on one setup only); the viewer, the explorer and the others have not.

Tutorials 01, 02, 05 and 08 also show the Rust version of their examples (`cargo run --example …` in
`rust/opticmix-vision`), run without a camera only — except `list_devices` and `measure_fps`, run with the camera once (one PC, one camera, 2026-11-24), `open_by_usb_location`, run with the camera once (one PC, one camera, 2026-11-25), `list_controls` and `measure_fps` on Windows in two USB re-insert cycles (one PC, one camera, 2026-11-25, the crates.io 0.0.7 source), and `quickstart`, `brightness_stats` and `presets` (saving, and `--plan`) once on Windows (one PC, one camera, 2026-11-26, from the 0.0.8 source).

Every tutorial ends with a **Rust** section: for each step that has a Rust example, the `cargo run` command and
its output without a camera (`--synthetic`), and for each step that has none, a line saying so. Of the Rust
example files, `list_devices` and `measure_fps` have been run with the camera once (one PC, one camera, 2026-11-24), and `open_by_usb_location`, `record_video` and `play_recording` once (one PC, one camera, 2026-11-25; Rust recording and playback on Windows: verified with the camera in two USB re-insert cycles, 2026-11-26 and 2026-11-29, from the 0.0.10 source before release); `list_controls` and `measure_fps` on Windows in two USB re-insert cycles (one PC, one camera, 2026-11-25, the crates.io 0.0.7 source); `export_recording` on an MJPG camera recording on Windows (one PC, one camera, 2-level USB hub, 2026-11-25, the crates.io 0.0.7 source); `quickstart`, `brightness_stats`, `capture_dataset` and `presets` (saving, and `--plan`) once on Windows (one PC, one camera, 2026-11-26, from the 0.0.8 source); on Linux, `measure_fps`, `record_video`, `play_recording` and `list_controls` once (one PC, one camera, 2026-11-25, crate 0.0.6); `record_video`, `play_recording` and `export_recording` also in two USB re-insert cycles with crates.io 0.0.10 (one PC, one camera, USB connected directly, 2026-12-02; verified on one setup only); `handle_stall` once on Windows (one unit, the published 0.0.12, USB direct, 2026-12-08: 900 frames, 0 reopens); the others not yet.

The two windows that come with the package, the viewer and the explorer, are described in
[Viewer and explorer](tools.md).

## First run, step by step

1. **Install.** `pip install opticmix-vision`. See the top of the [package README](../README.md) for the
   platforms it installs on.
2. **Look at the picture first.** Connect the Weevia S1 to a USB 3 port directly and run
   `python -m opticmix_vision.explorer` (or `python -m opticmix_vision.viewer`). Both eyes should appear side
   by side. No camera yet? Add `--synthetic`. See [Viewer and explorer](tools.md).
3. **First code.** [01 · Hello Weevia](01-hello-weevia.md): find the camera by name and read frames.
4. **Save.** [03 · Saving frames](03-saving-frames.md) and [04 · Recording and playback](04-recording-and-playback.md).
5. **Controls.** [05 · Camera controls](05-camera-controls.md) and [06 · IR illuminator](06-ir-illuminator.md).
   Writing is risky on this camera — write once at startup.
6. **Next.** [07 · Robust capture](07-robust-capture.md), [08 · Calibration file](08-calibration-file.md),
   every public name in [API.md](../API.md), and [Getting help](../README.md#getting-help).

## If something goes wrong

1. Run `python -m opticmix_vision.doctor` and paste its output into an issue. It prints the OS, Python and SDK
   versions, the video devices, the camera's USB details and the installed calibration.
2. If the camera opens, `python -m opticmix_vision.doctor --open` also opens the camera and reads 3 s of frames;
   it adds the mode, frame timing, stalled eyes and every control's value, read only.
3. See [When something goes wrong](../README.md#when-something-goes-wrong) in the package README.

`doctor --open` (its report includes everything the doctor prints without `--open`): verified with the published 0.0.7 wheel and again with the published 0.0.11 wheel (2026-12-04), each on one Weevia S1 unit, Windows 11, one PC, two-level USB hub, two USB re-insertions, read-only. On Linux: verified on 2026-12-02, on one setup only (one Weevia S1 unit, Ubuntu 26.04, one PC, USB connected directly, the published 0.0.10 wheel, two USB re-insert cycles): 265 and 260 frames in 3 s, neither eye repeating the previous image, control writes by the SDK 0 before and after.
