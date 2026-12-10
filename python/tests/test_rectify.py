"""rectify — map shape and finiteness, P from an explicit hfov does not degenerate, P2/Q and the baseline, maps agree
with the KB4 projection (checked backwards), remap."""

from __future__ import annotations

import math

import numpy as np
import pytest

from opticmix_vision import _native, calib
from opticmix_vision.calibration import (CameraIntrinsics, StereoCalibration, StereoExtrinsics, save_calibration,
                                         synthetic_equidistant)
from opticmix_vision.rectify import pinhole_matrix, remap_pair, stereo_rectify_maps, undistort_maps

SIZE = (640, 400)
FOV_SYNTH = 150.0       # made-up value (not measured), wide on purpose so the horizontal edge exceeds 90 degrees
BASELINE = 64.0         # made-up constant
HFOV_OUT = 90.0


def _rot_xyz_deg(x: float, y: float, z: float) -> np.ndarray:
    a, b, c = np.radians([x, y, z])
    rx = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
    ry = np.array([[np.cos(b), 0, np.sin(b)], [0, 1, 0], [-np.sin(b), 0, np.cos(b)]])
    rz = np.array([[np.cos(c), -np.sin(c), 0], [np.sin(c), np.cos(c), 0], [0, 0, 1]])
    return rz @ ry @ rx


def _calib(R: np.ndarray | None = None) -> StereoCalibration:
    left = synthetic_equidistant(SIZE, FOV_SYNTH)
    right = CameraIntrinsics(K=left.K, D=np.array([0.02, -0.004, 0.0, 0.0]), size=SIZE)   # a different D for each eye
    return StereoCalibration(left=left, right=right,
                             extrinsics=StereoExtrinsics(R=np.eye(3) if R is None else R, t=[-BASELINE, 0.0, 0.0]))


def test_pinhole_matrix_focal_and_limits():
    K = pinhole_matrix((640, 400), 90.0)
    assert K[0, 0] == pytest.approx(320.0) and K[1, 1] == pytest.approx(320.0)
    assert (K[0, 2], K[1, 2]) == (320.0, 200.0)
    for bad in (0.0, 180.0, 200.0):
        with pytest.raises(ValueError, match="hfov"):
            pinhole_matrix((640, 400), bad)


def test_undistort_maps_shape_finite_and_P():
    intr = synthetic_equidistant(SIZE, FOV_SYNTH)
    m1, m2, P = undistort_maps(intr, rectified_hfov_deg=HFOV_OUT)
    assert m1.shape == (SIZE[1], SIZE[0]) and m2.shape == (SIZE[1], SIZE[0])
    assert np.all(np.isfinite(m1)) and np.all(np.isfinite(m2))
    assert P[0, 0] == pytest.approx((SIZE[0] / 2) / math.tan(math.radians(HFOV_OUT / 2)))
    m1s, _, Ps = undistort_maps(intr, new_size=(320, 200), rectified_hfov_deg=HFOV_OUT)
    assert m1s.shape == (200, 320) and Ps[0, 2] == 160.0


def test_stereo_rectify_not_degenerate_even_when_frame_edges_exceed_90deg():
    """Incidence angle at the horizontal edge: (320 px / f) -> about 120 degrees > 90 with the synthetic 150 degree
    lens."""
    c = _calib()
    edge_theta = math.degrees((SIZE[0] / 2) / c.left.fx)
    assert edge_theta > 90.0
    maps = stereo_rectify_maps(c, rectified_hfov_deg=HFOV_OUT)
    assert maps.rectified_focal_px == pytest.approx(320.0)
    for m in (*maps.left, *maps.right):
        assert m.shape == (SIZE[1], SIZE[0]) and np.all(np.isfinite(m))
    assert maps.P1.shape == (3, 4) and maps.P2.shape == (3, 4) and maps.Q.shape == (4, 4)
    assert maps.baseline_from_P2_mm == pytest.approx(BASELINE, rel=1e-9)
    assert maps.P1[0, 0] == maps.P2[0, 0] and maps.P1[0, 2] == maps.P2[0, 2]   # zero-disparity


def test_R1_R2_match_opencv_stereo_rectify():
    import cv2
    R = _rot_xyz_deg(1.5, -2.0, 0.7)
    c = _calib(R)
    maps = stereo_rectify_maps(c, rectified_hfov_deg=HFOV_OUT)
    K = np.array([[500.0, 0, 320], [0, 500.0, 200], [0, 0, 1]])
    R1, R2, *_ = cv2.stereoRectify(K, np.zeros(5), K, np.zeros(5), SIZE, R, c.extrinsics.t.reshape(3, 1),
                                   flags=cv2.CALIB_ZERO_DISPARITY, alpha=0.0)
    assert np.allclose(maps.R1, R1) and np.allclose(maps.R2, R2)
    # after rectification the baseline must be purely horizontal
    t2 = maps.R2 @ c.extrinsics.t
    assert abs(t2[1]) < 1e-9 and abs(t2[2]) < 1e-9 and t2[0] == pytest.approx(-BASELINE)


def _kb4(intr: CameraIntrinsics, pts_cam: np.ndarray) -> np.ndarray:
    import cv2
    p, _ = cv2.fisheye.projectPoints(pts_cam.reshape(-1, 1, 3), np.zeros(3), np.zeros(3), intr.K, intr.D)
    return p.reshape(-1, 2)


def _project(P: np.ndarray, X_rect: np.ndarray) -> np.ndarray:
    hom = (P @ np.hstack([X_rect, np.ones((len(X_rect), 1))]).T).T
    return hom[:, :2] / hom[:, 2:3]


def test_rectify_maps_agree_with_kb4_projection_both_eyes():
    """OpenCV convention: P1 and P2 both take points in the **rectified-left frame** (the 4th column of P2, Tx * f,
    is the right camera's offset). So X_left -> X' = R1 * X_left -> u_l = P1[X',1], u_r = P2[X',1], and
    the left map at u_l must point at the KB4 projection of X_left, the right map at u_r at the KB4 projection of
    X_right = R * X_left + t. When this passes, the directions and signs of R1/R2/P1/P2 agree with
    initUndistortRectifyMap."""
    R = _rot_xyz_deg(1.0, -1.5, 0.5)
    c = _calib(R)
    maps = stereo_rectify_maps(c, rectified_hfov_deg=HFOV_OUT)
    rng = np.random.default_rng(0)
    X_left = rng.uniform([-150, -100, 300], [150, 100, 700], size=(60, 3))          # left camera coordinates, mm
    X_right = (c.extrinsics.R @ X_left.T).T + c.extrinsics.t                          # the same points, right coordinates
    X_rect = (maps.R1 @ X_left.T).T
    u_l, u_r = _project(maps.P1, X_rect), _project(maps.P2, X_rect)
    f_l, f_r = _kb4(c.left, X_left), _kb4(c.right, X_right)
    checked = 0
    for (ul, vl), (ur, vr), (fl_x, fl_y), (fr_x, fr_y) in zip(u_l, u_r, f_l, f_r):
        xl, yl, xr, yr = int(round(ul)), int(round(vl)), int(round(ur)), int(round(vr))
        if not (0 <= xl < SIZE[0] and 0 <= yl < SIZE[1] and 0 <= xr < SIZE[0] and 0 <= yr < SIZE[1]):
            continue
        assert abs(maps.left[0][yl, xl] - fl_x) < 1.5 and abs(maps.left[1][yl, xl] - fl_y) < 1.5
        assert abs(maps.right[0][yr, xr] - fr_x) < 1.5 and abs(maps.right[1][yr, xr] - fr_y) < 1.5
        assert abs(vl - vr) < 1e-6                              # rectified: same row (horizontal epipolar line)
        assert ul - ur > 0                                      # positive disparity (x_l - x_r > 0)
        checked += 1
    assert checked >= 30


def test_Q_reprojects_disparity_to_depth():
    """For the left/right pixel disparity d of one 3D point in rectified coordinates, Q must give Z = f * B / d."""
    c = _calib()
    maps = stereo_rectify_maps(c, rectified_hfov_deg=HFOV_OUT)
    X = np.array([30.0, -20.0, 500.0])                       # left (= rectified, R = I) coordinates
    f, cx, cy = maps.P1[0, 0], maps.P1[0, 2], maps.P1[1, 2]
    u_l, v_l = f * X[0] / X[2] + cx, f * X[1] / X[2] + cy
    d = f * BASELINE / X[2]                                   # positive disparity (x_l - x_r)
    hom = maps.Q @ np.array([u_l, v_l, d, 1.0])
    XYZ = hom[:3] / hom[3]
    assert np.allclose(XYZ, X, atol=1e-6)


def test_remap_pair_outputs_new_size():
    c = _calib()
    maps = stereo_rectify_maps(c, new_size=(320, 200), rectified_hfov_deg=HFOV_OUT)
    L = np.random.default_rng(1).integers(0, 255, (SIZE[1], SIZE[0]), dtype=np.uint8)
    l2, r2 = remap_pair(L, L.copy(), maps)
    assert l2.shape == (200, 320) and r2.shape == (200, 320) and l2.dtype == np.uint8


def test_stereo_rectify_rejects_size_mismatch_and_vertical_baseline():
    a = synthetic_equidistant(SIZE, FOV_SYNTH)
    b = synthetic_equidistant((320, 200), FOV_SYNTH)
    with pytest.raises(ValueError, match="different sizes"):
        stereo_rectify_maps(StereoCalibration(left=a, right=b, extrinsics=StereoExtrinsics(R=np.eye(3), t=[-1, 0, 0])))
    with pytest.raises(ValueError, match="not horizontal"):
        stereo_rectify_maps(StereoCalibration(left=a, right=a, extrinsics=StereoExtrinsics(R=np.eye(3), t=[0, -64, 0])))


@pytest.mark.parametrize("map_type", [None, "16s"])
def test_maps_match_opencv_fisheye_maps(map_type):
    import cv2
    c = _calib(_rot_xyz_deg(1.0, -1.5, 0.5))
    mt = cv2.CV_16SC2 if map_type == "16s" else cv2.CV_32FC1
    maps = stereo_rectify_maps(c, rectified_hfov_deg=HFOV_OUT, new_size=(320, 200), map_type=mt)
    for eye, R, P, ours in ((c.left, maps.R1, maps.P1, maps.left), (c.right, maps.R2, maps.P2, maps.right)):
        ref = cv2.fisheye.initUndistortRectifyMap(eye.K, eye.D, R, P[:, :3], (320, 200), mt)
        for a, b in zip(ours, ref):
            assert a.shape == b.shape and a.dtype == b.dtype
            ok = np.isfinite(b) if b.dtype == np.float32 else np.ones(b.shape, bool)
            assert np.all(np.isfinite(a) == np.isfinite(b))
            assert np.abs(a[ok].astype(np.float64) - b[ok].astype(np.float64)).max() <= (1e-3 if map_type is None else 1)


def test_remap_pair_refuses_frames_of_another_mode():
    maps = stereo_rectify_maps(_calib(), rectified_hfov_deg=HFOV_OUT)
    small = np.zeros((200, 320), np.uint8)
    with pytest.raises(ValueError, match=r"left eye is 320x200; these maps are for 640x400 eyes\. Open the 1280x400 mode"):
        remap_pair(small, small, maps)


def test_maps_from_a_file_path_and_from_the_installed_file(tmp_path, monkeypatch):
    c = _calib()
    f = save_calibration(c, tmp_path / "unit.json")
    from_path = stereo_rectify_maps(str(f), rectified_hfov_deg=HFOV_OUT)
    assert np.array_equal(from_path.left[0], stereo_rectify_maps(c, rectified_hfov_deg=HFOV_OUT).left[0])
    with pytest.raises(FileNotFoundError, match="No such calibration file.*calib add"):
        stereo_rectify_maps(tmp_path / "missing.json")
    monkeypatch.setattr(calib, "store_dir", lambda: tmp_path / "store")
    with pytest.raises(calib.CalibLookupError, match="No calibration installed"):
        stereo_rectify_maps(None)


def test_a_core_without_rectification_says_what_to_install(monkeypatch):
    c, real = _calib(), _native.core()

    class Published:
        def __getattr__(self, name):
            if name in ("pinhole_matrix", "stereo_rectify", "undistort_rectify_map"):
                raise AttributeError(name)
            return getattr(real, name)

    with monkeypatch.context() as m:
        m.setattr(_native, "core", Published)
        with pytest.raises(RuntimeError, match="built without rectification.*pip install"):
            stereo_rectify_maps(c)


def test_rectified_generated_frames_line_up_row_by_row():
    from opticmix_vision.calib import _match
    from opticmix_vision.synthetic import SyntheticPlaneSource
    eye = synthetic_equidistant((400, 400), 180.0)
    c = StereoCalibration(left=eye, right=eye,
                          extrinsics=StereoExtrinsics(R=_rot_xyz_deg(2.0, -1.0, 1.5), t=[-64.0, 3.0, 1.0]))
    maps = stereo_rectify_maps(c, rectified_hfov_deg=HFOV_OUT)
    f = SyntheticPlaneSource(c, seed=2).read()
    raw = _match(f.left, f.right)
    rect = _match(*remap_pair(f.left, f.right, maps))
    assert len(raw) >= 30 and len(rect) >= 30
    assert np.median(np.abs(raw[:, 1] - raw[:, 3])) > 2.0
    assert np.median(np.abs(rect[:, 1] - rect[:, 3])) < 0.5
    assert np.median(rect[:, 0] - rect[:, 2]) > 0


def test_example_rectifies_generated_frames(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    example = Path(__file__).resolve().parents[1] / "examples" / "rectify_pair.py"
    r = subprocess.run([sys.executable, str(example), "--synthetic", "--frames", "3", "--size", "320x320",
                        "--out", str(tmp_path / "out")], cwd=tmp_path, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "rectified 3 frames: eyes 400x400 -> 320x320, horizontal field of view 90 degrees" in r.stdout
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [f"rectified_00000{i}.png" for i in range(3)]


def test_example_says_what_to_do_without_a_calibration_file(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    example = Path(__file__).resolve().parents[1] / "examples" / "rectify_pair.py"
    r = subprocess.run([sys.executable, str(example), "--recording", str(tmp_path / "none.avi")], cwd=tmp_path,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    assert r.returncode == 2 and r.stderr.strip(), r.stdout + r.stderr


def test_example_reads_a_calibration_file_given_by_path(tmp_path, capsys):
    import argparse
    import importlib.util
    from pathlib import Path
    from opticmix_vision.synthetic import SyntheticPlaneSource
    spec = importlib.util.spec_from_file_location(
        "rectify_pair", Path(__file__).resolve().parents[1] / "examples" / "rectify_pair.py")
    example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(example)
    c = example.made_up()
    path = save_calibration(c, tmp_path / "unit.json")
    a = argparse.Namespace(hfov=90.0, size=None, frames=2, out=None)
    assert example.rectify(SyntheticPlaneSource(c), path, a) == 0
    assert "rectified 2 frames: eyes 400x400 -> 400x400" in capsys.readouterr().out
