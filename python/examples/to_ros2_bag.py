from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from opticmix_vision import Device, DeviceConfig, DeviceError, EndOfRecording  # noqa: E402
from opticmix_vision.recording import LOSSLESS_CODEC, Recorder  # noqa: E402

DESCRIPTION = """to_ros2_bag - write a recording as a ROS 2 bag (MCAP or SQLite 3), one image topic per eye.

Usage:
  python examples/to_ros2_bag.py take1.avi                       # -> take1_bag/ (MCAP)
  python examples/to_ros2_bag.py take1.mkv --out bag1 --storage sqlite3
  python examples/to_ros2_bag.py take1.avi --jpeg                # smaller, lossy
  python examples/to_ros2_bag.py --synthetic                     # no camera: records 30 generated frames
                                                                 # to synthetic.mkv (lossless) first

Reads a recording made with record_video.py (or the viewer's v key) through Device, as if it were the camera,
and writes it into a new rosbag2 folder with the rosbags package; ROS itself is not needed. Each frame becomes
two messages:
  /weevia/left/image_raw/compressed     sensor_msgs/msg/CompressedImage, format "mono8; png compressed"
  /weevia/right/image_raw/compressed    (the decoded 8-bit gray pixels, PNG: lossless; --jpeg: lossy)
  header.stamp and the bag time         the frame's host_ns from the recording's CSV: the host's monotonic clock
                                        when the frame was read, not wall-clock time and not a camera time, so
                                        only differences mean something
  header.frame_id                       weevia_left_optical_frame / weevia_right_optical_frame
The recording's JSON (mode, left/right order, control values, SDK version) is stored in the bag's metadata.yaml
under custom_data, key "opticmix_capture". No camera_info, no calibration, no rectification.

The bag is rosbag2 format version 8. A bag (MCAP) made from a camera recording was read back with the rosbags package:
888 frames per eye (one unit, Windows 11, USB 3 direct, SDK 0.0.14, 2026-12-24). Of the bags made from generated
recordings, ros2 bag info listed an MCAP one (ROS 2 Jazzy) and ros2 bag play sent a first message from a SQLite 3 one
(Humble), in containers, 2026-12-23. Not opened with other viewers.

Needs: opticmix-vision, rosbags (pip install rosbags).
Writes to the camera: none, does not open it.
"""

EYES = ("left", "right")
TOPIC = "/weevia/{eye}/image_raw/compressed"
SYNTHETIC_FRAMES = 30
NEEDS_ROSBAGS = ("The rosbags package is not installed, so no bag was written. Install it with "
                 "'pip install rosbags', then run this again.")


def record_synthetic(video: Path) -> None:
    from opticmix_vision.synthetic import SyntheticStereoSource
    with SyntheticStereoSource(realtime=True) as src, Recorder(video, src, codec=LOSSLESS_CODEC) as rec:
        for _ in range(SYNTHETIC_FRAMES):
            rec.write(src.read())
    print(f"recorded {rec.frames} generated frames ({LOSSLESS_CODEC}, lossless) to {video}")


def main() -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video", type=Path, nargs="?", help="a recording (record_video.py, or v in the viewer)")
    ap.add_argument("--out", type=Path, help="the bag folder to create (default: <video name>_bag)")
    ap.add_argument("--storage", choices=("mcap", "sqlite3"), default="mcap", help="bag storage (default mcap)")
    ap.add_argument("--jpeg", action="store_true", help="JPEG instead of PNG (smaller files, pixel values change)")
    ap.add_argument("--synthetic", action="store_true",
                    help=f"first record {SYNTHETIC_FRAMES} generated frames to VIDEO (default synthetic.mkv)")
    a = ap.parse_args()
    if a.synthetic:
        a.video = a.video or Path("synthetic.mkv")
        if a.video.exists():
            ap.error(f"{a.video} exists: --synthetic records a new file, give another name")
    elif a.video is None:
        ap.error("give the recording, or --synthetic")
    a.out = a.out or a.video.with_name(f"{a.video.stem}_bag")
    if a.out.exists():
        ap.error(f"{a.out} exists: rosbag2 writes a new folder, give another --out")
    try:
        from rosbags.rosbag2 import StoragePlugin, Writer
        from rosbags.typesys import Stores, get_typestore
    except ImportError:
        print(NEEDS_ROSBAGS, file=sys.stderr)
        return 2

    if a.synthetic:
        record_synthetic(a.video)
    types = get_typestore(Stores.ROS2_HUMBLE)
    Image = types.types["sensor_msgs/msg/CompressedImage"]
    Header = types.types["std_msgs/msg/Header"]
    Time = types.types["builtin_interfaces/msg/Time"]
    ext, fmt = (".jpg", "mono8; jpeg compressed") if a.jpeg else (".png", "mono8; png compressed")
    storage = StoragePlugin.MCAP if a.storage == "mcap" else StoragePlugin.SQLITE3
    n = 0
    try:
        with Device(DeviceConfig.recording(a.video)) as cam:
            cam.playback.recorded_time = True
            with Writer(a.out, version=8, storage_plugin=storage) as bag:
                topics = {eye: bag.add_connection(TOPIC.format(eye=eye), Image.__msgtype__, typestore=types)
                          for eye in EYES}
                bag.set_custom_data("opticmix_capture", json.dumps(cam.recording_info or {}))
                while True:
                    try:
                        f = cam.read()
                    except EndOfRecording:
                        break
                    stamp = Time(sec=f.host_ns // 1_000_000_000, nanosec=f.host_ns % 1_000_000_000)
                    for eye, img in zip(EYES, (f.left, f.right)):
                        ok, data = cv2.imencode(ext, img)
                        if not ok:
                            print(f"OpenCV could not encode frame {f.index} as {ext}. Try without --jpeg.",
                                  file=sys.stderr)
                            return 2
                        msg = Image(header=Header(stamp=stamp, frame_id=f"weevia_{eye}_optical_frame"), format=fmt,
                                    data=data.ravel())
                        bag.write(topics[eye], f.host_ns, types.serialize_cdr(msg, Image.__msgtype__))
                    n += 1
            total = cam.playback.frame_count
    except DeviceError as exc:
        print(f"Recording error: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {n} frames of {total} in the recording, {2 * n} messages ({ext[1:]}), to {a.out} "
          f"(rosbag2 {a.storage}); time stamps: host monotonic clock, not wall-clock time")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
