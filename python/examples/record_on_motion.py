from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from opticmix_vision import Device, DeviceConfig, DeviceError, StereoFrame  # noqa: E402
from opticmix_vision.doctor import with_list_hint  # noqa: E402
from opticmix_vision.recording import Recorder  # noqa: E402

DESCRIPTION = """record_on_motion - record only while the image changes (something moves in view), and for a moment
after.

Usage:
  python examples/record_on_motion.py                          # watch for 30 s, record into motion.avi
  python examples/record_on_motion.py --seconds 600 --threshold 6 --hold 2
  python examples/record_on_motion.py --frames 900                # stop after 900 frames (or 30 s)
  python examples/record_on_motion.py --synthetic              # no camera: a generated image, still for 60
                                                               # frames, then a square moving for 60, and so on

Each frame is compared with the one before: both eyes scaled down to 1/8, the mean absolute difference of their
gray values (0-255). Above --threshold (default 4) the recording resumes; --hold seconds (default 1) after the
last frame above it, it pauses again (Recorder.pause and resume). One recording holds every stretch, written as
record_video.py writes (MJPG .avi, .csv, .json): the JSON lists under "breaks" the frame number after each pause,
and play_recording.py and export_recording.py read it like any other recording, without counting the time between
stretches as missed frames.

The threshold is a starting point, not a tuned value: noise and exposure changes move the difference too. Run
once with your scene and lighting, read the printed difference values, and pick yours. The default misses much of the
movement of a hand: in 18 camera recordings with hands in view, about 2 % of the one-second pieces went above it
(median over the recordings; not every piece has a moving hand). Lowering it to 1 hardly changes that (also about 2 %;
0.5: about 29 %).

Run with the camera three times, 20 s each, at the default threshold (one unit, Windows 11, SDK 0.0.14). Two runs
recorded only the start and did not resume after the first pause: 89 of 1777 frames in 1 stretch (2026-12-22, USB 2
link through one USB hub) and 90 of 1777 frames in 1 stretch (2026-12-24, USB 3 direct). The last one recorded 620 of
1796 frames in 5 stretches (2026-12-24, USB 3 direct; the operator had been asked to cover and uncover the lens at
5-10 cm).

Needs: opticmix-vision.
Writes to the camera: none.
"""


def small(f) -> np.ndarray:
    both = np.hstack([f.left, f.right])
    return cv2.resize(both, None, fx=1 / 8, fy=1 / 8, interpolation=cv2.INTER_AREA).astype(np.int16)


class StillThenMoving:
    def __init__(self) -> None:
        from opticmix_vision.synthetic import SyntheticStereoSource
        self.src = SyntheticStereoSource(realtime=True)
        self.mode = self.src.mode
        self.controls = self.src.controls
        self.still: StereoFrame | None = None

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.src.close()

    def read(self) -> StereoFrame:
        f = self.src.read()
        self.still = self.still or f
        left, right = self.still.left.copy(), self.still.right.copy()
        if (f.index // 60) % 2 == 1:
            x = (f.index % 60) * 10 % (left.shape[1] - 100)
            left[50:150, x:x + 100] = 255
            right[50:150, x:x + 100] = 255
        return StereoFrame(left, right, f.host_ns, f.index)


def open_camera(synthetic: bool):
    if synthetic:
        return StillThenMoving()
    return Device(DeviceConfig.weevia_s1()).open()


def main() -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--synthetic", action="store_true", help="generated frames instead of a camera")
    ap.add_argument("--seconds", type=float, default=30.0, help="how long to watch (default 30)")
    ap.add_argument("--threshold", type=float, default=4.0, help="mean absolute difference that counts as motion")
    ap.add_argument("--frames", type=int, default=0, help="stop after this many frames too (default 0: no limit)")
    ap.add_argument("--hold", type=float, default=1.0, help="seconds to keep recording after motion (default 1)")
    ap.add_argument("--out", type=Path, default=Path("motion.avi"), help="recording (default motion.avi)")
    a = ap.parse_args()
    if a.seconds <= 0 or a.threshold < 0 or a.hold < 0 or a.frames < 0:
        ap.error("--seconds needs a value above 0; --threshold, --hold and --frames 0 or more")
    for p in (a.out, a.out.with_suffix(".csv"), a.out.with_suffix(".json")):
        if p.exists():
            ap.error(f"{p} exists: give another --out")

    seen = stretches = 0
    peak = 0.0
    try:
        with open_camera(a.synthetic) as cam, Recorder(a.out, cam) as rec:
            rec.pause()
            prev, last_motion = None, None
            end = time.perf_counter() + a.seconds
            while time.perf_counter() < end and (a.frames == 0 or seen < a.frames):
                f = cam.read()
                seen += 1
                cur = small(f)
                diff = 0.0 if prev is None else float(np.abs(cur - prev).mean())
                prev, peak = cur, max(peak, diff)
                if diff > a.threshold:
                    last_motion = f.host_ns
                    if rec.paused:
                        rec.resume()
                        stretches += 1
                        print(f"frame {f.index}: difference {diff:.1f} > {a.threshold}: recording")
                elif not rec.paused and (f.host_ns - last_motion) / 1e9 > a.hold:
                    rec.pause()
                    print(f"frame {f.index}: no motion for {a.hold} s: paused")
                rec.write(f)
            recorded = rec.frames
    except DeviceError as exc:
        print(f"Camera error: {with_list_hint(exc)}", file=sys.stderr)
        return 2
    if recorded == 0:
        print(f"watched {seen} frames: no difference above {a.threshold} (the largest was {peak:.1f}), so nothing "
              f"was recorded. Lower --threshold, or move something in view.")
        return 0
    print(f"recorded {recorded} of {seen} frames in {stretches} stretches to {a.out}; the largest difference was "
          f"{peak:.1f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
