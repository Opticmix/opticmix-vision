from __future__ import annotations

import logging
import threading
import time

import numpy as np
import pytest

from opticmix_vision import device as device_mod
from opticmix_vision.device import (
    Device, DeviceConfig, DeviceError, Health, Recovery, RecoveryEvent, RecoveryFailed,
)

H, W = 8, 16
OLD_STALL_MESSAGE = ("The left eye has sent the same image for {n} frames in a row: its stream has stopped. "
                     "Re-insert the USB cable: unplug it and plug it back in. "
                     "stall_frames=0 in DeviceConfig turns this check off.")


def live(i: int) -> np.ndarray:
    return (np.arange(H * W, dtype=np.uint8).reshape(H, W) + 10 + i % 100).astype(np.uint8)


def dark(value: int = 0) -> np.ndarray:
    return np.full((H, W), value, np.uint8)


def good(n: int, start: int = 0) -> list[np.ndarray]:
    return [np.hstack([live(start + i), live(start + i + 7)]) for i in range(n)]


def left_dark(n: int, start: int = 0) -> list[np.ndarray]:
    return [np.hstack([dark(i % 2 if i % 30 == 29 else 0), live(start + i)]) for i in range(n)]


def left_frozen(n: int) -> list[np.ndarray]:
    return [np.hstack([live(0), live(i)]) for i in range(n)]


def left_zero(n: int) -> list[np.ndarray]:
    return [np.hstack([dark(), live(i)]) for i in range(n)]


def both_dark(n: int) -> list[np.ndarray]:
    return [np.hstack([dark(i % 2), dark()]) for i in range(n)]


def flicker(n: int) -> list[np.ndarray]:
    return [np.hstack([dark() if i % 2 else live(i), live(i + 3)]) for i in range(n)]


class FakeCam:
    def __init__(self, frames: list[np.ndarray] | None, forced: dict[int, float] | None = None) -> None:
        import cv2
        self.frames = list(frames or [])
        self.opened = frames is not None
        self.props = {cv2.CAP_PROP_FRAME_WIDTH: 0, cv2.CAP_PROP_FRAME_HEIGHT: 0, cv2.CAP_PROP_FPS: 0,
                      cv2.CAP_PROP_FOURCC: 0}
        self.forced = dict(forced or {})
        self.released = False

    def isOpened(self) -> bool:
        return self.opened

    def get(self, pid: int) -> float:
        return float(self.forced.get(pid, self.props.get(pid, 0.0)))

    def set(self, pid: int, value: float) -> bool:
        self.props[pid] = value
        return True

    def read(self):
        if not self.frames:
            return False, None
        return True, self.frames.pop(0)

    def release(self) -> None:
        self.released = True

    def getBackendName(self) -> str:
        return "DSHOW"


@pytest.fixture
def opens(monkeypatch):
    import cv2
    plan: list[list[np.ndarray] | None] = []
    made: list[FakeCam] = []

    def factory(_device, _api):
        spec = plan.pop(0) if plan else None
        cam = FakeCam(*spec) if isinstance(spec, tuple) else FakeCam(spec)
        cam.device = _device
        made.append(cam)
        return cam
    monkeypatch.setattr(cv2, "VideoCapture", factory)
    monkeypatch.setattr(device_mod.time, "sleep", lambda s: None)
    return plan, made


def cfg(**kw) -> DeviceConfig:
    return DeviceConfig(layout="sbs", lr_order="first_is_left", device=0, backend="dshow", **kw)


def fast(**kw) -> Recovery:
    return Recovery(**{"hold_s": 0.0, "first_wait_s": 0.0, "max_wait_s": 0.0, "settle_frames": 1, **kw})


def kinds(cam: Device) -> list[str]:
    return [e.kind for e in cam.recovery_events]


def one_second_apart(monkeypatch) -> None:
    clock = iter(range(10**9, 10**13, 10**9))
    monkeypatch.setattr(device_mod.time, "perf_counter_ns", lambda: next(clock))


def is_dark(eye: np.ndarray) -> bool:
    return int(eye.max()) <= 1


def test_recovery_is_off_by_default():
    assert DeviceConfig(layout="sbs", lr_order="first_is_left").recovery is None
    assert DeviceConfig.weevia_s1(device=0).recovery is None


def test_without_a_policy_a_dark_eye_still_comes_through_and_health_names_it(opens):
    plan, _ = opens
    plan.append(good(2) + left_dark(3))
    with Device(cfg()) as cam:
        assert cam.health().problems == ()
        frames = [cam.read() for _ in range(5)]
        assert [is_dark(f.left) for f in frames] == [False, False, True, True, True]
        h = cam.health()
        assert isinstance(h, Health)
        assert h.problems == ("left_dark", "left_repeated") and not h.ok
        assert h.dark_run == (3, 0) and h.dark_frames == (3, 0)
        assert h.recovery == {"detected": 0, "withheld_frames": 0, "reopens": 0, "recovered": 0, "failed": 0}
        assert cam.recovery_events == []


def test_without_a_policy_the_stall_error_keeps_its_text_and_frame(opens):
    plan, _ = opens
    plan.append(left_frozen(200))
    with Device(cfg()) as cam:
        got = 0
        with pytest.raises(DeviceError) as e:
            while True:
                cam.read()
                got += 1
    assert got == 89
    assert type(e.value) is DeviceError
    assert str(e.value) == OLD_STALL_MESSAGE.format(n=90)


def test_health_names_both_dark_and_repeated_eyes(opens):
    plan, _ = opens
    both = np.hstack([dark(), dark()])
    plan.append([both, both.copy()] + left_frozen(2))
    with Device(cfg()) as cam:
        cam.read()
        assert cam.health().problems == ("both_dark",)
        cam.read()
        assert cam.health().problems == ("both_dark", "left_repeated", "right_repeated")
        cam.read()
        cam.read()
        assert cam.health().problems == ("left_repeated",)
        assert cam.health().identical_run == (1, 0)


def test_identical_run_is_none_when_the_stall_check_is_off(opens):
    plan, _ = opens
    plan.append(good(2))
    with Device(cfg(stall_frames=0)) as cam:
        cam.read()
        cam.read()
        assert cam.health().identical_run is None
        assert cam.health().problems == ()


def test_slow_is_named_once_the_rate_window_is_full(opens, monkeypatch):
    plan, _ = opens
    plan.append(good(40))
    clock = iter(range(10**9, 10**12, 10**9))
    monkeypatch.setattr(device_mod.time, "perf_counter_ns", lambda: next(clock))
    with Device(cfg(fps=90.0)) as cam:
        for _ in range(30):
            cam.read()
        assert "slow" not in cam.health().problems
        cam.read()
        h = cam.health()
        assert h.problems == ("slow",)
        assert h.expected_fps == 90.0 and h.actual_fps == pytest.approx(1.0)


def test_a_dark_eye_is_withheld_and_the_stream_coming_back_is_used(opens):
    plan, made = opens
    plan.append(good(3) + left_dark(5, start=3) + good(3, start=8))
    with Device(cfg(recovery=fast(hold_s=60.0))) as cam:
        first = [cam.read() for _ in range(3)]
        back = cam.read()
    assert not any(is_dark(f.left) for f in first + [back])
    assert back.index == 8
    assert len(made) == 1
    assert kinds(cam) == ["detected", "recovered_in_stream"]
    assert cam.health().recovery == {"detected": 1, "withheld_frames": 5, "reopens": 0, "recovered": 1, "failed": 0}


def test_recovered_is_only_reported_after_settle_frames_live_frames_in_a_row(opens):
    plan, _ = opens
    plan.append(left_dark(2) + good(5, start=2))
    with Device(cfg(recovery=fast(hold_s=60.0, settle_frames=3))) as cam:
        cam.read()
        assert cam.recovering and kinds(cam) == ["detected"]
        cam.read()
        assert cam.recovering
        cam.read()
        assert not cam.recovering and kinds(cam) == ["detected", "recovered_in_stream"]


def test_dark_from_the_kth_open_for_m_opens_then_recovered_by_reopening(opens):
    plan, made = opens
    plan.extend([good(2) + left_dark(10), left_dark(10), left_dark(10), good(5)])
    with Device(cfg(recovery=fast(max_reopens=3))) as cam:
        frames = [cam.read() for _ in range(3)]
    assert not any(is_dark(f.left) for f in frames)
    assert len(made) == 4 and all(c.released for c in made)
    assert kinds(cam) == ["detected", "reopen", "reopen", "reopen", "recovered"]
    assert [e.attempt for e in cam.recovery_events if e.kind == "reopen"] == [1, 2, 3]
    assert cam.health().recovery == {"detected": 1, "withheld_frames": 3, "reopens": 3, "recovered": 1, "failed": 0}


def test_never_recovering_raises_a_device_error_with_the_history_and_what_to_do(opens):
    plan, made = opens
    plan.extend([left_dark(10) for _ in range(5)])
    cam = Device(cfg(recovery=fast(max_reopens=2))).open()
    with pytest.raises(RecoveryFailed) as e:
        cam.read()
    assert isinstance(e.value, DeviceError)
    lines = str(e.value).splitlines()
    assert lines[0] == "The left eye sent a dark image (every pixel 0 or 1) while the right eye did not."
    assert "reopened the camera 2 time(s)" in lines[1]
    assert "unplug the USB cable and plug it back in" in str(e.value)
    assert str(e.value).index("first check that nothing covers the left lens") < str(e.value).index("unplug")
    assert "python -m opticmix_vision.doctor --open" in str(e.value)
    assert kinds(cam)[-1] == "gave_up" and e.value.history == cam.recovery_events
    assert sum(ev.kind == "reopen" for ev in e.value.history) == 2
    assert not cam.is_open and not cam.recovering and len(made) == 3 and all(c.released for c in made)
    assert cam.health().recovery["failed"] == 1


def test_a_stall_error_gives_up_with_the_old_text_first(opens):
    plan, _ = opens
    plan.extend([left_frozen(10), left_frozen(10)])
    with pytest.raises(RecoveryFailed) as e:
        with Device(cfg(stall_frames=3, recovery=fast(max_reopens=1))) as cam:
            while True:
                cam.read()
    first = str(e.value).splitlines()[0]
    assert first == OLD_STALL_MESSAGE.format(n=3).replace(" stall_frames=0 in DeviceConfig turns this check off.", "")
    assert "stall_frames=0" not in str(e.value)


def test_a_stall_error_is_recovered_by_reopening(opens):
    plan, _ = opens
    plan.extend([left_frozen(10), good(3)])
    with Device(cfg(stall_frames=3, recovery=fast())) as cam:
        frames = [cam.read() for _ in range(3)]
    assert [f.index for f in frames] == [0, 1, 2]
    assert kinds(cam) == ["detected", "reopen", "recovered"]


def test_an_all_zero_eye_waits_out_hold_s_in_the_same_stream_despite_the_stall_error(opens):
    plan, made = opens
    plan.append(left_zero(6) + good(2, start=6))
    with Device(cfg(stall_frames=3, recovery=fast(hold_s=60.0))) as cam:
        f = cam.read()
    assert not is_dark(f.left) and len(made) == 1
    assert kinds(cam) == ["detected", "recovered_in_stream"]
    assert cam.health().recovery["withheld_frames"] == 6


def test_a_disconnect_during_recovery_counts_as_one_attempt(opens):
    plan, made = opens
    plan.extend([left_dark(5), None, good(2)])
    with Device(cfg(recovery=fast(max_reopens=3))) as cam:
        f = cam.read()
    assert not is_dark(f.left)
    assert kinds(cam) == ["detected", "reopen", "reopen_failed", "reopen", "recovered"]
    assert len(made) == 3


def test_a_failed_read_is_recovered_by_reopening(opens):
    plan, _ = opens
    plan.extend([good(2), good(2, start=50)])
    with Device(cfg(recovery=fast())) as cam:
        frames = [cam.read() for _ in range(3)]
    assert kinds(cam) == ["detected", "reopen", "recovered"]
    assert "read failed" in cam.recovery_events[0].detail
    assert np.array_equal(frames[2].left, live(50))


def test_waits_double_up_to_the_cap(opens, monkeypatch):
    plan, _ = opens
    plan.extend([left_dark(3) for _ in range(5)])
    waits: list[float] = []
    monkeypatch.setattr(Device, "_pause", lambda self, s: waits.append(s))
    with pytest.raises(RecoveryFailed):
        Device(cfg(recovery=Recovery(hold_s=0.0, max_reopens=4, first_wait_s=1.0, max_wait_s=3.0))).open().read()
    assert waits == [1.0, 2.0, 3.0, 3.0]


def test_both_eyes_dark_at_normal_rate_is_not_a_fault(opens):
    plan, _ = opens
    plan.append(both_dark(6))
    with Device(cfg(fps=90.0, recovery=fast(max_reopens=0))) as cam:
        frames = [cam.read() for _ in range(5)]
    assert len(frames) == 5 and cam.recovery_events == [] and not cam.recovering
    assert [f.index for f in frames] == [1, 2, 3, 4, 5]


def test_both_eyes_dark_and_slow_is_a_fault(opens, monkeypatch):
    plan, _ = opens
    plan.append(both_dark(5))
    one_second_apart(monkeypatch)
    cam = Device(cfg(fps=90.0, recovery=fast(max_reopens=0))).open()
    with pytest.raises(RecoveryFailed) as e:
        cam.read()
    assert str(e.value).splitlines()[0] == (
        "Both eyes sent a dark image (every pixel 0 or 1) at 1.0 frames/s, below half the negotiated 90.0.")


def test_one_frame_a_second_both_dark_after_every_reopen_returns_no_frame(opens, monkeypatch):
    plan, made = opens
    plan.extend([both_dark(6) for _ in range(5)])
    one_second_apart(monkeypatch)
    cam = Device(cfg(fps=90.0, recovery=fast(max_reopens=2))).open()
    with pytest.raises(RecoveryFailed):
        cam.read()
    assert len(made) == 3
    r = cam.health().recovery
    assert (r["reopens"], r["recovered"], r["failed"]) == (2, 0, 1)


def test_both_eyes_dark_during_a_one_eye_incident_is_withheld(opens):
    plan, _ = opens
    plan.append(left_dark(2) + both_dark(2) + good(1, start=4))
    with Device(cfg(fps=90.0, recovery=fast(hold_s=60.0))) as cam:
        f = cam.read()
    assert f.index == 4 and not is_dark(f.left) and not is_dark(f.right)
    assert cam.health().recovery["withheld_frames"] == 4


def test_a_flickering_eye_cannot_reset_the_reopen_count(opens):
    plan, made = opens
    plan.extend([flicker(40) for _ in range(5)])
    cam = Device(cfg(recovery=fast(max_reopens=2, settle_frames=5))).open()
    returned = []
    with pytest.raises(RecoveryFailed):
        for _ in range(100):
            returned.append(cam.read())
    assert not any(is_dark(f.left) for f in returned)
    assert len(made) == 3
    assert cam.health().recovery == {"detected": 1, "withheld_frames": 3, "reopens": 2, "recovered": 0, "failed": 1}


def test_one_good_frame_after_each_reopen_does_not_reopen_forever(opens):
    plan, made = opens
    plan.extend([good(1) + left_dark(10) for _ in range(6)])
    cam = Device(cfg(recovery=fast(max_reopens=2, settle_frames=5))).open()
    with pytest.raises(RecoveryFailed):
        for _ in range(100):
            cam.read()
    assert len(made) == 3


def test_settling_ends_the_incident_so_a_later_fault_may_reopen_again(opens):
    plan, made = opens
    plan.extend([left_dark(2), good(3) + left_dark(2), good(3, start=20)])
    with Device(cfg(recovery=fast(max_reopens=1, settle_frames=3, window_s=0.0))) as cam:
        for _ in range(4):
            cam.read()
    assert kinds(cam) == ["detected", "reopen", "recovered", "detected", "reopen"]
    assert len(made) == 3


def test_a_reopen_in_another_mode_is_a_failed_attempt(opens):
    import cv2
    plan, made = opens
    plan.extend([left_dark(3), (good(3), {cv2.CAP_PROP_FPS: 9.3}), good(3, start=10)])
    with Device(cfg(width=32, height=8, fps=90.0, fourcc="MJPG", recovery=fast(max_reopens=3))) as cam:
        f = cam.read()
        assert cam.mode.fps == 90.0
    assert np.array_equal(f.left, live(10))
    assert kinds(cam) == ["detected", "reopen", "reopen_failed", "reopen", "recovered"]
    failed = cam.recovery_events[2].detail
    assert "9.3" in failed and "90" in failed
    assert made[1].released


def test_closing_from_on_event_stops_recovery_without_reopening(opens):
    plan, made = opens
    plan.extend([left_dark(3), good(3)])
    box: list[Device] = []
    cam = Device(cfg(recovery=fast(on_event=lambda ev: box[0].close() if ev.kind == "detected" else None)))
    box.append(cam)
    cam.open()
    with pytest.raises(DeviceError, match="closed") as e:
        cam.read()
    assert not isinstance(e.value, RecoveryFailed)
    assert "open()" in str(e.value)
    assert not cam.is_open and not cam.recovering
    assert kinds(cam) == ["detected"] and len(made) == 1


def test_closing_at_the_reopen_event_does_not_open_the_camera(opens):
    plan, made = opens
    plan.extend([left_dark(3), good(3)])
    box: list[Device] = []
    cam = Device(cfg(recovery=fast(on_event=lambda ev: box[0].close() if ev.kind == "reopen" else None)))
    box.append(cam)
    cam.open()
    with pytest.raises(DeviceError, match="closed"):
        cam.read()
    assert not cam.is_open and len(made) == 1


def test_read_before_open_is_the_old_error_and_opens_nothing(opens):
    _, made = opens
    cam = Device(cfg(recovery=fast()))
    with pytest.raises(DeviceError, match=r"call open\(\) first") as e:
        cam.read()
    assert type(e.value) is DeviceError and made == [] and cam.recovery_events == []


def test_an_on_event_that_raises_does_not_break_recovery(opens, caplog):
    plan, _ = opens
    plan.extend([left_dark(2), good(2)])

    def boom(ev):
        raise RuntimeError(f"callback failed on {ev.kind}")
    with caplog.at_level(logging.ERROR, logger="opticmix_vision.device"):
        with Device(cfg(recovery=fast(on_event=boom))) as cam:
            f = cam.read()
    assert not is_dark(f.left)
    assert kinds(cam) == ["detected", "reopen", "recovered"]
    assert cam.health().recovery["recovered"] == 1
    assert sum("on_event" in r.getMessage() for r in caplog.records) == 3


def test_an_on_event_that_raises_on_gave_up_still_gives_recovery_failed(opens):
    plan, _ = opens
    plan.extend([left_dark(2), left_dark(2)])

    def boom(ev):
        raise RuntimeError("callback failed")
    with pytest.raises(RecoveryFailed):
        Device(cfg(recovery=fast(max_reopens=1, on_event=boom))).open().read()


def test_recovering_is_true_inside_on_event(opens):
    plan, _ = opens
    plan.extend([left_dark(2), good(2)])
    seen: list[bool] = []
    box: list[Device] = []
    with Device(cfg(recovery=fast(on_event=lambda ev: seen.append(box[0].recovering)))) as cam:
        box.append(cam)
        assert not cam.recovering
        cam.read()
    assert seen == [True, True, False]


def test_on_event_and_the_log_explain_each_step(opens, caplog):
    plan, _ = opens
    plan.extend([left_dark(2), good(1)])
    seen: list[RecoveryEvent] = []
    with caplog.at_level(logging.WARNING, logger="opticmix_vision.device"):
        with Device(cfg(recovery=fast(on_event=seen.append))) as cam:
            cam.read()
    assert [e.kind for e in seen] == ["detected", "reopen", "recovered"]
    assert seen == cam.recovery_events
    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 3 and all(m.startswith("DeviceConfig.recovery") for m in messages)
    assert "Nothing to do" in messages[0] and "Nothing to do" in messages[1]
    assert "doctor --open" in messages[2]


def test_a_policy_accepts_only_extra_props_that_are_not_camera_writes():
    for name in ("CAP_PROP_GAIN", "CAP_PROP_ZOOM", "CAP_PROP_FOCUS", "CAP_PROP_AUTOFOCUS", "CAP_PROP_PAN"):
        with pytest.raises(ValueError, match=name) as e:
            cfg(extra_props={name: 1}, recovery=Recovery())
        assert "Device.controls" in str(e.value)
    for name in ("CAP_PROP_CONVERT_RGB", "CAP_PROP_BUFFERSIZE"):
        assert cfg(extra_props={name: 0}, recovery=Recovery()).recovery == Recovery()
    assert cfg(extra_props={"CAP_PROP_GAIN": 5}).recovery is None


@pytest.mark.parametrize("bad", [dict(hold_s=-1), dict(max_reopens=-1), dict(first_wait_s=-1),
                                 dict(max_wait_s=-0.5), dict(hold_s=float("inf")), dict(max_wait_s=float("inf")),
                                 dict(first_wait_s=float("nan")), dict(settle_frames=0)])
def test_recovery_refuses_values_it_cannot_use_and_says_which(bad):
    name = next(iter(bad))
    with pytest.raises(ValueError, match=f"Recovery.{name}") as e:
        Recovery(**bad)
    assert "Recovery()" in str(e.value)


def test_the_package_exports_the_recovery_names():
    import opticmix_vision
    for name in ("Recovery", "RecoveryEvent", "RecoveryFailed", "Health"):
        assert getattr(opticmix_vision, name) is getattr(device_mod, name)
        assert name in opticmix_vision.__all__


def test_a_recording_plays_as_without_recovery(tmp_path):
    from opticmix_vision.synthetic import SyntheticStereoSource
    from opticmix_vision.recording import Recorder
    path = tmp_path / "r.avi"
    with SyntheticStereoSource() as src, Recorder(path, src) as rec:
        for _ in range(3):
            rec.write(src.read())
    with Device(DeviceConfig.recording(path, recovery=fast())) as cam:
        for _ in range(3):
            cam.read()
        with pytest.raises(device_mod.EndOfRecording):
            cam.read()
    assert cam.recovery_events == []


def test_a_flickering_eye_inside_hold_s_never_counts_as_recovered(opens):
    plan, _ = opens
    plan.append(flicker(40))
    with Device(cfg(recovery=fast(hold_s=60.0, settle_frames=5))) as cam:
        frames = [cam.read() for _ in range(15)]
        assert cam.recovering
    assert not any(is_dark(f.left) for f in frames)
    assert "recovered" not in kinds(cam) and "recovered_in_stream" not in kinds(cam)


def test_faults_that_settle_in_between_still_reach_the_reopen_cap_within_window_s(opens):
    plan, made = opens
    plan.extend([good(5) + left_zero(3)] + [good(100) + left_zero(3)] * 40)
    cam = Device(cfg(recovery=fast(max_reopens=3, settle_frames=90, window_s=600.0))).open()
    with pytest.raises(RecoveryFailed) as e:
        for _ in range(3000):
            cam.read()
    assert cam.health().recovery["reopens"] == 3 and len(made) == 4
    assert "within 600 s" in str(e.value).splitlines()[1]


def test_window_s_zero_counts_reopens_per_incident_only(opens):
    plan, made = opens
    plan.extend([good(5) + left_zero(3)] + [good(100) + left_zero(3)] * 6 + [good(500)])
    with Device(cfg(recovery=fast(max_reopens=1, settle_frames=90, window_s=0.0))) as cam:
        for _ in range(700):
            cam.read()
    assert cam.health().recovery["failed"] == 0 and cam.health().recovery["reopens"] == 7


def test_close_while_the_reopen_is_opening_leaves_the_camera_closed(opens, monkeypatch):
    import cv2
    _, made = opens
    box: list[Device] = []

    def factory(_d, _a):
        if len(made) == 1:
            box[0].close()
        cam = FakeCam(good(50) if made else left_zero(5))
        made.append(cam)
        return cam
    monkeypatch.setattr(cv2, "VideoCapture", factory)
    cam = Device(cfg(recovery=fast()))
    box.append(cam)
    cam.open()
    with pytest.raises(DeviceError, match="closed"):
        cam.read()
    assert not cam.is_open and len(made) == 2 and all(m.released for m in made)
    assert len(made[1].frames) == 50


def test_close_from_another_thread_ends_the_wait_before_a_reopen(opens):
    plan, made = opens
    plan.extend([left_dark(3), good(3)])
    cam = Device(cfg(recovery=fast(first_wait_s=30.0, max_wait_s=30.0))).open()
    threading.Timer(0.2, cam.close).start()
    t0 = time.monotonic()
    with pytest.raises(DeviceError, match="closed"):
        cam.read()
    assert time.monotonic() - t0 < 5.0
    assert not cam.is_open and len(made) == 1


def test_a_stall_incident_logs_what_happened_without_telling_to_wait_and_reinsert(opens, caplog):
    plan, _ = opens
    plan.extend([left_frozen(10), good(5)])
    with caplog.at_level(logging.WARNING, logger="opticmix_vision.device"):
        with Device(cfg(stall_frames=3, recovery=fast())) as cam:
            for _ in range(3):
                cam.read()
    detected = caplog.records[0].getMessage()
    assert "same image" in detected and "3 frames in a row" in detected
    assert "stopped" not in detected and "Re-insert" not in detected
    assert cam.recovery_events[0].detail == "The left eye sent the same image for 3 frames in a row."


def test_a_failed_read_says_the_camera_is_reopened_now(opens, caplog):
    plan, _ = opens
    plan.extend([good(2), good(2, start=50)])
    with caplog.at_level(logging.WARNING, logger="opticmix_vision.device"):
        with Device(cfg(recovery=fast(hold_s=5.0))) as cam:
            for _ in range(3):
                cam.read()
    detected = caplog.records[0].getMessage()
    assert "held back" not in detected and "Reopening the camera now" in detected


def test_errors_raised_by_read_keep_their_type_and_text(opens):
    plan, _ = opens
    plan.extend([left_frozen(5), good(1)])
    with Device(cfg(stall_frames=3)) as cam:
        cam.read()
        cam.read()
        with pytest.raises(DeviceError) as stall:
            cam.read()
    assert str(stall.value) == OLD_STALL_MESSAGE.format(n=3)
    with Device(cfg()) as cam:
        cam.read()
        with pytest.raises(DeviceError, match=r"^frame read failed \(timeout or camera unplugged\)$"):
            cam.read()


@pytest.mark.parametrize("bad", [dict(max_reopens=float("inf")), dict(max_reopens=float("nan")),
                                 dict(max_reopens=2.7), dict(settle_frames=float("inf")), dict(settle_frames=2.7),
                                 dict(first_wait_s=1e300), dict(hold_s=1e9), dict(window_s=-1.0),
                                 dict(window_s=float("inf"))])
def test_recovery_refuses_numbers_it_cannot_use_with_a_friendly_message(bad):
    name = next(iter(bad))
    with pytest.raises(ValueError, match=f"Recovery.{name}") as e:
        Recovery(**bad)
    assert "Recovery()" in str(e.value)


def test_extra_props_changed_after_the_config_was_made_are_refused_before_opening(opens):
    _, made = opens
    c = cfg(recovery=fast())
    c.extra_props["CAP_PROP_GAIN"] = 5
    with pytest.raises(ValueError, match="CAP_PROP_GAIN"):
        Device(c).open()
    assert made == []


def test_the_closed_error_says_recovery_stopped_and_the_camera_was_released(opens):
    plan, _ = opens
    plan.extend([left_dark(3), good(3)])
    box: list[Device] = []
    cam = Device(cfg(recovery=fast(on_event=lambda ev: box[0].close() if ev.kind == "detected" else None)))
    box.append(cam)
    cam.open()
    with pytest.raises(DeviceError, match="the camera was released"):
        cam.read()


def test_a_stall_failure_does_not_ask_to_check_the_lens(opens):
    plan, _ = opens
    plan.extend([left_frozen(10), left_frozen(10)])
    with pytest.raises(RecoveryFailed) as e:
        with Device(cfg(stall_frames=3, recovery=fast(max_reopens=1))) as cam:
            while True:
                cam.read()
    assert "covers" not in str(e.value) and "What to do: unplug the USB cable" in str(e.value)


def test_giving_up_on_a_dark_eye_logs_the_lens_check_first(opens, caplog):
    plan, _ = opens
    plan.extend([left_dark(5), left_dark(5)])
    with caplog.at_level(logging.WARNING, logger="opticmix_vision.device"):
        with pytest.raises(RecoveryFailed):
            Device(cfg(recovery=fast(max_reopens=1))).open().read()
    gave_up = caplog.records[-1].getMessage()
    assert "gave up" in gave_up and "first check that nothing covers the left lens" in gave_up


def test_hold_s_1_and_max_reopens_0_raise_after_about_one_second(opens, monkeypatch):
    plan, made = opens
    plan.append(left_dark(400))
    clock = iter(i * 0.01 for i in range(10**6))
    monkeypatch.setattr(device_mod.time, "monotonic", lambda: next(clock))
    cam = Device(cfg(recovery=Recovery(hold_s=1.0, max_reopens=0))).open()
    with pytest.raises(RecoveryFailed):
        cam.read()
    assert 50 <= cam.health().recovery["withheld_frames"] <= 150 and len(made) == 1


def _found_by_name(monkeypatch, answers):
    from types import SimpleNamespace
    from opticmix_vision import devices
    asked: list[str | None] = []

    def answer(usb_location):
        asked.append(usb_location)
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(devices, "resolve_by_name",
                        lambda name, *, usb_location=None, backend="dshow", _raw=None:
                        SimpleNamespace(index=answer(usb_location)))
    monkeypatch.setattr(devices, "find_v4l2_node",
                        lambda name, *, usb_location=None, _sysfs=None: f"/dev/video{answer(usb_location)}")
    return asked


def _opened_as(device, index):
    return device in (index, f"/dev/video{index}")


def test_a_camera_found_by_name_is_found_again_on_each_reopen(opens, monkeypatch):
    from opticmix_vision import devices
    plan, made = opens
    plan.extend([left_dark(5), good(5)])
    asked = _found_by_name(monkeypatch, [0, devices.MultipleMatches("2 devices match 'WN Dual Camera'"), 2])
    with Device(DeviceConfig.weevia_s1(backend="dshow", recovery=fast(max_reopens=3))) as cam:
        cam.read()
        assert _opened_as(cam.config.device, 2)
    assert kinds(cam) == ["detected", "reopen", "reopen_failed", "reopen", "recovered"]
    failed = cam.recovery_events[2].detail
    assert "usb_location=" in failed and "did not open" in failed
    assert len(made) == 2 and _opened_as(made[1].device, 2)
    assert asked == [None, None, None]


def test_the_usb_location_is_used_again_on_each_reopen_and_kept_by_replace(opens, monkeypatch):
    plan, made = opens
    plan.extend([left_dark(5), good(5)])
    asked = _found_by_name(monkeypatch, [4, 4])
    c = DeviceConfig.weevia_s1(backend="dshow", usb_location="1-4.2").replace(recovery=fast())
    with Device(c) as cam:
        cam.read()
    assert asked == ["1-4.2", "1-4.2"] and _opened_as(made[1].device, 4)


def test_a_camera_given_by_index_is_reopened_by_the_same_index(opens, monkeypatch):
    plan, made = opens
    plan.extend([left_dark(5), good(5)])
    asked = _found_by_name(monkeypatch, [])
    with Device(DeviceConfig.weevia_s1(device=3, backend="dshow", recovery=fast())) as cam:
        cam.read()
    assert asked == [] and [m.device for m in made] == [3, 3]


def test_close_then_open_from_on_event_keeps_the_camera_the_user_opened(opens):
    plan, made = opens
    plan.extend([left_zero(5), good(50), good(50)])
    box: list[Device] = []

    def restart(ev):
        if ev.kind == "reopen" and len(made) == 1:
            box[0].close()
            box[0].open()
    cam = Device(cfg(recovery=fast(on_event=restart)))
    box.append(cam)
    cam.open()
    with pytest.raises(DeviceError, match="closed"):
        cam.read()
    assert cam.is_open and len(made) == 2 and made[0].released and not made[1].released
    assert not is_dark(cam.read().left)


class OpensSlowly(FakeCam):
    def __init__(self, frames) -> None:
        super().__init__(frames)
        self.in_open, self.go_on = threading.Event(), threading.Event()
        self.setting = False
        self.released_while_opening = False

    def set(self, pid, value):
        import cv2
        if pid == cv2.CAP_PROP_FPS:
            self.setting = True
            self.in_open.set()
            self.go_on.wait(5.0)
            self.setting = False
        return super().set(pid, value)

    def release(self) -> None:
        self.released_while_opening |= self.setting
        super().release()


def with_fps(**kw) -> DeviceConfig:
    return DeviceConfig(layout="sbs", lr_order="first_is_left", device=0, backend="dshow", fps=90, **kw)


def test_close_from_another_thread_waits_for_an_open_under_way(opens, monkeypatch):
    import cv2
    slow = OpensSlowly(good(5))
    monkeypatch.setattr(cv2, "VideoCapture", lambda _d, _a: slow)
    cam = Device(with_fps())
    a = threading.Thread(target=cam.open)
    a.start()
    assert slow.in_open.wait(5.0)
    b = threading.Thread(target=cam.close)
    b.start()
    b.join(0.3)
    slow.go_on.set()
    a.join(5.0)
    b.join(5.0)
    assert slow.released and not slow.released_while_opening and not cam.is_open


def test_close_and_open_from_another_thread_while_a_reopen_is_opening(opens, monkeypatch):
    import cv2
    _, made = opens
    slow = OpensSlowly(good(50))
    in_open, go_on = slow.in_open, slow.go_on

    def factory(_d, _a):
        cam = (FakeCam(left_zero(5)), slow, FakeCam(good(50)))[len(made)]
        made.append(cam)
        return cam
    monkeypatch.setattr(cv2, "VideoCapture", factory)
    cam = Device(with_fps(recovery=fast())).open()
    errors: list[BaseException] = []

    def reader():
        try:
            cam.read()
        except BaseException as exc:
            errors.append(exc)
    r = threading.Thread(target=reader)
    r.start()
    assert in_open.wait(5.0)
    u = threading.Thread(target=lambda: (cam.close(), cam.open()))
    u.start()
    u.join(0.3)
    go_on.set()
    r.join(5.0)
    u.join(5.0)
    assert len(errors) == 1 and type(errors[0]) is DeviceError and "closed" in str(errors[0])
    assert len(made) == 3 and made[1].released and not made[2].released and not slow.released_while_opening
    assert cam.is_open and not is_dark(cam.read().left)


def test_close_while_the_reopen_sets_extra_props_gives_the_closed_error(opens, monkeypatch):
    import cv2
    _, made = opens
    box: list[Device] = []

    class ClosesInOpen(FakeCam):
        def set(self, pid, value):
            if pid == cv2.CAP_PROP_FRAME_WIDTH:
                box[0].close()
            return super().set(pid, value)

    def factory(_d, _a):
        cam = ClosesInOpen(good(50)) if made else FakeCam(left_zero(5))
        made.append(cam)
        return cam
    monkeypatch.setattr(cv2, "VideoCapture", factory)
    cam = Device(DeviceConfig(layout="sbs", lr_order="first_is_left", device=0, backend="dshow", width=2 * W,
                              extra_props={"CAP_PROP_BUFFERSIZE": 1}, recovery=fast()))
    box.append(cam)
    cam.open()
    with pytest.raises(DeviceError, match="closed"):
        cam.read()
    assert not cam.is_open and len(made) == 2 and all(m.released for m in made)


def _faults_every(monkeypatch, opens, good_frames: int, cycles: int):
    plan, made = opens
    now = [0.0]
    step = 0.1

    class Ticking(FakeCam):
        def read(self):
            now[0] += step
            return super().read()
    import cv2
    monkeypatch.setattr(cv2, "VideoCapture", lambda _d, _a: made.append(Ticking(good(good_frames) + left_zero(60)))
                        or made[-1])
    monkeypatch.setattr(device_mod.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(Device, "_pause", lambda self, s: now.__setitem__(0, now[0] + s))
    cam = Device(cfg(recovery=Recovery())).open()
    raised = None
    try:
        while cam.health().recovery["reopens"] < cycles:
            cam.read()
    except RecoveryFailed as exc:
        raised = exc
    return cam, raised


def test_with_the_defaults_faults_15_s_apart_reach_recovery_failed(opens, monkeypatch):
    cam, raised = _faults_every(monkeypatch, opens, good_frames=90, cycles=10)
    assert raised is not None and cam.health().recovery["reopens"] == 3


def test_with_the_defaults_faults_25_s_apart_are_recovered_every_time(opens, monkeypatch):
    cam, raised = _faults_every(monkeypatch, opens, good_frames=190, cycles=10)
    assert raised is None and cam.health().recovery["reopens"] == 10 and cam.health().recovery["failed"] == 0


def test_every_tenth_reopen_logs_once_more_that_it_keeps_happening_and_what_to_do(opens, monkeypatch, caplog):
    with caplog.at_level(logging.WARNING, logger="opticmix_vision.device"):
        cam, raised = _faults_every(monkeypatch, opens, good_frames=190, cycles=20)
    assert raised is None
    notes = [r.getMessage() for r in caplog.records if "reopened the camera" in r.getMessage()]
    assert len(notes) == 2 and "10 times" in notes[0] and "20 times" in notes[1]
    assert all("What to do" in n and "window_s" in n and "health()" in n for n in notes)
