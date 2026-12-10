"""Undistort and stereo-rectify maps for the cv2.fisheye (Kannala-Brandt) model. Depends on numpy and OpenCV only.

Make the maps once, then only `cv2.remap` each frame (`remap_pair`).

Why OpenCV's automatic new camera matrix (balance / fov_scale) is not used:
  `cv2.fisheye.stereoRectify` / `estimateNewCameraMatrixForUndistortRectify` set the output focal length from the
  undistorted **edge pixels** of the frame. With a lens whose field of view is close to 180 degrees, the incidence
  angle at the frame edge exceeds 90 degrees, and such a point lands on no pinhole plane (tan theta diverges). The
  automatic P can then collapse to f ~ 0 without an error when edge pixels exceed 90 degrees. So here **the
  caller sets the horizontal field of view of the output pinhole (`rectified_hfov_deg`)** and P is built directly.
  The rotations (R1, R2) do not depend on K and follow OpenCV's `stereoRectify`.

Limit of a pinhole output: only incidence angles below 90 degrees fit. The wider the view (larger hfov), the lower
the resolution in the centre. The default of 90 degrees is a design choice, not a property of the camera.

Implementation: the pinhole K, R1/R2 (the rotation part of OpenCV's stereoRectify), P1/P2/Q and the rectification
maps (a port of OpenCV's fisheye.initUndistortRectifyMap, CV_32FC1 and CV_16SC2) are computed by the Rust core; in
the tests (made-up calibrations) they agree with cv2 within 1e-3 px (CV_32FC1) and one fixed-point step
(CV_16SC2). Only `remap_pair`, which applies the maps to frames, is OpenCV itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from opticmix_vision import _native

from .calibration import CameraIntrinsics, StereoCalibration, load_calibration

__all__ = ["RectifyMaps", "pinhole_matrix", "undistort_maps", "stereo_rectify_maps", "remap_pair",
           "DEFAULT_RECTIFIED_HFOV_DEG"]

DEFAULT_RECTIFIED_HFOV_DEG = 90.0
_NATIVE_MAP = {"32f": ((np.float32, ()), (np.float32, ())), "16s": ((np.int16, (2,)), (np.uint16, ()))}


def _core() -> Any:
    core = _native.core()
    if not hasattr(core, "stereo_rectify"):
        raise RuntimeError("opticmix_vision._core was built without rectification, so these Python files cannot "
                           f"use it — {_native.REBUILD_CORE}")
    return core


def _map_kind(map_type: int | None) -> str:
    """OpenCV map type -> core map type. The constant values differ between OpenCV versions (CV_16SC2: 11 in 4.x,
    35 in 5.x), so the running cv2's constants decide. As in OpenCV, 0 or less means CV_16SC2."""
    if map_type is None:
        return "32f"
    import cv2
    mt = int(map_type)
    if mt == cv2.CV_32FC1:
        return "32f"
    if mt == cv2.CV_16SC2 or mt <= 0:
        return "16s"
    raise ValueError(f"map_type must be CV_32FC1 or CV_16SC2: {map_type!r}")


def _maps(K: np.ndarray, D: np.ndarray, R: np.ndarray, P3: np.ndarray, out: tuple[int, int],
          map_type: int | None) -> tuple[np.ndarray, np.ndarray]:
    kind = _map_kind(map_type)
    raw = _core().undistort_rectify_map(
        np.asarray(K, dtype=np.float64).ravel().tolist(), np.asarray(D, dtype=np.float64).ravel().tolist(),
        np.asarray(R, dtype=np.float64).ravel().tolist(), np.asarray(P3, dtype=np.float64).ravel().tolist(),
        out, kind)
    return tuple(np.frombuffer(b, dtype=dt).reshape(out[1], out[0], *extra)
                 for b, (dt, extra) in zip(raw, _NATIVE_MAP[kind]))


@dataclass(frozen=True, eq=False)
class RectifyMaps:
    """Map pairs for `cv2.remap` and the rectification matrices. P1/P2 are 3x4, Q is 4x4 (for
    `cv2.reprojectImageTo3D`)."""

    left: tuple[np.ndarray, np.ndarray]
    right: tuple[np.ndarray, np.ndarray]
    R1: np.ndarray
    R2: np.ndarray
    P1: np.ndarray
    P2: np.ndarray
    Q: np.ndarray
    size: tuple[int, int]                 # (width, height) of the output
    source_size: tuple[int, int] | None = None

    @property
    def rectified_focal_px(self) -> float:
        return float(self.P1[0, 0])

    @property
    def baseline_from_P2_mm(self) -> float:
        """From P2[0,3] = Tx * f. Equals |t| of the input."""
        return float(abs(self.P2[0, 3] / self.P2[0, 0]))


def _size_tuple(size: Any) -> tuple[int, int]:
    w, h = int(size[0]), int(size[1])
    if w <= 0 or h <= 0:
        raise ValueError(f"size must be a positive (width, height): {size!r}")
    return w, h


def pinhole_matrix(size: tuple[int, int], hfov_deg: float) -> np.ndarray:
    """Output pinhole K. f = (w/2) / tan(hfov/2), principal point = image centre. hfov must be in (0, 180)."""
    return np.asarray(_core().pinhole_matrix(_size_tuple(size), float(hfov_deg)), dtype=np.float64)


def undistort_maps(intr: CameraIntrinsics, *, rectified_hfov_deg: float = DEFAULT_RECTIFIED_HFOV_DEG,
                   new_size: tuple[int, int] | None = None, R: np.ndarray | None = None,
                   map_type: int | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Undistort maps of one eye. Returns (map1, map2, P_new); P_new is the pinhole K (3x3) of the output image."""
    out = _size_tuple(new_size) if new_size is not None else _size_tuple(intr.size)
    Rm = np.eye(3) if R is None else np.asarray(R, dtype=np.float64)
    if Rm.shape != (3, 3):
        raise ValueError(f"R must be a (3,3) rotation matrix: {Rm.shape}")
    P = pinhole_matrix(out, rectified_hfov_deg)
    m1, m2 = _maps(intr.K, intr.D, Rm, P, out, map_type)
    return m1, m2, P


def _calibration(calib: StereoCalibration | str | Path | None) -> StereoCalibration:
    if isinstance(calib, StereoCalibration):
        return calib
    if calib is None:
        from . import calib as store
        return store.resolve()
    p = Path(calib)
    if not p.is_file():
        raise FileNotFoundError(f"No such calibration file: {p}. Give the path of the calibration file (.json) made "
                                "for your camera, or install it once with: python -m opticmix_vision.calib add "
                                "<file.json> and pass None")
    return load_calibration(p)


def stereo_rectify_maps(calib: StereoCalibration | str | Path | None, *, rectified_hfov_deg: float = DEFAULT_RECTIFIED_HFOV_DEG,
                        new_size: tuple[int, int] | None = None, map_type: int | None = None) -> RectifyMaps:
    """Rectification maps of both eyes. Extrinsics convention p_right = R * p_left + t (as OpenCV stereoRectify).

    R1/R2 follow `cv2.stereoRectify` (independent of K); P1/P2/Q are built with `pinhole_matrix`
    (the same form as OpenCV: P2[0,3] = Tx * f, Q[3,2] = -1/Tx; zero disparity, so both eyes share the principal
    point). An error when the baseline is not horizontal (|Tx| > |Ty|): vertical stereo is not supported.
    """
    calib = _calibration(calib)
    rec = _core().stereo_rectify(
        tuple(calib.left.size), tuple(calib.right.size), calib.extrinsics.R.ravel().tolist(),
        calib.extrinsics.t.ravel().tolist(), float(rectified_hfov_deg),
        _size_tuple(new_size) if new_size is not None else None)
    R1, R2, P1, P2, Q = (np.asarray(rec[k], dtype=np.float64) for k in ("R1", "R2", "P1", "P2", "Q"))
    out = tuple(rec["size"])
    l1, l2 = _maps(calib.left.K, calib.left.D, R1, P1[:, :3], out, map_type)
    r1, r2 = _maps(calib.right.K, calib.right.D, R2, P2[:, :3], out, map_type)
    return RectifyMaps(left=(l1, l2), right=(r1, r2), R1=R1, R2=R2, P1=P1, P2=P2, Q=Q, size=out,
                       source_size=tuple(calib.left.size))


def remap_pair(left: np.ndarray, right: np.ndarray, maps: RectifyMaps, *,
               interpolation: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    import cv2
    if maps.source_size is not None:
        w, h = maps.source_size
        for name, img in (("left", left), ("right", right)):
            if (img.shape[1], img.shape[0]) != (w, h):
                raise ValueError(f"The {name} eye is {img.shape[1]}x{img.shape[0]}; these maps are for {w}x{h} eyes. "
                                 f"Open the {2 * w}x{h} mode, or make the maps from the calibration file for the "
                                 "mode the frames come from.")
    interp = cv2.INTER_LINEAR if interpolation is None else int(interpolation)
    return (cv2.remap(left, maps.left[0], maps.left[1], interp),
            cv2.remap(right, maps.right[0], maps.right[1], interp))
