from __future__ import annotations

import argparse
import socket
import struct
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from opticmix_vision import Device, DeviceConfig, DeviceError  # noqa: E402
from opticmix_vision.doctor import with_list_hint  # noqa: E402

DESCRIPTION = """stream_frames - send both eyes over TCP from the computer the camera is on, and receive them on
another.

Usage:
  python examples/stream_frames.py --serve                          # the Weevia S1, on 127.0.0.1:7300
  python examples/stream_frames.py --serve --host 0.0.0.0 --jpeg    # reachable from other computers, smaller
  python examples/stream_frames.py --connect 192.168.0.10:7300 --show
  python examples/stream_frames.py --serve --synthetic --frames 300 # no camera: generated frames
  python examples/stream_frames.py --connect 127.0.0.1:7300 --frames 100

--serve opens the camera, waits for one receiver, then sends every frame it reads until --frames have gone
(0, the default: until the receiver leaves) and exits. --connect receives until --frames have arrived or the
sender stops, then saves the last pair as received_left.png and received_right.png (--show also opens a window;
q stops). Each frame on the wire: a 28-byte header (struct "!4sQqII": b"OMXS", host_ns, index, the byte lengths
of the two images) followed by the left and the right eye, PNG (lossless) or with --jpeg JPEG (lossy).

host_ns is the sender's clock: the receiver prints the intervals between frames on that clock and on its own,
not a latency (the two computers' clocks are not compared). Frames are sent as they are read, one at a time: a
slow network or receiver slows the sender's reading too; what happens to the frames not read meanwhile has not
been measured (Device.estimated_missed_frames estimates them).

The connection has no password and no encryption, and the default address 127.0.0.1 accepts only this computer;
--host 0.0.0.0 accepts any computer that can reach the port, so use it on a network you trust.

Run with the camera, sender and receiver on one computer: 300 frames sent and received as PNG
(one unit, Windows 11, USB 3 direct, SDK 0.0.14, 2026-12-24). Not run between two computers.

Needs: opticmix-vision.
Writes to the camera: none.
"""

HEADER = struct.Struct("!4sQqII")
MAGIC = b"OMXS"


def open_camera(synthetic: bool):
    if synthetic:
        from opticmix_vision.synthetic import SyntheticStereoSource
        return SyntheticStereoSource(realtime=True)
    return Device(DeviceConfig.weevia_s1()).open()


def recv_exact(sock: socket.socket, n: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return bytes(buf)


def serve(a) -> int:
    ext = ".jpg" if a.jpeg else ".png"
    sent = 0
    try:
        with open_camera(a.synthetic) as cam, socket.create_server((a.host, a.port)) as server:
            host, port = server.getsockname()[:2]
            print(f"negotiated: {cam.mode.to_dict()}")
            print(f"listening on {host}:{port}; start the receiver with --connect {host}:{port}", flush=True)
            conn, peer = server.accept()
            print(f"sending to {peer[0]}:{peer[1]}", flush=True)
            with conn:
                while a.frames == 0 or sent < a.frames:
                    f = cam.read()
                    data = []
                    for img in (f.left, f.right):
                        ok, enc = cv2.imencode(ext, img)
                        if not ok:
                            print(f"OpenCV could not encode frame {f.index} as {ext}. Try without --jpeg.",
                                  file=sys.stderr)
                            return 2
                        data.append(enc.tobytes())
                    try:
                        conn.sendall(HEADER.pack(MAGIC, f.host_ns, f.index, len(data[0]), len(data[1])) + b"".join(data))
                    except OSError:
                        print(f"the receiver closed the connection after {sent} frames")
                        return 0
                    sent += 1
    except DeviceError as exc:
        print(f"Camera error: {with_list_hint(exc)}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"Could not listen on {a.host}:{a.port}: {exc}. Another program may use the port: pick another "
              "with --port.", file=sys.stderr)
        return 2
    print(f"sent {sent} frames ({ext[1:]})")
    return 0


def receive(a) -> int:
    host, _, port = a.connect.rpartition(":")
    try:
        sock = socket.create_connection((host, int(port)), timeout=10)
    except (OSError, ValueError) as exc:
        print(f"Could not connect to {a.connect}: {exc}. Start the sender first (--serve) and check the address it "
              "prints; from another computer the sender needs --host 0.0.0.0 and an open port.", file=sys.stderr)
        return 2
    sender_ns, arrived_ns, last = [], [], None
    with sock:
        while a.frames == 0 or len(sender_ns) < a.frames:
            head = recv_exact(sock, HEADER.size)
            if head is None:
                break
            magic, host_ns, index, n_left, n_right = HEADER.unpack(head)
            if magic != MAGIC:
                print(f"{a.connect} did not send a frame header (got {magic!r}): is it stream_frames.py --serve?",
                      file=sys.stderr)
                return 2
            body = recv_exact(sock, n_left + n_right)
            if body is None:
                break
            arrived_ns.append(time.perf_counter_ns())
            sender_ns.append(host_ns)
            last = [cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_UNCHANGED)
                    for b in (body[:n_left], body[n_left:])]
            if a.show:
                cv2.imshow("stream_frames", np.hstack(last))
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
    if a.show:
        cv2.destroyAllWindows()
    if last is None:
        print("No frame arrived: the sender stopped before sending one.", file=sys.stderr)
        return 2
    for eye, img in zip(("left", "right"), last):
        cv2.imwrite(f"received_{eye}.png", img)
    print(f"received {len(sender_ns)} frames of {last[0].shape[1]}x{last[0].shape[0]} per eye; "
          f"last pair -> received_left.png, received_right.png")
    if len(sender_ns) > 1:
        print(f"mean interval ms: sender clock {np.diff(sender_ns).mean() / 1e6:.2f}, "
              f"receiver clock {np.diff(arrived_ns).mean() / 1e6:.2f}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    role = ap.add_mutually_exclusive_group(required=True)
    role.add_argument("--serve", action="store_true", help="send the camera's frames")
    role.add_argument("--connect", metavar="HOST:PORT", help="receive from a sender")
    ap.add_argument("--synthetic", action="store_true", help="--serve: generated frames instead of a camera")
    ap.add_argument("--host", default="127.0.0.1", help="--serve: address to listen on (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=7300, help="--serve: port (default 7300; 0 picks a free one)")
    ap.add_argument("--jpeg", action="store_true", help="--serve: JPEG instead of PNG")
    ap.add_argument("--frames", type=int, default=0, help="stop after this many frames (default 0: no limit)")
    ap.add_argument("--show", action="store_true", help="--connect: show the frames in a window")
    a = ap.parse_args()
    if a.frames < 0:
        ap.error("--frames takes 0 or more")
    return serve(a) if a.serve else receive(a)


if __name__ == "__main__":
    raise SystemExit(main())
