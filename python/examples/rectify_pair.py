from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from opticmix_vision import Device, DeviceConfig, DeviceError, EndOfRecording  # noqa: E402
from opticmix_vision.calibration import StereoCalibration, StereoExtrinsics, synthetic_equidistant  # noqa: E402
from opticmix_vision.rectify import DEFAULT_RECTIFIED_HFOV_DEG, remap_pair, stereo_rectify_maps  # noqa: E402

USAGE = """rectify_pair — straighten both eyes with the calibration file, so that a point of the scene lies on the
same row in the left and the right image. Preview, not run with the camera.

Usage:
  python examples/rectify_pair.py --out rectified                           # the camera and the installed file
  python examples/rectify_pair.py --file D:/S1-NNNN.json --out rectified    # a file that is not installed
  python examples/rectify_pair.py --recording rec.avi --file D:/S1-NNNN.json --out rectified   # a recording
  python examples/rectify_pair.py --synthetic --out rectified               # no camera: generated frames

--hfov sets the horizontal field of view of the rectified images (default 90 degrees): smaller keeps more detail
in the middle, larger keeps more of the edges. A fisheye eye cannot be rectified to 180 degrees or more.
--size sets their width and height (default: the eye size of the calibration).
--out saves each rectified pair side by side as a PNG, with a line every 40 rows: a point should sit on the same
line in both halves. If it does not, the file may be for another camera:
python -m opticmix_vision.calib check

--synthetic renders a textured plane through a made-up calibration (synthetic_equidistant, not a measured one).

Needs: opticmix-vision with the rectification extension.
Writes to the camera: none.
"""


def made_up() -> StereoCalibration:
    eye = synthetic_equidistant((400, 400), fov_deg=180.0)
    return StereoCalibration(left=eye, right=eye, extrinsics=StereoExtrinsics(R=np.eye(3), t=[-64.0, 0.0, 0.0]))


def size_arg(text: str) -> tuple[int, int]:
    try:
        w, h = (int(v) for v in text.lower().split("x"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be WIDTHxHEIGHT, such as 800x800: {text!r}") from None
    return w, h


def side_by_side(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    img = np.hstack([left, right])
    img[::40] = 255
    return img


def rectify(source, calibration, a) -> int:
    import cv2
    maps = stereo_rectify_maps(calibration, rectified_hfov_deg=a.hfov, new_size=a.size)
    if a.out is not None:
        a.out.mkdir(parents=True, exist_ok=True)
    n = 0
    try:
        while n < a.frames:
            f = source.read()
            left, right = remap_pair(f.left, f.right, maps)
            if a.out is not None:
                cv2.imencode(".png", side_by_side(left, right))[1].tofile(str(a.out / f"rectified_{n:06d}.png"))
            n += 1
    except EndOfRecording:
        pass
    w, h = maps.size
    sw, sh = maps.source_size
    print(f"rectified {n} frames: eyes {sw}x{sh} -> {w}x{h}, "
          f"horizontal field of view {a.hfov:g} degrees, focal length {maps.rectified_focal_px:.1f} px, "
          f"baseline {maps.baseline_from_P2_mm:.2f} mm (from the file)")
    if a.out is not None:
        print(f"saved to {a.out}: a point should lie on the same row in both halves; if it does not, check the file: "
              "python -m opticmix_vision.calib check")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=USAGE, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--synthetic", action="store_true", help="generated frames and a made-up calibration")
    src.add_argument("--recording", type=Path, help="a recording (record_video.py) instead of the camera")
    ap.add_argument("--file", type=Path, help="a calibration file (default: the installed one)")
    ap.add_argument("--hfov", type=float, default=DEFAULT_RECTIFIED_HFOV_DEG,
                    help="horizontal field of view of the rectified images, in degrees")
    ap.add_argument("--size", type=size_arg, default=None, help="WIDTHxHEIGHT of the rectified images")
    ap.add_argument("--frames", type=int, default=10, help="how many frames to rectify")
    ap.add_argument("--out", type=Path, default=None, help="folder for the rectified pairs (PNG)")
    a = ap.parse_args()
    if a.synthetic:
        from opticmix_vision.synthetic import SyntheticPlaneSource
        print("synthetic: generated frames of a made-up calibration, not a camera")
        c = made_up()
        return rectify(SyntheticPlaneSource(c), c, a)
    try:
        config = DeviceConfig.recording(a.recording) if a.recording is not None else DeviceConfig.weevia_s1()
        with Device(config) as cam:
            return rectify(cam, a.file if a.file is not None else cam.calibration, a)
    except (LookupError, ValueError, OSError, RuntimeError, DeviceError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
