"""lerobot_record — record both eyes of the Weevia S1 as a LeRobot dataset (format v3.0; checked with lerobot
0.7.0), one episode.

Usage:
  python examples/record_video.py --seconds 10 --out take1.avi              # recommended: record first,
  python examples/lerobot_record.py --root weevia_ds --recording take1.avi  # then convert the recording
  python examples/lerobot_record.py --root weevia_ds                        # straight from the camera, 300 frames
  python examples/lerobot_record.py --root weevia_ds --frames 900 --task "pick up the cup"

Do not save straight from the camera: each frame is added to the dataset before the next one is read, and it did
not keep up with 90 fps in either of two runs: 90 frames saved each time, 17 and 82 read late, an estimated 73 and
132 missed (one unit, Windows 11, SDK 0.0.14; USB 2 link through one USB hub on 2026-12-22, USB 3 direct on
2026-12-24). The cause was not investigated. A camera recording of 887 frames (made 2026-12-22 with
`record_with_robot_state.py`, over a USB 2 link through one USB hub) was converted with `--recording`
(lerobot 0.7.0). Frames read late or missed are counted in `meta/opticmix_capture.json` (`late_frames`,
`estimated_missed_frames`); LeRobot's `timestamp` (frame_index / fps) does not show them, so use `host_ns`.

The dataset holds no robot states or actions: this version has no option for them. record_with_robot_state.py leaves the
states in state.csv (every sample) and paired.csv (one row per recorded frame) next to recording.avi; --recording does
not read them, so add them to the dataset with your own code.

The dataset is written with the official `lerobot` package (`LeRobotDataset.create`, `add_frame`,
`save_episode`, `finalize`) into the new folder --root, and reads back with
`LeRobotDataset(repo_id, root=...)`. Each frame holds:
  observation.images.left / .right   video, each eye as captured (gray copied into 3 channels: LeRobot's
                                     camera videos are RGB); no calibration or rectification applied
  host_ns                            int64, host monotonic clock when the frame was read (a recording:
                                     the time recorded with it)
  driver_ns                          int64, the capture driver's time stamp; -1 when the backend gives none
LeRobot's own `timestamp` is frame_index / fps. The SDK's capture info (mode, left/right order, control
values, SDK version) and the installed calibration when exactly one is installed (not matched to the
camera: it reports no USB serial number; `calib show`) go into meta/opticmix_capture.json. Hand tracking is not part of this.

Needs: opticmix-vision and LeRobot with its dataset packages, in a virtual environment of its own
(pip install opticmix-vision "lerobot[dataset]").
Writes to the camera: none.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # runs without installing
for _stream in (sys.stdout, sys.stderr):                          # Hangul/symbols on a cp949 console
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from opticmix_vision import Device, DeviceConfig, DeviceError, EndOfRecording, calib  # noqa: E402
from opticmix_vision.recording import write_capture_info  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, required=True, help="new folder for the dataset")
    ap.add_argument("--repo-id", default="local/weevia_s1", help="LeRobot repo id (default local/weevia_s1)")
    ap.add_argument("--task", default="stereo capture", help="the episode's task text")
    ap.add_argument("--frames", type=int, default=None, help="frames to record (camera: default 300; recording: all)")
    ap.add_argument("--recording", type=Path, default=None, help="play this recording instead of opening the camera")
    a = ap.parse_args()
    if a.frames is not None and a.frames < 1:
        ap.error("--frames needs at least 1")
    if a.root.exists():
        ap.error(f"--root {a.root} exists: give a new folder")
    try:
        from lerobot.datasets.lerobot_dataset import LeRobotDataset
    except ImportError:
        print("needs lerobot: pip install lerobot", file=sys.stderr)
        return 2

    frames = a.frames or (None if a.recording else 300)
    n = 0
    try:
        with Device(DeviceConfig.recording(a.recording) if a.recording else DeviceConfig.weevia_s1()) as cam:
            if getattr(cam, "playback", None) is not None:
                cam.playback.recorded_time = True        # host_ns / driver_ns = the times recorded with it
            f = cam.read()
            h, w = f.left.shape
            fps = round(cam.mode.fps)
            eye = {"dtype": "video", "shape": (h, w, 3), "names": ["height", "width", "channels"]}
            stamp = {"dtype": "int64", "shape": (1,), "names": None}
            ds = LeRobotDataset.create(a.repo_id, fps, root=a.root, use_videos=True, image_writer_threads=4,
                                       features={"observation.images.left": eye, "observation.images.right": eye,
                                                 "host_ns": stamp, "driver_ns": stamp})
            try:
                while True:
                    ds.add_frame({
                        "observation.images.left": np.repeat(f.left[:, :, None], 3, axis=2),
                        "observation.images.right": np.repeat(f.right[:, :, None], 3, axis=2),
                        "host_ns": np.array([f.host_ns], np.int64),
                        "driver_ns": np.array([-1 if f.driver_ns is None else f.driver_ns], np.int64),
                        "task": a.task})
                    n += 1
                    if frames is not None and n >= frames:
                        break
                    f = cam.read()
            except EndOfRecording:
                pass
            ds.save_episode()
            ds.finalize()
            try:
                calibration = calib.show()
            except calib.CalibLookupError as exc:
                calibration = {"none": str(exc)}
            write_capture_info(a.root / "meta" / "opticmix_capture.json", cam, lerobot={
                "repo_id": a.repo_id, "fps": fps, "frames": n, "late_frames": cam.late_frames,
                "estimated_missed_frames": cam.estimated_missed_frames}, calibration=calibration)
            late, missed = cam.late_frames, cam.estimated_missed_frames
    except DeviceError as exc:
        print(f"Camera error: {exc}", file=sys.stderr)
        return 2
    print(f"saved {n} frames of {w}x{h} per eye to {a.root} (LeRobot dataset, 1 episode; {fps} fps is the camera "
          f"mode, not the rate the frames were read at; late {late}, estimated missed {missed})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
