from __future__ import annotations

import csv
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from opticmix_vision import Device, DeviceConfig, EndOfRecording, StereoFrame
from opticmix_vision import mcap_export
from opticmix_vision.device import WEEVIA_S1, split_stereo
from opticmix_vision.recording import LOSSLESS_CODEC, Recorder
from opticmix_vision.synthetic import SyntheticStereoSource

make_reader = pytest.importorskip("mcap.reader").make_reader

EYE_W, EYE_H = 64, 32
LEFT, RIGHT = "/weevia/left/image_raw", "/weevia/right/image_raw"
LEFT_INFO, RIGHT_INFO = "/weevia/left/camera_info", "/weevia/right/camera_info"


class _CdrReader:
    def __init__(self, data: bytes) -> None:
        assert data[:4] == b"\x00\x01\x00\x00"
        self.b, self.i = data, 4

    def _take(self, align: int, n: int) -> bytes:
        self.i += -(self.i - 4) % align
        out = self.b[self.i:self.i + n]
        self.i += n
        return out

    def u8(self) -> int:
        return self._take(1, 1)[0]

    def u32(self) -> int:
        return struct.unpack("<I", self._take(4, 4))[0]

    def i32(self) -> int:
        return struct.unpack("<i", self._take(4, 4))[0]

    def f64s(self, n: int) -> list[float]:
        return list(struct.unpack(f"<{n}d", self._take(8, 8 * n))) if n else []

    def string(self) -> str:
        n = self.u32()
        raw = self._take(1, n)
        assert raw[-1:] == b"\x00"
        return raw[:-1].decode()

    def header(self) -> tuple[int, str]:
        sec, nsec = self.i32(), self.u32()
        return sec * 10**9 + nsec, self.string()


def _image(data: bytes) -> dict:
    r = _CdrReader(data)
    stamp, frame_id = r.header()
    h, w, enc, big, step = r.u32(), r.u32(), r.string(), r.u8(), r.u32()
    n = r.u32()
    pixels = r._take(1, n)
    assert r.i == len(data)
    return {"stamp": stamp, "frame_id": frame_id, "height": h, "width": w, "encoding": enc, "is_bigendian": big,
            "step": step, "pixels": np.frombuffer(pixels, np.uint8).reshape(h, step)[:, :w]}


def _camera_info(data: bytes) -> dict:
    r = _CdrReader(data)
    stamp, frame_id = r.header()
    h, w, model = r.u32(), r.u32(), r.string()
    d = r.f64s(r.u32())
    k, rr, p = r.f64s(9), r.f64s(9), r.f64s(12)
    binning = (r.u32(), r.u32())
    roi = (r.u32(), r.u32(), r.u32(), r.u32(), r.u8())
    assert r.i == len(data)
    return {"stamp": stamp, "frame_id": frame_id, "height": h, "width": w, "distortion_model": model, "d": d,
            "k": k, "r": rr, "p": p, "binning": binning, "roi": roi}


def _read(path: Path) -> tuple[dict, dict[str, list], dict]:
    with open(path, "rb") as fh:
        reader = make_reader(fh)
        header = reader.get_header()
        summary = reader.get_summary()
        by_topic: dict[str, list] = {}
        for schema, channel, message in reader.iter_messages(log_time_order=False):
            by_topic.setdefault(channel.topic, []).append((schema, channel, message))
        meta = {m.name: dict(m.metadata) for m in reader.iter_metadata()}
    return {"profile": header.profile, "summary": summary}, by_topic, meta


def _record(tmp_path: Path, frames: list[StereoFrame], *, codec: str = LOSSLESS_CODEC) -> Path:
    src = SyntheticStereoSource(eye_size=(EYE_W, EYE_H), fps=90.0)
    path = tmp_path / ("rec.mkv" if codec == LOSSLESS_CODEC else "rec.avi")
    with Recorder(path, src, codec=codec) as rec:
        for f in frames:
            rec.write(f)
    return path


def _frames(n: int, *, step_ns: int = 11_111_111) -> list[StereoFrame]:
    rng = np.random.default_rng(7)
    out = []
    for i in range(n):
        left = rng.integers(0, 256, (EYE_H, EYE_W), dtype=np.uint8)
        right = rng.integers(0, 256, (EYE_H, EYE_W), dtype=np.uint8)
        driver = (5_000_000_000 + i * 100, "media_foundation") if i % 2 else (None, None)
        out.append(StereoFrame(left, right, 3 * 10**9 + 7 + i * step_ns, i, driver_ns=driver[0], driver_clock=driver[1]))
    return out


def _csv_ns(path: Path) -> list[int]:
    with open(path.with_suffix(".csv"), newline="", encoding="utf-8") as fh:
        return [int(r["host_ns"]) for r in csv.DictReader(fh)]


_EYE_INFO = {
    "left": {"k": [40.0, 0, 31.5, 0, 40.5, 15.5, 0, 0, 1], "d": [-0.01, 0.002, -0.0003, 0.00004],
             "r": [0.9998, 0.01, -0.0175, -0.0101, 0.99995, -0.005, 0.0174, 0.0052, 0.99984],
             "p": [32.0, 0, 31.5, 0, 0, 32.0, 15.5, 0, 0, 0, 1, 0]},
    "right": {"k": [40.5, 0, 32.5, 0, 40.0, 16.0, 0, 0, 1], "d": [-0.011, 0.0021, -0.00031, 0.000041],
              "r": [0.9997, 0.012, -0.02, -0.0119, 0.99993, 0.004, 0.02, -0.0038, 0.99979],
              "p": [32.0, 0, 31.5, -2.048, 0, 32.0, 15.5, 0, 0, 0, 1, 0]},
}


def _flow(values: list[float]) -> str:
    return "[" + ", ".join(repr(float(v)) for v in values) + "]"


def _camera_info_yaml(tmp_path: Path, eye: str, size=(EYE_W, EYE_H), *, wrap: bool = False) -> Path:
    e = _EYE_INFO[eye]
    p_data = _flow(e["p"])
    if wrap:
        items = p_data.split(", ")
        p_data = ", ".join(items[:6]) + ",\n    " + ", ".join(items[6:])
    text = (f"# written by hand for the test\nimage_width: {size[0]}\nimage_height: {size[1]}\n"
            f'camera_name: "weevia_{eye}"\n'
            f"camera_matrix:\n  rows: 3\n  cols: 3\n  data: {_flow(e['k'])}\n"
            "distortion_model: equidistant\n"
            f"distortion_coefficients:\n  rows: 1\n  cols: 4\n  data: {_flow(e['d'])}\n"
            f"rectification_matrix:\n  rows: 3\n  cols: 3\n  data: {_flow(e['r'])}\n"
            f"projection_matrix:\n  rows: 3\n  cols: 4\n  data: {p_data}\n")
    path = tmp_path / f"{eye}.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_lossless_round_trip_gives_every_frame_its_csv_time_eye_and_pixels(tmp_path):
    frames = _frames(7)
    path = _record(tmp_path, frames)
    out = tmp_path / "out.mcap"
    assert mcap_export.export_mcap(path, out) == 7
    head, topics, meta = _read(out)
    assert head["profile"] == "ros2"
    assert set(topics) == {LEFT, RIGHT}
    ns = _csv_ns(path)
    assert ns == [f.host_ns for f in frames]
    for topic, eye, frame_id in ((LEFT, "left", "weevia_left_optical_frame"),
                                 (RIGHT, "right", "weevia_right_optical_frame")):
        msgs = topics[topic]
        assert len(msgs) == 7
        for k, (schema, channel, message) in enumerate(msgs):
            assert (schema.name, schema.encoding, channel.message_encoding) == ("sensor_msgs/msg/Image", "ros2msg",
                                                                              "cdr")
            assert message.log_time == message.publish_time == ns[k]
            assert message.sequence == k
            img = _image(message.data)
            assert img["stamp"] == ns[k] and img["frame_id"] == frame_id
            assert (img["encoding"], img["is_bigendian"], img["height"], img["width"], img["step"]) == (
                "mono8", 0, EYE_H, EYE_W, EYE_W)
            assert np.array_equal(img["pixels"], getattr(frames[k], eye))
            assert "host_ns" in channel.metadata["opticmix.stamp"]
    info = meta["opticmix_vision"]
    assert info["stamp"] == "host_ns" and info["frames"] == "7" and info["camera_info"] == "none"
    assert "perf_counter_ns" in info["stamp_note"] and "driver_ns" in info["stamp_note"]


def test_left_topic_is_the_left_eye_of_a_camera_whose_first_half_is_the_right_eye(tmp_path):
    assert WEEVIA_S1["lr_order"] == "first_is_right"
    raw = np.zeros((EYE_H, 2 * EYE_W), np.uint8)
    raw[:, :EYE_W] = 200
    raw[:, EYE_W:] = 40
    raw[0, EYE_W] = 41
    left, right = split_stereo(raw, "sbs", WEEVIA_S1["lr_order"])
    path = _record(tmp_path, [StereoFrame(left.copy(), right.copy(), 10**9 + i, i) for i in range(3)])
    out = tmp_path / "out.mcap"
    mcap_export.export_mcap(path, out)
    _, topics, _ = _read(out)
    for _, _, m in topics[LEFT]:
        assert np.array_equal(_image(m.data)["pixels"], raw[:, EYE_W:])
    for _, _, m in topics[RIGHT]:
        assert np.array_equal(_image(m.data)["pixels"], raw[:, :EYE_W])


def test_compressed_recording_exports_the_pixels_playback_decodes(tmp_path):
    path = _record(tmp_path, _frames(5), codec="MJPG")
    played = []
    with Device(DeviceConfig.recording(path)) as cam:
        while True:
            try:
                played.append(cam.read())
            except EndOfRecording:
                break
    out = tmp_path / "out.mcap"
    assert mcap_export.export_mcap(path, out) == len(played) == 5
    _, topics, meta = _read(out)
    for k, f in enumerate(played):
        assert np.array_equal(_image(topics[LEFT][k][2].data)["pixels"], f.left)
        assert np.array_equal(_image(topics[RIGHT][k][2].data)["pixels"], f.right)
    assert meta["opticmix_vision"]["compressed"] == "true"


def test_camera_info_files_add_camera_info_with_the_image_stamps(tmp_path):
    path = _record(tmp_path, _frames(4))
    files = (_camera_info_yaml(tmp_path, "left"), _camera_info_yaml(tmp_path, "right", wrap=True))
    out = tmp_path / "out.mcap"
    mcap_export.export_mcap(path, out, camera_info=files)
    _, topics, meta = _read(out)
    assert set(topics) == {LEFT, RIGHT, LEFT_INFO, RIGHT_INFO}
    ns = _csv_ns(path)
    for topic, eye, frame_id in ((LEFT_INFO, "left", "weevia_left_optical_frame"),
                                 (RIGHT_INFO, "right", "weevia_right_optical_frame")):
        msgs = topics[topic]
        assert [m.log_time for _, _, m in msgs] == ns
        for k, (schema, _, m) in enumerate(msgs):
            assert schema.name == "sensor_msgs/msg/CameraInfo" and m.sequence == k
            ci = _camera_info(m.data)
            assert ci["frame_id"] == frame_id and ci["stamp"] == m.log_time
            assert (ci["width"], ci["height"], ci["distortion_model"]) == (EYE_W, EYE_H, "equidistant")
            for name in ("d", "k", "r", "p"):
                assert ci[name] == _EYE_INFO[eye][name]
            assert ci["binning"] == (0, 0) and ci["roi"] == (0, 0, 0, 0, 0)
    assert meta["opticmix_vision"]["camera_info"] == "left.yaml, right.yaml"


def test_camera_info_for_another_size_or_not_camera_info_is_refused_and_leaves_no_file(tmp_path, capsys):
    path = _record(tmp_path, _frames(2))
    out = tmp_path / "out.mcap"
    left = _camera_info_yaml(tmp_path, "left", size=(80, 40))
    right = _camera_info_yaml(tmp_path, "right")
    assert mcap_export.main([str(path), str(out), "--camera-info", str(left), str(right)]) == 1
    assert "80x40" in capsys.readouterr().err
    not_info = tmp_path / "x.yaml"
    not_info.write_text("image_width: 64\n", encoding="utf-8")
    assert mcap_export.main([str(path), str(out), "--camera-info", str(not_info), str(right)]) == 1
    assert "not a camera_info YAML" in capsys.readouterr().err
    assert not out.exists() and not list(tmp_path.glob("*.part"))


def test_without_mcap_says_what_happened_and_what_to_install(tmp_path, monkeypatch, capsys):
    path = _record(tmp_path, _frames(2))
    for name in ("mcap", "mcap.writer"):
        monkeypatch.setitem(sys.modules, name, None)
    out = tmp_path / "out.mcap"
    assert mcap_export.main([str(path), str(out)]) == 2
    err = capsys.readouterr().err
    assert "mcap package" in err and "pip install mcap" in err
    assert not out.exists()


def test_recording_without_frames_is_refused(tmp_path):
    path = _record(tmp_path, _frames(3))
    csv_path = path.with_suffix(".csv")
    csv_path.write_text(csv_path.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
    out = tmp_path / "out.mcap"
    with pytest.warns(RuntimeWarning):
        with pytest.raises(ValueError, match="no frames"):
            mcap_export.export_mcap(path, out)
    assert not out.exists() and not list(tmp_path.glob("*.part"))


def test_broken_recordings_are_refused_with_a_message(tmp_path, capsys):
    out = tmp_path / "out.mcap"
    bad = tmp_path / "bad.avi"
    bad.write_bytes(b"not a video" * 100)
    bad.with_suffix(".csv").write_text("frame,host_ns\n0,1\n", encoding="utf-8")
    assert mcap_export.main([str(bad), str(out)]) == 1
    assert "could not open" in capsys.readouterr().err
    assert mcap_export.main([str(tmp_path / "missing.avi"), str(out)]) == 1
    assert "no such recording" in capsys.readouterr().err

    path = _record(tmp_path, _frames(2))
    path.with_suffix(".csv").unlink()
    assert mcap_export.main([str(path), str(out)]) == 1
    assert "rec.csv" in capsys.readouterr().err

    path.with_suffix(".csv").write_text("frame,host_ns\n0,abc\n1,2\n", encoding="utf-8")
    assert mcap_export.main([str(path), str(out)]) == 1
    assert "not a frame time row" in capsys.readouterr().err
    assert not out.exists() and not list(tmp_path.glob("*.part"))


def test_output_over_the_recordings_own_files_is_refused(tmp_path):
    path = _record(tmp_path, _frames(2))
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    for target in (path, path.with_suffix(".csv"), path.with_suffix(".json")):
        with pytest.raises(ValueError, match="recording"):
            mcap_export.export_mcap(path, target)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_runs_as_a_module(tmp_path):
    path = _record(tmp_path, _frames(3))
    out = tmp_path / "cli.mcap"
    root = Path(mcap_export.__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, "-m", "opticmix_vision.mcap_export", str(path), str(out)], cwd=root,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert "3 frames" in r.stdout
    _, topics, _ = _read(out)
    assert len(topics[LEFT]) == len(topics[RIGHT]) == 3
