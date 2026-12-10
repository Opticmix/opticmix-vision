from __future__ import annotations

import argparse
import os
import struct
import sys
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from .device import Device, DeviceConfig, DeviceError, EndOfRecording

__all__ = ["export_mcap", "load_camera_info", "main", "TOPICS", "FRAME_IDS", "STAMP_NOTE", "MISSING_MCAP"]

TOPICS = {"left": "/weevia/left/image_raw", "right": "/weevia/right/image_raw",
          "left_info": "/weevia/left/camera_info", "right_info": "/weevia/right/camera_info"}
FRAME_IDS = {"left": "weevia_left_optical_frame", "right": "weevia_right_optical_frame"}
STAMP_NOTE = ("log_time, publish_time and header.stamp are the recording CSV's host_ns: the host's monotonic clock "
              "(time.perf_counter_ns) when the SDK read the frame, not a camera or exposure time and not wall-clock "
              "(epoch) time. Both eyes of a frame share it. The CSV's driver_ns and driver_clock are not exported.")
LR_NOTE = ("left = the left half of the recording: Recorder writes the left eye in the left half after applying the "
           "camera's lr_order, and DeviceConfig.recording reads it back first_is_left")
MISSING_MCAP = ("MCAP export needs the mcap package, which is not installed (it is not a dependency of "
                "opticmix-vision). Install it and run again: pip install mcap")

_SEP = "\n" + "=" * 80 + "\nMSG: "
_HEADER_DEFS = ["std_msgs/Header\nbuiltin_interfaces/Time stamp\nstring frame_id",
                "builtin_interfaces/Time\nint32 sec\nuint32 nanosec"]
_IMAGE_DEF = _SEP.join(["std_msgs/Header header\nuint32 height\nuint32 width\nstring encoding\nuint8 is_bigendian\n"
                        "uint32 step\nuint8[] data", *_HEADER_DEFS])
_CAMERA_INFO_DEF = _SEP.join([
    "std_msgs/Header header\nuint32 height\nuint32 width\nstring distortion_model\nfloat64[] d\nfloat64[9] k\n"
    "float64[9] r\nfloat64[12] p\nuint32 binning_x\nuint32 binning_y\nRegionOfInterest roi", *_HEADER_DEFS,
    "sensor_msgs/RegionOfInterest\nuint32 x_offset\nuint32 y_offset\nuint32 height\nuint32 width\nbool do_rectify"])
_QOS = ("- history: 1\n  depth: 10\n  reliability: 1\n  durability: 2\n  deadline:\n    sec: 0\n    nsec: 0\n"
        "  lifespan:\n    sec: 0\n    nsec: 0\n  liveliness: 1\n  liveliness_lease_duration:\n    sec: 0\n    nsec: 0\n"
        "  avoid_ros_namespace_conventions: false")


class _Cdr:
    def __init__(self) -> None:
        self.b = bytearray(b"\x00\x01\x00\x00")

    def put(self, align: int, data: bytes) -> "_Cdr":
        self.b += b"\x00" * (-(len(self.b) - 4) % align)
        self.b += data
        return self

    def u32(self, *values: int) -> "_Cdr":
        return self.put(4, struct.pack(f"<{len(values)}I", *values))

    def f64(self, values: Any) -> "_Cdr":
        v = np.asarray(values, dtype="<f8").ravel()
        return self.put(8, v.tobytes()) if v.size else self

    def string(self, s: str) -> "_Cdr":
        raw = s.encode() + b"\x00"
        return self.u32(len(raw)).put(1, raw)

    def header(self, ns: int, frame_id: str) -> "_Cdr":
        sec, nsec = divmod(int(ns), 10**9)
        return self.put(4, struct.pack("<iI", sec, nsec)).string(frame_id)


def _image(ns: int, frame_id: str, eye: np.ndarray) -> bytes:
    a = np.ascontiguousarray(eye, dtype=np.uint8)
    h, w = a.shape
    m = _Cdr().header(ns, frame_id).u32(h, w).string("mono8").put(1, b"\x00").u32(w, a.size)
    return bytes(m.put(1, a.tobytes()).b)


def _camera_info(ns: int, frame_id: str, ci: dict[str, Any]) -> bytes:
    m = _Cdr().header(ns, frame_id).u32(ci["height"], ci["width"]).string(ci["distortion_model"])
    m.u32(len(ci["d"])).f64(ci["d"]).f64(ci["k"]).f64(ci["r"]).f64(ci["p"])
    m.u32(0, 0, 0, 0, 0, 0).put(1, b"\x00")
    return bytes(m.b)


def _yaml_value(text: str) -> Any:
    text = text.strip()
    if text.startswith("["):
        return [float(v) for v in text.strip("[]").replace("\n", " ").split(",") if v.strip()]
    return text.strip("\"'")


def load_camera_info(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    top: dict[str, Any] = {}
    key = sub = None
    pending = ""
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if pending:
            pending += " " + line.strip()
            if "]" in line:
                top[key][sub] = _yaml_value(pending)
                pending = ""
            continue
        if not line.strip():
            continue
        name, _, value = line.strip().partition(":")
        if not raw.startswith((" ", "\t")):
            key = name.strip()
            top[key] = _yaml_value(value) if value.strip() else {}
        elif isinstance(top.get(key), dict):
            sub = name.strip()
            if value.strip().startswith("[") and "]" not in value:
                pending = value.strip()
            else:
                top[key][sub] = _yaml_value(value)
    try:
        ci = {"width": int(top["image_width"]), "height": int(top["image_height"]),
              "distortion_model": str(top["distortion_model"]),
              "d": list(top["distortion_coefficients"]["data"]), "k": list(top["camera_matrix"]["data"]),
              "r": list(top["rectification_matrix"]["data"]), "p": list(top["projection_matrix"]["data"])}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{p} is not a camera_info YAML (camera_calibration_parsers format: image_width, "
                         "image_height, camera_matrix, distortion_model, distortion_coefficients, "
                         f"rectification_matrix, projection_matrix): {type(exc).__name__}: {exc}") from exc
    for name, n in {"k": 9, "r": 9, "p": 12}.items():
        if len(ci[name]) != n:
            raise ValueError(f"{p}: {name} has {len(ci[name])} values, a camera_info needs {n}")
    return ci


def export_mcap(recording: str | Path, out: str | Path, *,
                camera_info: tuple[str | Path, str | Path] | None = None) -> int:
    try:
        from mcap.writer import Writer
    except ImportError as exc:
        raise ModuleNotFoundError(MISSING_MCAP) from exc
    rec, out = Path(recording), Path(out)
    own = [rec, rec.with_suffix(".csv"), rec.with_suffix(".json")]
    if out.resolve() in {p.resolve() for p in own}:
        raise ValueError(f"{out} is one of the recording's own files: write the MCAP to another name, e.g. "
                         f"{rec.stem}.mcap")
    if rec.is_file() and not own[1].is_file():
        raise ValueError(f"{own[1]} is missing: it holds the frame times the MCAP needs. Export a recording with "
                         "its .csv beside it.")
    infos = None
    if camera_info is not None:
        if len(camera_info) != 2:
            raise ValueError("camera_info takes two files, left then right")
        infos = {eye: load_camera_info(f) for eye, f in zip(FRAME_IDS, camera_info)}
    part = out.with_name(out.name + ".part")
    try:
        with Device(DeviceConfig.recording(rec)) as cam, open(part, "wb") as fh:
            cam.playback.recorded_time = True
            w = Writer(fh)
            w.start(profile="ros2", library=f"opticmix_vision {__version__}")
            channel_meta = {"offered_qos_profiles": _QOS, "opticmix.stamp": STAMP_NOTE}
            image_schema = w.register_schema("sensor_msgs/msg/Image", "ros2msg", _IMAGE_DEF.encode())
            ch = {eye: w.register_channel(TOPICS[eye], "cdr", image_schema, channel_meta) for eye in FRAME_IDS}
            if infos is not None:
                info_schema = w.register_schema("sensor_msgs/msg/CameraInfo", "ros2msg", _CAMERA_INFO_DEF.encode())
                for eye in FRAME_IDS:
                    ch[f"{eye}_info"] = w.register_channel(TOPICS[f"{eye}_info"], "cdr", info_schema, channel_meta)
            n = 0
            while True:
                try:
                    f = cam.read()
                except EndOfRecording:
                    break
                ns = int(f.host_ns)
                for eye, frame_id in FRAME_IDS.items():
                    img = getattr(f, eye)
                    if infos is not None and (infos[eye]["width"], infos[eye]["height"]) != (img.shape[1], img.shape[0]):
                        raise ValueError(f"the {eye} camera_info is for {infos[eye]['width']}x{infos[eye]['height']} "
                                         f"images and the recording's {eye} eye is {img.shape[1]}x{img.shape[0]}: "
                                         "give the camera_info of the camera and mode that recorded it, or leave out "
                                         "--camera-info.")
                    w.add_message(ch[eye], ns, _image(ns, frame_id, img), ns, f.index)
                    if infos is not None:
                        w.add_message(ch[f"{eye}_info"], ns, _camera_info(ns, frame_id, infos[eye]), ns, f.index)
                n += 1
            if n == 0:
                raise ValueError(f"{rec} has no frames to export (its .csv lists none, or the video holds none).")
            recorded = (cam.recording_info or {}).get("recording") or {}
            w.add_metadata("opticmix_vision", {
                "exporter": f"opticmix_vision.mcap_export {__version__}", "recording": rec.name, "frames": str(n),
                "stamp": "host_ns", "stamp_note": STAMP_NOTE, "left_right": LR_NOTE,
                "codec": str(recorded.get("codec", "")), "compressed": str(recorded.get("compressed", "")).lower(),
                "camera_info": ", ".join(Path(f).name for f in camera_info) if camera_info is not None else "none"})
            w.finish()
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    return n


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m opticmix_vision.mcap_export", allow_abbrev=False,
        description="Converts an SDK recording (video + .csv + .json) to an MCAP file in the ROS 2 profile "
                    "with sensor_msgs/msg/Image (mono8, CDR) on /weevia/left/image_raw and /weevia/right/image_raw, "
                    "and sensor_msgs/msg/CameraInfo on /weevia/<eye>/camera_info with --camera-info. Time stamps are "
                    "the recording's host_ns (host monotonic clock), not camera time. Needs: pip install mcap")
    p.add_argument("recording", help="the video file a Recorder wrote (its .csv and .json beside it)")
    p.add_argument("out", help="the MCAP file to write")
    p.add_argument("--camera-info", nargs=2, metavar=("LEFT_YAML", "RIGHT_YAML"),
                   help="camera_info YAML files (camera_calibration_parsers format), left then right: adds "
                        "/weevia/left/camera_info and /weevia/right/camera_info with the same stamps as the images")
    a = p.parse_args(argv)
    try:
        n = export_mcap(a.recording, a.out, camera_info=a.camera_info)
    except ModuleNotFoundError as exc:
        print(f"[mcap_export] {exc}", file=sys.stderr)
        return 2
    except (DeviceError, OSError, ValueError) as exc:
        print(f"[mcap_export] {exc}", file=sys.stderr)
        return 1
    topics = [TOPICS[k] for k in TOPICS if a.camera_info is not None or not k.endswith("_info")]
    print(f"[mcap_export] wrote {a.out}: {n} frames on {', '.join(topics)}; stamps = the recording's host_ns")
    return 0


if __name__ == "__main__":
    sys.exit(main())
