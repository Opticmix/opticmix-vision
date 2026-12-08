from __future__ import annotations

import logging
import sys
import warnings

import pytest

from opticmix_vision import _native, devices, doctor
from opticmix_vision import device as device_mod
from opticmix_vision.device import Device, DeviceConfig, DeviceError

OPEN_FIRST_LINE = "failed to open the camera: device=0 backend=dshow (unplugged, wrong index, or in use by another app?)"


class Cap:
    def __init__(self, width=1600, height=800, fourcc="MJPG", backend="DSHOW", opened=True):
        self.width, self.height, self.fourcc, self.backend, self.opened = width, height, fourcc, backend, opened

    def isOpened(self):
        return self.opened

    def getBackendName(self):
        return self.backend

    def set(self, prop, value):
        return True

    def get(self, prop):
        import cv2
        if prop == cv2.CAP_PROP_FRAME_WIDTH:
            return float(self.width)
        if prop == cv2.CAP_PROP_FRAME_HEIGHT:
            return float(self.height)
        if prop == cv2.CAP_PROP_FPS:
            return 90.0
        if prop == cv2.CAP_PROP_FOURCC:
            return float(sum(ord(ch) << (8 * i) for i, ch in enumerate(self.fourcc)))
        return 0.0

    def release(self):
        pass


def weevia(**kw) -> DeviceConfig:
    return DeviceConfig(**{**device_mod.WEEVIA_S1, "device": 0, "stall_frames": 0, **kw})


@pytest.fixture
def capture(monkeypatch):
    import cv2
    made = []

    def use(cap):
        def factory(_device, _api):
            made.append(cap)
            return cap
        monkeypatch.setattr(cv2, "VideoCapture", factory)
        return made
    return use


def test_open_failure_keeps_its_first_line_and_says_what_to_check(capture):
    capture(Cap(opened=False))
    with pytest.raises(DeviceError) as e:
        Device(weevia()).open()
    first, rest = str(e.value).split("\n", 1)
    assert first == OPEN_FIRST_LINE
    assert rest == ("Check the USB cable and the device you passed, and close any other program that may have the "
                    "camera open. On Linux, your user also needs read and write access to the camera's /dev/videoN: "
                    "see the README, 'Linux permissions'. " + doctor.LIST_HINT)


def test_tools_add_the_list_hint_only_when_the_error_does_not_already_have_it():
    assert doctor.with_list_hint(DeviceError("x")) == f"x\n{doctor.LIST_HINT}"
    said = doctor.with_list_hint(DeviceError(f"x\n{doctor.LIST_HINT}"))
    assert said.count(doctor.LIST_HINT) == 1


def test_not_found_keeps_its_first_words_and_says_what_to_check(monkeypatch):
    def none(*_a):
        raise devices.NoMatch("No camera matches 'WN Dual Camera'. Video devices found: []")
    monkeypatch.setattr(device_mod, "_find_weevia", none)
    with pytest.raises(DeviceError) as e:
        DeviceConfig.weevia_s1()
    first, rest = str(e.value).split("\n", 1)
    assert first == "Weevia S1 ('WN Dual Camera') not found. No camera matches 'WN Dual Camera'. Video devices found: []"
    assert rest == f"Check that the camera is plugged in. {doctor.LIST_HINT}"


def test_a_stale_extension_and_a_wrong_name_say_the_same_rebuild_step():
    assert devices.STALE_CORE.endswith(_native.REBUILD_CORE)
    assert _native.REBUILD_CORE == ("rebuild it — pip install the opticmix-vision wheel of this version, or build "
                                    "the extension again from this source")


def test_a_backend_this_opencv_lacks_says_what_to_do(monkeypatch):
    import cv2
    monkeypatch.delattr(cv2, "CAP_DSHOW")
    with pytest.raises(DeviceError) as e:
        Device(weevia()).open()
    assert str(e.value) == ("this OpenCV build has no CAP_DSHOW (backend=dshow). Install the opencv-python wheel "
                            "(pip install -U opencv-python), or pass another backend=.")


def test_mode_before_open_says_to_open_first():
    with pytest.raises(DeviceError, match=r"^no negotiated mode before open\(\): call open\(\) first$"):
        Device(weevia()).mode


def test_a_missing_recording_says_to_check_the_path(tmp_path):
    with pytest.raises(DeviceError) as e:
        DeviceConfig.recording(tmp_path / "nope.avi")
    assert str(e.value) == (f"no such recording: {tmp_path / 'nope.avi'}. Check the path: pass the video file a "
                            "Recorder wrote (its .csv and .json are beside it).")


def logged(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "opticmix_vision.device"]


def test_a_mode_other_than_the_one_asked_for_is_logged_once_per_device(capture, caplog):
    capture(Cap(width=1280, height=800))
    cam = Device(weevia())
    with caplog.at_level(logging.WARNING, logger="opticmix_vision.device"):
        cam.open()
        cam.close()
        cam.open()
        cam.close()
    assert logged(caplog) == [
        "asked for 1600x800 MJPG, the driver gave 1280x800 MJPG (backend DSHOW): read() returns frames in the mode "
        "the driver gave (Device.mode). See the README, 'The frame rate is far below 90', when the format is not "
        "MJPG."]


@pytest.mark.parametrize("cap", [Cap(), Cap(fourcc="\x16\x00\x00\x00", backend="MSMF"), Cap(backend="V4L2"),
                                 Cap(fourcc="mjpg")])
def test_the_mode_asked_for_or_a_fourcc_media_foundation_does_not_report_is_not_warned(capture, caplog, cap):
    capture(cap)
    with caplog.at_level(logging.WARNING, logger="opticmix_vision.device"):
        Device(weevia()).open().close()
    assert logged(caplog) == []


def test_a_fourcc_or_size_opencv_does_not_report_is_unknown_and_not_warned(capture, caplog):
    capture(Cap(width=0, height=0, fourcc=""))
    with caplog.at_level(logging.WARNING, logger="opticmix_vision.device"):
        Device(weevia()).open().close()
    assert logged(caplog) == []


def test_a_mjpg_mode_given_as_yuy2_through_directshow_is_logged(capture, caplog):
    capture(Cap(fourcc="YUY2"))
    with caplog.at_level(logging.WARNING, logger="opticmix_vision.device"):
        Device(weevia()).open().close()
    assert "the driver gave 1600x800 YUY2 (backend DSHOW)" in logged(caplog)[0]


def test_a_mode_other_than_asked_for_opens_fully_even_when_warnings_are_errors(capture):
    made = capture(Cap(width=640, height=480))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        cam = Device(weevia()).open()
    assert cam.is_open and cam.mode.width == 640
    cam.close()
    assert len(made) == 1


def test_on_linux_an_open_that_failed_on_a_node_the_user_cannot_open_says_so(monkeypatch, capture):
    made = capture(Cap(opened=False))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(doctor, "_node_access", lambda path: False)
    with pytest.raises(DeviceError) as e:
        Device(weevia(backend="v4l2")).open()
    assert len(made) == 1
    first, rest = str(e.value).split("\n", 1)
    assert first == ("failed to open the camera: device=0 backend=v4l2 (unplugged, wrong index, or in use by "
                     "another app?)")
    assert rest == doctor.LINUX_ACCESS.format(path="/dev/video0") + " " + doctor.LIST_HINT


@pytest.mark.parametrize("access", [True, None])
def test_on_linux_a_node_the_user_can_open_or_that_is_not_there_gets_the_usual_advice(monkeypatch, capture, access):
    capture(Cap(opened=False))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(doctor, "_node_access", lambda path: access)
    with pytest.raises(DeviceError, match="Check the USB cable"):
        Device(weevia(backend="v4l2")).open()


def test_a_node_the_user_cannot_open_never_stops_an_open_that_works(monkeypatch, capture):
    made = capture(Cap(backend="V4L2"))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(doctor, "_node_access", lambda path: False)
    Device(weevia(backend="v4l2")).open().close()
    assert len(made) == 1


def test_the_permission_advice_is_linux_only(monkeypatch, capture):
    capture(Cap(opened=False))
    monkeypatch.setattr(doctor, "_node_access", lambda path: False)
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(DeviceError, match="Check the USB cable"):
        Device(weevia()).open()
