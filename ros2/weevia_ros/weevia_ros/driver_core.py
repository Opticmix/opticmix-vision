"""우리 SDK(opticmix_vision)로 장치를 열어 SBS 를 다시 만든다. 🔴 제어 접근 0 — controls·extra_props 를 쓰지 않는다.

Linux 경로는 실험 단계다. 정지 검사는 SDK 에서 끄고(stall_frames=0) splitter 가 /diagnostics 로 알린다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import numpy as np


def capture(sdk, *, device: int, backend: str, publish: Callable[[np.ndarray, int], None],
            should_stop: Callable[[], bool], opened: Callable[[Any], None] = lambda mode: None) -> None:
    cfg = sdk.DeviceConfig(layout="sbs", lr_order="first_is_right", backend=backend, device=device,
                           width=1600, height=800, fps=90, fourcc="MJPG", to_gray=True, stall_frames=0)
    with sdk.Device(cfg) as cam:
        opened(cam.mode)
        while not should_stop():
            f = cam.read()
            publish(np.hstack((f.right, f.left)), f.host_ns)   # first_is_right 로 다시 붙인다


def next_step(exc: BaseException, frames: int) -> str:
    if isinstance(exc, ModuleNotFoundError) and (exc.name or "").split(".")[0] == "opticmix_vision":
        return ("opticmix_vision is not installed in the Python that ROS uses: install the wheel into it as this "
                "package's README says (Requirements).")
    if frames:
        return (f"The stream stopped after {frames} frames. Try re-inserting the USB cable, then launch again; if "
                "it happens again, attach this log to an issue.")
    return ("No frame came: the camera could not be opened or read. Check that it is connected. Without sudo, your "
            "user also needs read and write access to the camera's /dev/videoN: see this package's README, 'Linux "
            "permissions'. The Linux driver is experimental, and camera controls on Linux are not verified and not "
            "supported.")


class DeviceDiag:
    OK, ERROR = 0, 2

    def __init__(self, t0: float) -> None:
        self.frames = 0
        self.fps = 0.0
        self.error: str | None = None
        self.window_start = t0
        self._window_frames = 0

    def on_frame(self) -> None:
        self.frames += 1
        self._window_frames += 1

    def report(self, t: float) -> tuple[int, str, list[tuple[str, str]]]:
        dt = t - self.window_start
        self.fps = self._window_frames / dt if dt > 0 else 0.0
        self.window_start, self._window_frames = t, 0
        values = [("fps", f"{self.fps:.1f}"), ("frames", str(self.frames))]
        if self.error:
            return self.ERROR, self.error, values
        return self.OK, "streaming", values


def device_name(device: int, root: str = "/sys/class/video4linux") -> str:
    try:
        return Path(root, f"video{device}", "name").read_text(encoding="utf-8").strip()
    except OSError:
        return "name not readable"


def device_info(version: str, name: str, device: int, mode, diag: DeviceDiag) -> tuple[bool, str]:
    head = f"opticmix_vision {version}; /dev/video{device} ({name})"
    if mode is None:
        return False, f"{head}; not streaming"
    return True, (f"{head}; mode {mode.width}x{mode.height} {mode.fourcc} {mode.fps:.1f} fps ({mode.backend_name}); "
                  f"measured {diag.fps:.1f} fps; {diag.frames} frames")
