from __future__ import annotations

import json

import pytest

from opticmix_vision import _native, calib, doctor, led, presets, recording, viewer
from opticmix_vision._ctrl_sim import SimBackend
from opticmix_vision.controls import Controls
from opticmix_vision.device import DeviceConfig, DeviceError

NOT_FOUND = "Weevia S1 ('WN Dual Camera') not found. No camera matches 'WN Dual Camera'. Video devices found: []"


@pytest.fixture
def no_camera(monkeypatch):
    def fail(cls, **kw):
        raise DeviceError(NOT_FOUND)
    monkeypatch.setattr(DeviceConfig, "weevia_s1", classmethod(fail))


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(presets, "store_dir", lambda: tmp_path / "presets")
    monkeypatch.setattr(calib, "store_dir", lambda: tmp_path / "calib")
    return tmp_path


def test_missing_extension_keeps_its_first_words_and_says_the_same_install_command_as_the_doctor():
    assert _native.MISSING.startswith("opticmix_vision._core (the compiled extension) is not installed")
    assert "pip install opticmix-vision" in _native.MISSING


def test_every_command_that_cannot_find_the_camera_points_to_the_doctor(no_camera, store, capsys):
    runs = {
        "[presets] could not open the camera: ": lambda: presets.main(["save", "n", "--usb-location", "X"]),
        "[calib] could not open the camera: ": lambda: calib.main(["check", "--usb-location", "X"]),
        "[viewer] could not open the camera: ": lambda: viewer.serve(viewer.build_parser().parse_args([]), dict),
    }
    try:
        from opticmix_vision.explorer import app as explorer_app
    except ImportError:
        explorer_app = None
    if explorer_app is not None:
        runs["[explorer] could not open the camera: "] = lambda: explorer_app.main(["--usb-location", "X"])
    for first, run in runs.items():
        assert run() == 2
        err = capsys.readouterr().err
        assert err.startswith(first + NOT_FOUND), err
        assert doctor.LIST_HINT in err, err


def test_a_missing_recording_is_not_sent_to_the_doctor(tmp_path, capsys):
    a = viewer.build_parser().parse_args(["--recording", str(tmp_path / "none.avi")])
    assert viewer.serve(a, dict) == 2
    err = capsys.readouterr().err
    assert err.startswith("[viewer] could not open the recording: ") and doctor.LIST_HINT not in err


def test_a_failed_read_in_the_viewer_says_what_to_do_next(capsys):
    a = viewer.build_parser().parse_args(["--synthetic"])

    def fail(src):
        raise DeviceError("frame read failed (timeout or camera unplugged)")
    assert viewer.serve(a, fail) == 2
    err = capsys.readouterr().err
    assert err.startswith("[viewer] frame read failed: frame read failed")
    assert "re-insert the USB cable" in err and "python -m opticmix_vision.doctor --open" in err


def _report(**over):
    r = {"sdk": {"core": {"present": True}, "distributions": {}, "opticmix_vision": "0"},
         "weevia_s1": {"name": "WN Dual Camera", "count": 1}, "usb": {"devices": []},
         "video_devices": {"devices": []}, "camera": None, "synthetic": False}
    r.update(over)
    return r


def test_doctor_findings_end_with_what_to_do():
    usb = {"devices": [{"name": "WN Dual Camera", "status": "Error", "link_speed": "Super"}]}
    (status,) = doctor._findings(_report(usb=usb))
    assert status.startswith("The operating system reports the Weevia S1 as: Error.") and "Re-insert the USB cable" in status
    cam = {"error": None, "opened": True, "mode": {}, "control_writes": {"by_this_run": 2},
           "measure": {"read_error": "frame read failed (timeout or camera unplugged)"}}
    read, writes = doctor._findings(_report(camera=cam))
    assert read.startswith("Reading frames failed: frame read failed") and "Re-insert the USB cable" in read
    assert writes.startswith("2 control writes happened during this run (expected 0).") and "issue" in writes


def _one_node(tmp_path):
    node = tmp_path / "class" / "video0"
    node.mkdir(parents=True)
    (node / "name").write_text("WN Dual Camera\n")
    (node / "index").write_text("0\n")
    return str(tmp_path / "class")


@pytest.mark.parametrize("access, told", [(False, True), (True, False), (None, False)])
def test_doctor_says_when_the_user_cannot_open_the_camera_node_on_linux(monkeypatch, tmp_path, access, told):
    monkeypatch.setattr(doctor, "_node_access", lambda path: access)
    r = doctor.collect(_platform="linux", _sysfs=_one_node(tmp_path))
    said = [f for f in r["findings"] if "/dev/video0" in f]
    assert bool(said) is told
    if told:
        assert said[0].startswith("Your user cannot read and write /dev/video0")
        assert said[0].endswith("See the README, 'Linux permissions', for the ways to get access; of those, only "
                                "access from the desktop seat has been run with the camera.")


def test_preset_file_errors_keep_their_first_words_and_say_how_to_get_a_good_file(store):
    p = store / "p.json"
    for text, first in (("{", f"{p} is not a preset: "),
                        (json.dumps({"format": "x"}), f"{p} is not a controls preset"),
                        (json.dumps({"format": presets.FORMAT, "version": 99}), f"{p}: preset version 99"),
                        (json.dumps({"format": presets.FORMAT, "version": presets.VERSION}), f"{p}: needs 'device'")):
        p.write_text(text, encoding="utf-8")
        with pytest.raises(presets.PresetError) as e:
            presets.read_preset(p)
        assert str(e.value).startswith(first) and "python -m opticmix_vision.presets save NAME" in str(e.value)
    with pytest.raises(presets.PresetError) as e:
        presets._resolve(str(store / "none.json"))
    assert str(e.value).startswith("No such file: ") and "python -m opticmix_vision.presets list" in str(e.value)


@pytest.mark.parametrize("edit, first", [
    (lambda d: d["controls"].update(focus={"value": 3}), "Not controls of this camera: ['focus']. "),
    (lambda d: d["controls"]["gain"].update(value=28.5), "gain must be a whole number within 0..255 on this camera: 28.5. "),
])
def test_preset_value_errors_say_how_to_fix_the_file(tmp_path, edit, first):
    c = Controls(SimBackend())
    try:
        p = c.save_preset(tmp_path / "a.json")
        doc = json.loads(p.read_text(encoding="utf-8"))
        edit(doc)
        p.write_text(json.dumps(doc), encoding="utf-8")
        with pytest.raises(presets.PresetError) as e:
            c.plan_preset(p)
    finally:
        c.close()
    assert str(e.value).startswith(first) and "a control left out of a preset is not touched" in str(e.value)
    assert str(e.value).endswith("Nothing was written.")


def test_calibration_file_errors_say_which_file_to_use(store):
    with pytest.raises(calib.CalibLookupError) as e:
        calib.add(str(store / "none.json"))
    assert str(e.value).startswith("No such file: ") and "calibration file" in str(e.value).split(". ", 1)[1]
    pytest.importorskip("opticmix_vision._core")
    p = store / "c.json"
    p.write_text(_calibration_without_serial(), encoding="utf-8")
    with pytest.raises(calib.CalibLookupError) as e:
        calib.add(str(p))
    assert str(e.value).startswith("This file has no S1-NNNN serial") and "label" in str(e.value)


def _calibration_without_serial() -> str:
    c = calib._synthetic_calibration()
    doc = json.loads(c.to_json())
    doc["device"] = {}
    return json.dumps(doc)


def test_recorder_and_playback_errors_say_what_to_do(tmp_path):
    from opticmix_vision.synthetic import SyntheticStereoSource
    src = SyntheticStereoSource(eye_size=(16, 8), realtime=False)
    r = recording.Recorder(tmp_path / "a.avi", src)
    r.close()
    with pytest.raises(ValueError) as e:
        r.write(src.read())
    assert str(e.value).startswith("recorder is closed") and "new Recorder" in str(e.value)
    (tmp_path / "file").write_text("x")
    with pytest.raises(OSError) as e:
        recording.Recorder(tmp_path / "file" / "b.avi", src).write(src.read())
    assert str(e.value).startswith("recording path is not a directory: ") and "folder" in str(e.value)
    bad = tmp_path / "bad.avi"
    bad.write_bytes(b"not a video")
    with pytest.raises(OSError) as e:
        recording.Playback(bad)
    assert str(e.value).startswith(f"OpenCV could not open the recording {bad}.")
    assert "MJPG with .avi" in str(e.value)


def test_a_disabled_led_control_says_how_to_enable_it():
    assert led.UNAVAILABLE_REASON.startswith("LedControl(prop=None) — the LED control was explicitly disabled.")
    assert "LedControl(cam)" in led.UNAVAILABLE_REASON


def test_the_viewer_says_the_dropped_frames_in_its_stop_message_only_not_again_as_a_warning(capsys):
    import warnings
    from pathlib import Path
    from types import SimpleNamespace

    def close():
        warnings.warn("r.avi: frames not recorded: 2", RuntimeWarning, stacklevel=2)
    rec = SimpleNamespace(path=Path("r.avi"), frames=10, compressed=True, estimated_missed_frames=3,
                          dropped_frames=2, missed_advice="", close=close)
    state = viewer.ViewerState()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        viewer._finish(rec, state)
    assert "the 2 frames the write queue dropped" in state.messages[-1]
