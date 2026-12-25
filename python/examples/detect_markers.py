from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from opticmix_vision import Device, DeviceConfig, DeviceError, EndOfRecording, StereoFrame  # noqa: E402
from opticmix_vision.doctor import with_list_hint  # noqa: E402

DESCRIPTION = """detect_markers - find printed AprilTag / ArUco markers in both eyes and write where each one is.

Usage:
  python examples/detect_markers.py                              # the Weevia S1, 90 frames, AprilTag 36h11
  python examples/detect_markers.py --dict 4X4_50 --frames 900
  python examples/detect_markers.py --recording take1.avi        # a recording instead of the camera
  python examples/detect_markers.py --print-marker 7 tag7.png    # an image of marker 7 to print, then exit
  python examples/detect_markers.py --synthetic                  # no camera: generated frames with marker 7

Runs OpenCV's ArUco detector (cv2.aruco, part of opencv-python) on each eye of each frame. markers.csv gets one row
per marker found: index, host_ns, eye, id, the center and the four corners in pixels of the image as captured.
At the end, per marker id: the frames it was found in by the left eye, the right eye and both, and for the frames
with both the median horizontal difference between its centers (left x - right x).

The positions are in the fisheye images as captured: not undistorted, not rectified. The horizontal difference is
therefore not a disparity of rectified images and gives no distance. A marker shows up in the IR images when its
print contrasts under the camera's illuminator. Which markers and sizes are found at
which distance has not been measured.

Run with the camera: a printed marker was found in both eyes in all 300 frames
(one unit, Windows 11, USB 3 direct, SDK 0.0.14, 2026-12-24).

Needs: opticmix-vision.
Writes to the camera: none.
"""

EYES = ("left", "right")
SYNTHETIC_ID = 7
SYNTHETIC_SHIFT = 12


def dictionary(name: str):
    key = f"DICT_{name.upper()}"
    if not hasattr(cv2.aruco, key):
        known = sorted(k[5:] for k in dir(cv2.aruco) if k.startswith("DICT_"))
        raise SystemExit(f"--dict {name} is not an OpenCV marker dictionary. Pick one of: {', '.join(known)}")
    return cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, key))


class SyntheticMarkers:
    def __init__(self, marker: np.ndarray) -> None:
        from opticmix_vision.synthetic import SyntheticStereoSource
        self.src = SyntheticStereoSource(realtime=True)
        self.mode = self.src.mode
        self.marker = marker

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.src.close()

    def read(self) -> StereoFrame:
        f = self.src.read()
        eyes = []
        for img, x in ((f.left, 120 + SYNTHETIC_SHIFT), (f.right, 120)):
            img = img.copy()
            s = self.marker.shape[0]
            img[50:50 + s, x:x + s] = self.marker
            eyes.append(img)
        return StereoFrame(eyes[0], eyes[1], f.host_ns, f.index)


def open_source(a, dict_):
    if a.synthetic:
        marker = cv2.aruco.generateImageMarker(dict_, SYNTHETIC_ID, 80)
        return SyntheticMarkers(cv2.copyMakeBorder(marker, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=255))
    if a.recording is not None:
        return Device(DeviceConfig.recording(a.recording))
    return Device(DeviceConfig.weevia_s1())


def main() -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--synthetic", action="store_true", help="generated frames with one marker instead of a camera")
    ap.add_argument("--recording", type=Path, help="read this recording instead of opening the camera")
    ap.add_argument("--frames", type=int, default=90, help="frames to read (default 90; a recording: up to its end)")
    ap.add_argument("--dict", default="APRILTAG_36h11", help="marker dictionary (default APRILTAG_36h11)")
    ap.add_argument("--out", type=Path, default=Path("markers.csv"), help="CSV file (default markers.csv)")
    ap.add_argument("--print-marker", nargs=2, metavar=("ID", "PNG"), help="write marker ID as an image and exit")
    a = ap.parse_args()
    if a.frames < 1:
        ap.error("--frames needs at least 1")
    dict_ = dictionary(a.dict)

    if a.print_marker:
        marker_id, png = int(a.print_marker[0]), Path(a.print_marker[1])
        img = cv2.aruco.generateImageMarker(dict_, marker_id, 600)
        img = cv2.copyMakeBorder(img, 75, 75, 75, 75, cv2.BORDER_CONSTANT, value=255)
        if not cv2.imwrite(str(png), img):
            print(f"Could not write {png}. Check the folder exists and the name ends in .png.", file=sys.stderr)
            return 2
        print(f"wrote marker {marker_id} of {a.dict} to {png}: print it with its white border")
        return 0

    detector = cv2.aruco.ArucoDetector(dict_)
    rows: list[list] = []
    seen: dict[int, dict[str, int]] = {}
    shifts: dict[int, list[float]] = {}
    read = 0
    try:
        with open_source(a, dict_) as cam:
            print("negotiated:", cam.mode.to_dict())
            for _ in range(a.frames):
                try:
                    f = cam.read()
                except EndOfRecording:
                    break
                read += 1
                centers: dict[str, dict[int, np.ndarray]] = {}
                for eye, img in zip(EYES, (f.left, f.right)):
                    corners, ids, _ = detector.detectMarkers(img)
                    centers[eye] = {}
                    for c, i in zip(corners, [] if ids is None else ids.ravel().tolist()):
                        pts = c.reshape(4, 2)
                        centers[eye][i] = pts.mean(axis=0)
                        seen.setdefault(i, {"left": 0, "right": 0, "both": 0})[eye] += 1
                        rows.append([f.index, f.host_ns, eye, i, *np.round(centers[eye][i], 2).tolist(),
                                     *np.round(pts.ravel(), 2).tolist()])
                for i in centers["left"].keys() & centers["right"].keys():
                    seen[i]["both"] += 1
                    shifts.setdefault(i, []).append(float(centers["left"][i][0] - centers["right"][i][0]))
    except DeviceError as exc:
        print(f"Camera error: {with_list_hint(exc)}", file=sys.stderr)
        return 2

    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["index", "host_ns", "eye", "id", "center_x", "center_y",
                    *(f"corner{k}_{xy}" for k in range(4) for xy in "xy")])
        w.writerows(rows)
    print(f"{read} frames, {len(rows)} markers found -> {a.out}")
    if not seen:
        print(f"No {a.dict} marker was found. Check the dictionary (--dict), that the whole marker with its white "
              "border is in view, and that it is lit by the illuminator.")
    for i in sorted(seen):
        s = seen[i]
        both = f"; left x - right x, median {np.median(shifts[i]):.1f} px" if i in shifts else ""
        print(f"marker {i}: left {s['left']} frames, right {s['right']}, both {s['both']}{both}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
