from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from opticmix_vision import Device, DeviceConfig, DeviceError  # noqa: E402
from opticmix_vision.doctor import with_list_hint  # noqa: E402

DESCRIPTION = """health_monitor - watch Device.health() while reading, and say what each problem means and what to
do next.

Usage:
  python examples/health_monitor.py                  # the Weevia S1, 900 frames
  python examples/health_monitor.py --frames 9000
  python examples/health_monitor.py --synthetic      # no camera: a fake capture where the left eye goes dark
                                                     # for 30 frames, then the right eye repeats for 20

After every frame this example asks Device.health() which problems the last frame shows (left_dark, right_dark,
both_dark, left_repeated, right_repeated, slow) and prints a line when one starts - what happened and what to do
next - and when it ends, with how many frames it lasted. A dark eye whose pixels do not change from frame to
frame is reported as repeated too. At the end it prints the counts health() keeps since
open(): frames, dark frames per eye, the frame rate over the last intervals against the negotiated one.

health() only reports; it does not change what read() returns. read() still raises DeviceError when one eye
repeats its image stall_frames times in a row (default 90): examples/handle_stall.py shows how to reopen then.

Run with the camera: no problem in 900 frames (one unit, Windows 11, USB 3 direct, SDK 0.0.14, 2026-12-24).
The messages for a problem have been run without a camera only (a fake capture).

Needs: opticmix-vision.
Writes to the camera: none.
"""

README = "the package README, 'When something goes wrong'"
GUIDANCE = {
    "left_dark": ("The left eye's image is dark (every pixel 0 or 1) while the right eye's is not.",
                  "Check that nothing covers the left lens. If it stays dark, close the camera, re-insert the USB "
                  f"cable and open it again ({README}: 'One eye goes black or stops moving')."),
    "right_dark": ("The right eye's image is dark (every pixel 0 or 1) while the left eye's is not.",
                   "Check that nothing covers the right lens. If it stays dark, close the camera, re-insert the USB "
                   f"cable and open it again ({README}: 'One eye goes black or stops moving')."),
    "both_dark": ("Both eyes' images are dark (every pixel 0 or 1).",
                  "Check that both lenses are uncovered and the illuminator is on (examples/led_level.py reads "
                  "and sets it). If it stays dark, re-insert the USB cable and open the camera again."),
    "left_repeated": ("The left eye sent the same image as the frame before, byte for byte.",
                      "If it keeps repeating, read() raises DeviceError after stall_frames frames (default 90): "
                      "re-insert the USB cable and open the camera again (examples/handle_stall.py)."),
    "right_repeated": ("The right eye sent the same image as the frame before, byte for byte.",
                       "If it keeps repeating, read() raises DeviceError after stall_frames frames (default 90): "
                       "re-insert the USB cable and open the camera again (examples/handle_stall.py)."),
    "slow": ("Over the last 30 intervals frames came at under 0.75 of the negotiated frame rate.",
             f"Check that the mode is MJPG (cam.mode) and that the camera is on a USB 3 port directly ({README}: "
             "'The frame rate is far below 90', 'Which USB port')."),
}


class FakeCapture:
    def __init__(self, dark: range, repeated: range, size: tuple[int, int] = (320, 100)) -> None:
        self.dark, self.repeated = dark, repeated
        self.size, self.n, self.props = size, 0, {}
        self.rng = np.random.default_rng(0)
        self.last: np.ndarray | None = None

    def isOpened(self) -> bool:
        return True

    def get(self, prop: int) -> float:
        return float(self.props.get(prop, 0.0))

    def set(self, prop: int, value: float) -> bool:
        self.props[prop] = value
        return True

    def read(self):
        time.sleep(1 / 90)
        w, h = self.size
        img = self.rng.integers(2, 256, (h, w), dtype=np.uint8)
        if self.n in self.dark:
            img[:, w // 2:] = 0
        if self.n in self.repeated and self.last is not None:
            img[:, : w // 2] = self.last[:, : w // 2]
        self.last = img
        self.n += 1
        return True, img

    def release(self) -> None:
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--synthetic", action="store_true", help="a fake capture instead of a camera")
    ap.add_argument("--frames", type=int, default=900, help="frames to read (default 900)")
    a = ap.parse_args()
    if a.frames < 1:
        ap.error("--frames needs at least 1")

    if a.synthetic:
        cam = Device(DeviceConfig.weevia_s1(device=0), capture=FakeCapture(range(40, 70), range(100, 120)))
    else:
        cam = Device(DeviceConfig.weevia_s1())
    started: dict[str, int] = {}
    try:
        with cam:
            print("negotiated:", cam.mode.to_dict())
            for _ in range(a.frames):
                f = cam.read()
                now = set(cam.health().problems)
                for name in sorted(now - started.keys()):
                    started[name] = f.index
                    what, next_step = GUIDANCE.get(name, (f"health() reports '{name}'.", "See the API reference."))
                    print(f"frame {f.index}: {name}: {what}\n    next: {next_step}")
                for name in sorted(started.keys() - now):
                    print(f"frame {f.index}: {name} ended after {f.index - started.pop(name)} frames")
            h = cam.health()
    except DeviceError as exc:
        print(f"Camera error: {with_list_hint(exc)}", file=sys.stderr)
        return 2
    print(f"read {h.frames} frames; dark frames left {h.dark_frames[0]}, right {h.dark_frames[1]}; "
          f"recent rate {h.actual_fps:.1f} of {h.expected_fps:.1f} frames/s negotiated; "
          f"problems at the last frame: {', '.join(h.problems) or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
