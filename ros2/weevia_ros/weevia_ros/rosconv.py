"""numpy ↔ sensor_msgs, dict → CameraInfo. 노드들이 같이 쓴다."""
from __future__ import annotations

import array

import numpy as np
from sensor_msgs.msg import CameraInfo, Image


def to_image(arr: np.ndarray, stamp, frame_id: str) -> Image:
    m = Image()
    m.header.stamp, m.header.frame_id = stamp, frame_id
    m.height, m.width = int(arr.shape[0]), int(arr.shape[1])
    m.encoding, m.is_bigendian, m.step = "mono8", 0, int(arr.shape[1])
    # array.array('B'): Humble's generated setter checks any other sequence byte by byte (about 100 ms for one
    # 1600x800 frame); an array.array of type code 'B' is taken as it is in Humble and Jazzy.
    data = array.array("B")
    data.frombytes(np.ascontiguousarray(arr).tobytes())
    m.data = data
    return m


def from_image(m: Image) -> np.ndarray:
    if m.encoding != "mono8":
        raise ValueError(f"mono8 expected, got {m.encoding}")
    return np.frombuffer(m.data, np.uint8).reshape(m.height, m.step)[:, : m.width]


def to_camera_info(ci: dict, stamp, frame_id: str) -> CameraInfo:
    m = CameraInfo()
    m.header.stamp, m.header.frame_id = stamp, frame_id
    m.width, m.height, m.distortion_model = ci["width"], ci["height"], ci["distortion_model"]
    m.d, m.k, m.r, m.p = ci["d"], ci["k"], ci["r"], ci["p"]
    return m


def from_camera_info(m: CameraInfo) -> dict:
    return {"width": int(m.width), "height": int(m.height), "distortion_model": m.distortion_model,
            "d": [float(v) for v in m.d], "k": [float(v) for v in m.k], "r": [float(v) for v in m.r],
            "p": [float(v) for v in m.p]}
