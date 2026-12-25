# 03 · Saving frames

Examples: [`save_stereo_pairs.py`](../examples/save_stereo_pairs.py),
[`capture_dataset_npz.py`](../examples/capture_dataset_npz.py),
[`torch_dataloader.py`](../examples/torch_dataloader.py),
[`lerobot_record.py`](../examples/lerobot_record.py)

## What you will do

Save left/right PNG pairs with a CSV of when each frame arrived, collect frames into one `.npz` file, and read
that file back in batches with PyTorch.

## Before you start

- [02 · Live view and frame rate](02-live-view-and-frame-rate.md) runs on your setup.
- Run the commands from the `python/` folder of the repository — see the [tutorials README](README.md) for
  which version to check out and which `python` to use. They write files into the folder you run
  them from.
- `torch_dataloader.py` needs PyTorch, which opticmix-vision does not install (`pip install torch`). It opens
  no camera.
- `lerobot_record.py` needs LeRobot with its dataset packages, which bring PyTorch. Install it together with
  opticmix-vision in a virtual environment of its own (`pip install opticmix-vision "lerobot[dataset]"`): it also
  brings `opencv-python-headless`, which can overwrite the OpenCV that the viewer and the window examples need.
  LeRobot 0.7.0 and 0.7.1 need Python 3.12 or newer.
- For a LeRobot dataset, record first and convert the recording afterwards with `--recording`. Saving straight from the
  camera did not keep up with 90 fps (82 of 90 frames read late on 2026-12-24; see [How it works](#how-it-works)).
  With 0.0.14 the dataset holds no robot states or actions.

## Run it

With the camera:

```bash
python examples/save_stereo_pairs.py                         # window; space saves a pair, q quits
python examples/save_stereo_pairs.py --every 30 --count 10   # every 30th frame, stop after 10 pairs
python examples/capture_dataset_npz.py --frames 300 --out take1.npz
python examples/torch_dataloader.py take1.npz --batch-size 16
```

A LeRobot dataset (v3.0), one episode: record first, then convert the recording. Only the first command opens the
camera:

```bash
python examples/record_video.py --seconds 10 --out episode1.avi
python examples/lerobot_record.py --root weevia_ds --recording episode1.avi
```

Without a camera:

```bash
python examples/save_stereo_pairs.py --synthetic --headless --every 5 --count 3
python examples/capture_dataset_npz.py --synthetic --frames 20
python examples/torch_dataloader.py --batch-size 8
```

The last command reads `stereo_dataset.npz`, the file the one before it wrote.

## What you should see

Output with `--synthetic` (generated frames); with the camera the numbers differ.

```text
$ python examples/save_stereo_pairs.py --synthetic --headless --every 5 --count 3
negotiated: {'width': 640, 'height': 200, 'fps': 90.0, 'fourcc': 'SYNT', 'backend_name': 'synthetic'}
saved 3 pairs in captures\20261124-001308

$ python examples/capture_dataset_npz.py --synthetic --frames 20
negotiated: {'width': 640, 'height': 200, 'fps': 90.0, 'fourcc': 'SYNT', 'backend_name': 'synthetic'}
saved 20 frames of 320x200 per eye to stereo_dataset.npz (0.21 s from first to last frame, host-measured)

$ python examples/torch_dataloader.py --batch-size 8
batch: (8, 2, 200, 320) torch.float32, range 0.082..0.588; host_ns (8,) torch.int64
20 frames in 3 batches; one pass read 20
```

Each run of `save_stereo_pairs.py` writes into a new folder, `captures/<date-time>/`:

```text
left_000123.png, right_000123.png   one pair per saved frame (123 = frame index in this run)
pairs.csv                            index, host_ns, driver_ns, driver_clock, left, right
```

The `.npz` file holds three arrays: `left` and `right`, each `(N, H, W)` `uint8`, and `host_ns`, `(N,)`
`int64`.

## How it works

`save_stereo_pairs.py` saves on the space key or every Nth frame, and writes one CSV row per pair:

```python
if key == ord(" ") or (a.every > 0 and f.index % a.every == 0):
    names = (f"left_{f.index:06d}.png", f"right_{f.index:06d}.png")
    save_png(out / names[0], f.left)
    save_png(out / names[1], f.right)
    rows.writerow([f.index, f.host_ns, f.driver_ns, f.driver_clock, *names])   # None: empty
    saved += 1
```

`save_png` encodes with `cv2.imencode` and writes the bytes itself, because `cv2.imwrite` fails silently on
non-ASCII paths on Windows.

`capture_dataset_npz.py` copies each eye out of the frame into preallocated arrays, then writes them once:

```python
for i in range(a.frames):
    if i:
        f = cam.read()
    left[i], right[i], host_ns[i] = f.left, f.right, f.host_ns     # copies out of the frame
...
np.savez_compressed(a.out, left=left, right=right, host_ns=host_ns)
```

`torch_dataloader.py` turns each frame into a `(2, H, W)` float tensor in 0..1 (channel 0 = left eye,
1 = right eye), so batches come out as `(B, 2, H, W)`.

- Images are as captured: not rectified, no depth. Rectification is a preview, not run with the camera
  ([08 · Calibration file](08-calibration-file.md)); depth is not in this package.
- `host_ns` is the host's monotonic clock right after each frame was read, not a timestamp from the camera.
  `driver_ns`/`driver_clock` in `pairs.csv` are the capture driver's time stamp
  ([tutorial 02](02-live-view-and-frame-rate.md)): empty with DirectShow, the Windows default, and with
  `--synthetic`. Run without a camera only; not run with the camera.
- `capture_dataset_npz.py` keeps the frames in memory until the end; its docstring gives the size per frame.
- `lerobot_record.py --recording FILE` opens no camera: the recording goes through the official `lerobot` package
  (`LeRobotDataset.create`, `add_frame`, `save_episode`, `finalize`): a video per eye (gray copied into 3 channels),
  `host_ns` and `driver_ns` per frame, and the capture info in `meta/opticmix_capture.json`; `LeRobotDataset(repo_id,
  root=...)` reads it back. Format v3.0; checked with lerobot 0.7.0. A recording made with the camera on 2026-12-22, with
  `record_with_robot_state.py`, was converted this way: 887 frames (one unit, Windows 11, USB 2 link through one USB hub, SDK 0.0.14).
- The dataset holds no robot states or actions: `lerobot_record.py` in 0.0.14 has no option for them.
  `record_with_robot_state.py` ([tutorial 04](04-recording-and-playback.md)) leaves the states in `state.csv` (every
  sample) and `paired.csv` (one row per recorded frame) next to `recording.avi`; the conversion does not read them, so
  add them to the dataset with your own code.
- Why record first: without `--recording`, `lerobot_record.py` adds each frame to the dataset before it reads the next
  one. It did not keep up with 90 fps in either of two runs with the camera: 90 frames saved each time, 17 and 82
  read late, an estimated 73 and 132 missed (one unit, Windows 11, SDK 0.0.14; USB 2 link through one USB hub on
  2026-12-22, USB 3 direct on 2026-12-24). The cause was not investigated. In the same connection on 2026-12-24
  `record_with_robot_state.py`, which only records, saved 888 frames in 10 s, 22 of them read late.
- Frames read late or missed are counted in `meta/opticmix_capture.json` (`late_frames`, `estimated_missed_frames`);
  LeRobot's `timestamp` (frame_index / fps) does not show them, so use `host_ns`.

## If it does not work

See [When something goes wrong](../README.md#when-something-goes-wrong) in the package README:

- **One eye goes black or stops moving** — the saved pairs show it too; see [tutorial 07](07-robust-capture.md).
- **"frame read failed (timeout or camera unplugged)"** — check that the camera is still connected, then open
  it again.
- **`save_stereo_pairs.py --headless` stops with "--headless has no space key: give --every N"** — without a
  window there is no space key; give `--every`.
- **`torch_dataloader.py` says it needs PyTorch** — install it with `pip install torch`.
- **A window fails with "The function is not implemented" after LeRobot was installed** — its
  `opencv-python-headless` has overwritten OpenCV. Put OpenCV back with
  `pip install --force-reinstall --no-deps opencv-python`, and keep LeRobot in a virtual environment of its own.

## Next

[04 · Recording and playback](04-recording-and-playback.md): record both eyes into a video file and read it
back as if it were the camera.

Using the frames: `examples/detect_markers.py` finds printed AprilTag / ArUco markers in both eyes and writes
where they are (with the camera, a printed marker was found in both eyes in all 300 frames: one unit, Windows 11,
USB 3 direct, SDK 0.0.14, 2026-12-24; `--synthetic`, see `--help`).

## Rust

The Rust crate has `save_stereo_pairs` and `capture_dataset`. In a checkout of the repository, from
`rust/opticmix-vision`, without a camera:

```bash
cargo run --release --features test-support --example save_stereo_pairs -- --synthetic --every 5 --count 3
cargo run --release --features test-support --example capture_dataset -- --synthetic --frames 20
```

Output with `--synthetic` (generated frames); with the camera the numbers differ.

```text
$ cargo run --release --features test-support --example save_stereo_pairs -- --synthetic --every 5 --count 3
negotiated: 1600x800 MJPG 90.0 fps (synthetic)
saved 3 pairs in captures\1795592544

$ cargo run --release --features test-support --example capture_dataset -- --synthetic --frames 20
negotiated: 1600x800 MJPG 90.0 fps (synthetic)
saved 20 frames of 800x800 per eye to stereo_dataset (0.21 s from first to last frame, host-measured)
```

- It writes 8-bit gray PGM (binary, "P5"), not PNG, so that it needs no image crate, and `pairs.csv` has the
  columns `index,host_ns,left,right`; `capture_info.json` beside them is written by `write_capture_info`, the
  Rust version of the function the Python example uses (from 0.0.8). Each run writes into a new folder,
  `<out>/<seconds since 1970>/` (`--out`, default `captures`).
- It opens no window: it saves every `--every`-th frame (default 30) until `--count` pairs (default 10).
- `capture_dataset` is `capture_dataset_npz.py` without the `.npz` (writing one needs a zip crate, which the
  crate does not depend on): it keeps the frames in memory, then writes left/right PGM pairs, `pairs.csv`
  (`index,host_ns,left,right`) and `capture_info.json` (`write_capture_info`; the frame count, one eye's size and
  the late / estimated missed frames under `pgm_pairs`) into a new or empty folder (`--out`, default
  `stereo_dataset`). Run with the camera once (one PC, one camera, 2026-11-26, from the 0.0.8 source; the example
  has not changed since).
- `torch_dataloader.py`, `lerobot_record.py`: no Rust example yet.
- With the camera: `save_stereo_pairs` not run yet.
