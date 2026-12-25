from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from opticmix_vision import Device, DeviceConfig, Recovery, RecoveryEvent, RecoveryFailed  # noqa: E402

DESCRIPTION = """recovery_preview - read frames with DeviceConfig.recovery turned on (a preview, off by default).

Preview. Run with the camera with reopening off (--reopens 0): 300 frames, nothing to recover was detected
(one unit, Windows 11, USB 3 direct, SDK 0.0.14, 2026-12-24). Holding frames back and reopening have been run only with
--synthetic (a fake capture).

Usage:
  python examples/recovery_preview.py --synthetic     # no camera: one eye goes dark for 40 frames, then comes back
  python examples/recovery_preview.py --frames 900    # the Weevia S1

With recovery on, read() holds back frames in which one eye is dark (every pixel 0 or 1), both eyes are dark
at under half the negotiated frame rate, the read fails, or an eye repeats one image for stall_frames frames.
It waits up to hold_s seconds for the stream to come back, then closes and reopens the camera, up to
max_reopens times. Each step is printed here through Recovery.on_event. When recovery gives up, read()
raises RecoveryFailed (a DeviceError); its message ends with what to do next.

Needs: opticmix-vision.
Writes to the camera: no control. Each reopen negotiates the format (size, frame rate, pixel format) again,
as every open() does.
"""


class FakeCapture:
    def __init__(self, dark_from: int, dark_frames: int, size: tuple[int, int] = (320, 100)) -> None:
        self.dark = range(dark_from, dark_from + dark_frames)
        self.size, self.n, self.props = size, 0, {}
        self.rng = np.random.default_rng(0)

    def isOpened(self) -> bool:
        return True

    def get(self, prop: int) -> float:
        return float(self.props.get(prop, 0.0))

    def set(self, prop: int, value: float) -> bool:
        self.props[prop] = value
        return True

    def read(self):
        w, h = self.size
        img = self.rng.integers(2, 256, (h, w), dtype=np.uint8)
        if self.n in self.dark:
            img[:, : w // 2] = 0
        self.n += 1
        return True, img

    def release(self) -> None:
        pass


def show(ev: RecoveryEvent) -> None:
    print(f"recovery event: {ev.kind} (reopen {ev.attempt}) {ev.detail}".rstrip())


def main() -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--synthetic", action="store_true", help="a fake capture instead of a camera")
    ap.add_argument("--frames", type=int, default=300, help="frames to read (default 300)")
    ap.add_argument("--hold", type=float, default=5.0, help="seconds to wait for the stream before reopening (default 5)")
    ap.add_argument("--reopens", type=int, default=3, help="reopens before giving up (default 3)")
    a = ap.parse_args()
    if a.frames < 1:
        ap.error("--frames needs at least 1")

    short_fake_run = {"settle_frames": 10} if a.synthetic else {}
    policy = Recovery(hold_s=a.hold, max_reopens=a.reopens, on_event=show, **short_fake_run)
    if a.synthetic:
        cam = Device(DeviceConfig.weevia_s1(device=0, recovery=policy), capture=FakeCapture(50, 40))
    else:
        cam = Device(DeviceConfig.weevia_s1(recovery=policy))
    try:
        with cam:
            for _ in range(a.frames):
                cam.read()
    except RecoveryFailed as exc:
        print(f"DeviceConfig.recovery gave up:\n{exc}", file=sys.stderr)
        return 2
    print(f"read {a.frames} frames; recovery counts: {cam.health().recovery}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
