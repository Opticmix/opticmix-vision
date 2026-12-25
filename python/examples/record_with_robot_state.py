from __future__ import annotations

import argparse
import csv
import math
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from opticmix_vision import Device, DeviceConfig, DeviceError  # noqa: E402
from opticmix_vision.doctor import with_list_hint  # noqa: E402
from opticmix_vision.recording import Recorder  # noqa: E402

DESCRIPTION = """record_with_robot_state - record both eyes and your robot's state on one clock, then pair each
recorded frame with a state sample.

Usage:
  python examples/record_with_robot_state.py                         # 5 s into the new folder robot_take/
  python examples/record_with_robot_state.py --seconds 30 --state-hz 200 --out take1
  python examples/record_with_robot_state.py --pair before           # the last sample at or before each frame
  python examples/record_with_robot_state.py --synthetic             # no camera: generated frames

Two threads: the main one reads frames and records them (Recorder, as record_video.py does), the other calls
read_state() --state-hz times a second and stamps each sample with time.perf_counter_ns() right after it
returns: the clock of StereoFrame.host_ns, so frame and state times compare directly within this process.
read_state() here returns made-up joint values (sine waves); replace it with the call to your robot's driver.
A state stamped by another process, computer or clock has to be converted to this clock first.

Writes into --out, a new or empty folder:
  recording.avi, .csv, .json   the frames, as record_video.py writes them (MJPG); the CSV's frame column is
                               the frame number in the recording
  state.csv                    host_ns, joint_0 .. joint_5: every state sample
  paired.csv                   frame, host_ns, state_host_ns, offset_ms, joint_0 .. joint_5: for each recorded
                               frame, the state sample paired with it (offset_ms = state time - frame time)
--pair nearest (the default) takes the sample nearest in time, which can be later than the frame; --pair before
takes the last sample at or before it (what a controller could have known), and leaves the state cells empty
when there is none. The summary gives the median and largest |offset_ms| and the frames whose sample is further
than --max-offset-ms (default: one state period).

Run with the camera for 10 s with made-up states and --pair nearest: 888 frames (22 read late, an estimated 22
missed) and 1030 state samples (one unit, Windows 11, USB 3 direct, SDK 0.0.14, 2026-12-24). Not run with the camera:
--pair before and a real robot.

Needs: opticmix-vision.
Writes to the camera: none.
"""

JOINTS = 6
STATE_COLUMNS = [f"joint_{k}" for k in range(JOINTS)]


def read_state() -> list[float]:
    t = time.perf_counter()
    return [round(math.sin(t * (k + 1)), 6) for k in range(JOINTS)]


class StateLog(threading.Thread):
    def __init__(self, hz: float) -> None:
        super().__init__(daemon=True)
        self.period = 1.0 / hz
        self.samples: list[tuple[int, list[float]]] = []
        self.done = threading.Event()
        self.error: BaseException | None = None

    def run(self) -> None:
        due = time.perf_counter()
        try:
            while not self.done.is_set():
                values = read_state()
                self.samples.append((time.perf_counter_ns(), values))
                due += self.period
                self.done.wait(max(0.0, due - time.perf_counter()))
        except BaseException as exc:  # noqa: BLE001
            self.error = exc


def pair(frame_ns: np.ndarray, state_ns: np.ndarray, how: str) -> np.ndarray:
    after = np.searchsorted(state_ns, frame_ns, side="right")
    if how == "before":
        return after - 1
    before = np.clip(after - 1, 0, len(state_ns) - 1)
    later = np.clip(after, 0, len(state_ns) - 1)
    return np.where(np.abs(state_ns[later] - frame_ns) < np.abs(state_ns[before] - frame_ns), later, before)


def open_camera(synthetic: bool):
    if synthetic:
        from opticmix_vision.synthetic import SyntheticStereoSource
        return SyntheticStereoSource(realtime=True)
    return Device(DeviceConfig.weevia_s1()).open()


def main() -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--synthetic", action="store_true", help="generated frames instead of a camera")
    ap.add_argument("--seconds", type=float, default=5.0, help="how long to record (default 5)")
    ap.add_argument("--state-hz", type=float, default=100.0, help="state samples per second (default 100)")
    ap.add_argument("--pair", choices=("nearest", "before"), default="nearest", help="how to pick each frame's sample")
    ap.add_argument("--max-offset-ms", type=float, default=None, help="count frames paired further than this "
                    "(default: one state period)")
    ap.add_argument("--out", type=Path, default=Path("robot_take"), help="new or empty folder (default robot_take)")
    a = ap.parse_args()
    if a.seconds <= 0 or a.state_hz <= 0:
        ap.error("--seconds and --state-hz need a value above 0")
    if a.out.exists() and (not a.out.is_dir() or any(a.out.iterdir())):
        ap.error(f"--out {a.out} is not an empty folder: give a new one")
    limit_ms = a.max_offset_ms if a.max_offset_ms is not None else 1000.0 / a.state_hz
    a.out.mkdir(parents=True, exist_ok=True)

    frames: list[int] = []
    state = StateLog(a.state_hz)
    try:
        with open_camera(a.synthetic) as cam, Recorder(a.out / "recording.avi", cam) as rec:
            state.start()
            end = time.perf_counter() + a.seconds
            while time.perf_counter() < end:
                f = cam.read()
                rec.write(f)
                frames.append(int(f.host_ns))
    except DeviceError as exc:
        print(f"Camera error: {with_list_hint(exc)}", file=sys.stderr)
        return 2
    finally:
        state.done.set()
        if state.is_alive():
            state.join()
    if state.error is not None:
        print(f"read_state() failed: {state.error!r}. Fix the call to your robot's driver, then record again.",
              file=sys.stderr)
        return 2
    if not state.samples:
        print("No state sample was taken while recording. Record for longer, or raise --state-hz.", file=sys.stderr)
        return 2

    state_ns = np.array([t for t, _ in state.samples], np.int64)
    with open(a.out / "state.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["host_ns", *STATE_COLUMNS])
        w.writerows([t, *values] for t, values in state.samples)

    frame_ns = np.array(frames, np.int64)
    picks = pair(frame_ns, state_ns, a.pair)
    offsets = []
    with open(a.out / "paired.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["frame", "host_ns", "state_host_ns", "offset_ms", *STATE_COLUMNS])
        for n, (t, k) in enumerate(zip(frames, picks.tolist())):
            if k < 0:
                w.writerow([n, t, "", "", *[""] * JOINTS])
                continue
            ts, values = state.samples[k]
            offsets.append((ts - t) / 1e6)
            w.writerow([n, t, ts, f"{offsets[-1]:.3f}", *values])

    far = sum(abs(o) > limit_ms for o in offsets)
    print(f"recorded {len(frames)} frames and {len(state.samples)} state samples to {a.out}")
    if offsets:
        size = np.abs(np.array(offsets))
        print(f"pairing '{a.pair}': |offset| ms median {np.median(size):.3f}, max {size.max():.3f}; "
              f"frames paired further than {limit_ms:.3f} ms: {far}")
    print(f"frames without a state sample at or before them: {len(frames) - len(offsets)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
