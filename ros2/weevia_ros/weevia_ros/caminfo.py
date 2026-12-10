"""camera_calibration_parsers 형식 YAML(ROS camera_calibration 이 저장하는 형식) → 평평한 dict. ROS 를 import 하지 않는다."""
from __future__ import annotations

from pathlib import Path

import yaml

EYE_SIZE = (800, 800)


def check_camera_name(name: str) -> str:
    if not (name.replace("_", "").isalnum() and name.isascii()):
        raise ValueError(f"camera_name {name!r} is not usable: use ASCII letters, digits and _ only, "
                         "with at least one letter or digit")
    return name


def load_camera_info(path: str | Path) -> dict:
    if not str(path).strip():
        raise ValueError("camera_info YAML path is empty — pass left_camera_info / right_camera_info")
    y = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return {
        "width": int(y["image_width"]), "height": int(y["image_height"]),
        "distortion_model": y["distortion_model"],
        "d": [float(v) for v in y["distortion_coefficients"]["data"]],
        "k": [float(v) for v in y["camera_matrix"]["data"]],
        "r": [float(v) for v in y["rectification_matrix"]["data"]],
        "p": [float(v) for v in y["projection_matrix"]["data"]],
    }


def load_stereo_camera_info(left: str | Path, right: str | Path) -> dict | None:
    """둘 다 주면 {"left": dict, "right": dict}, 둘 다 비면 None(미보정), 하나만 주면 ValueError."""
    given = [bool(str(p).strip()) for p in (left, right)]
    if not any(given):
        return None
    if not all(given):
        raise ValueError("pass both left_camera_info and right_camera_info, or neither (uncalibrated)")
    info = {"left": load_camera_info(left), "right": load_camera_info(right)}
    for eye, path in (("left", left), ("right", right)):
        size = (info[eye]["width"], info[eye]["height"])
        if size != EYE_SIZE:
            raise ValueError(
                f"{eye}_camera_info {path} is for {size[0]}x{size[1]} images, but each Weevia S1 eye image is "
                f"{EYE_SIZE[0]}x{EYE_SIZE[1]}: calibrate from the left/image_raw and right/image_raw topics "
                "(not from the 1600x800 side-by-side frame) and pass those files")
    return info


def calibration_baseline_m(right: dict) -> float:
    fx, tx = right["p"][0], right["p"][3]
    if fx <= 0 or tx >= 0:
        raise ValueError(
            f"right_camera_info's projection_matrix gives no baseline (P[0] = {fx}, P[3] = {tx}; for the right camera "
            "of a stereo calibration P[3] = -P[0] * baseline is negative): check that the left and right files are "
            "not swapped and come from a stereo calibration")
    return -tx / fx


def right_eye_baseline_m(baseline_arg: str, right: dict | None) -> float | None:
    given = float(baseline_arg) if str(baseline_arg).strip() else None
    if right is None:
        return given
    from_file = calibration_baseline_m(right)
    if given is None:
        return from_file
    off = abs(given - from_file) / from_file
    if off > 0.01:
        raise ValueError(
            f"baseline_m:={given} differs from the right calibration file's baseline {from_file:.6f} m (-P[3] / P[0]) "
            f"by {off * 100:.1f} %, more than 1 %: leave baseline_m empty to use the file's value, or pass the "
            "baseline and files of the same calibration")
    return given


def uncalibrated(width: int, height: int) -> dict:
    """보정 파일이 없을 때 — 크기만 채우고 K·R·P 는 0, D 는 비움(camera_info_manager 의 미보정 관례)."""
    return {"width": int(width), "height": int(height), "distortion_model": "",
            "d": [], "k": [0.0] * 9, "r": [0.0] * 9, "p": [0.0] * 12}


def save_camera_info(path: str | Path, ci: dict, camera_name: str) -> None:
    if (ci["width"], ci["height"]) != EYE_SIZE:
        raise ValueError(f"camera_info is for {ci['width']}x{ci['height']} images, but each Weevia S1 eye image is "
                         f"{EYE_SIZE[0]}x{EYE_SIZE[1]}: calibrate from the left/image_raw and right/image_raw topics")

    def matrix(rows, cols, data):
        return {"rows": rows, "cols": cols, "data": [float(v) for v in data]}

    doc = {
        "image_width": int(ci["width"]), "image_height": int(ci["height"]), "camera_name": camera_name,
        "camera_matrix": matrix(3, 3, ci["k"]),
        "distortion_model": ci["distortion_model"],
        "distortion_coefficients": matrix(1, len(ci["d"]), ci["d"]),
        "rectification_matrix": matrix(3, 3, ci["r"]),
        "projection_matrix": matrix(3, 4, ci["p"]),
    }
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc, sort_keys=False, default_flow_style=None), encoding="utf-8")
