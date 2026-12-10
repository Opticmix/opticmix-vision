# opticmix-vision

Python SDK for the **Weevia S1** stereo infrared camera. The camera presents
itself to the host as a standard UVC device; the SDK opens it, splits the two
eyes out of one frame, and drives the camera controls and the IR illuminator.
Reading the camera controls, with the ranges and defaults the camera reports: verified with the published 0.0.7 wheel and again with the published 0.0.11 wheel (2026-12-04), each on one Weevia S1 unit, Windows 11, one PC, two-level USB hub, two USB re-insertions, read-only. Writing the controls, and the illuminator: measured with the earlier Python implementation; through the Rust core (since 0.0.3) not counted as verified, except `reset_to_defaults()` (verified on one setup only) — what has been run with the camera (2026-12-03, one unit, Windows 11) is in `python/README.md`, Camera controls.

## Install

Windows x64, Python 3.10 or newer:

```bash
pip install opticmix-vision
```

This installs a wheel that carries a compiled extension, so nothing has to be
built. The same file is attached to the GitHub release
[v0.0.14](https://github.com/Opticmix/opticmix-vision/releases/tag/v0.0.14).
On Windows, verified on Windows 11 only. There is no wheel for macOS, and macOS
has not been run.

**Linux x86_64 — capture and reading the numeric controls' ranges and defaults supported on one verified setup (the published 0.0.9 wheel and crate); control writes not supported.** From 0.0.4 the same
`pip install opticmix-vision` installs a `manylinux2014_x86_64` wheel (glibc 2.17
or newer), so nothing is compiled; a minimal system also needs `libGL.so.1` for
OpenCV (Debian/Ubuntu: `sudo apt install libgl1 libglib2.0-0`). Supported on Linux: capture (1600x800 MJPG,
90 fps negotiated), and reading the ranges and defaults of the 10 numeric camera controls. That
is what has been verified, on one setup only: one Weevia S1 unit, Ubuntu 26.04.1 (kernel 7.0.0-44), x86_64, USB
connected directly, the published 0.0.9 wheel and crate, two USB re-insert cycles (2026-11-28). The control
values matched what the camera sent, before and while streaming. Also verified on one setup only, on 2026-12-02
(one Weevia S1 unit, Ubuntu 26.04, one PC, USB connected directly, the published 0.0.10 wheel and crate, two USB
re-insert cycles): `doctor --open`, recording and playback in Python and Rust (not the recorders of 0.0.11 and later),
the frame statistics (the camera part of that check) and 2D export; and opening the camera as a user other than root
with access from the desktop seat. Finding the camera by name (`DeviceConfig.weevia_s1()` without `device=`) ran in the same two cycles with one camera connected; refusing two cameras of the same name has not been run. Defaults of the on/off and menu controls are not
shown. Not supported on Linux: writing camera controls and the illuminator (not verified). Not verified: a second
unit, other distributions or kernels, a USB hub, ARM (e.g. Jetson). A manylinux wheel has also been installed and
tested in containers without a camera. Linux ARM64 (aarch64): from 0.0.13 a `manylinux2014_aarch64` wheel, installed and tested without a camera in emulated containers only (QEMU, Ubuntu 22.04 and 24.04); not run on an ARM computer (e.g. Jetson), and not run with the camera. See [python/README.md](python/README.md#linux).
Known issue, on Windows and on Linux: one eye sometimes stops when the stream is reopened; cause not established — see [python/README.md](python/README.md#when-something-goes-wrong).

To build from the repository instead you need a Rust toolchain, 1.88 or newer (the package has been built and tested with 1.88 and 1.99), and on
Windows the Microsoft C++ Build Tools, which Rust's default MSVC toolchain links with:

```bash
pip install "git+https://github.com/Opticmix/opticmix-vision#subdirectory=python"
```

## What is here

| Folder | What it holds |
|---|---|
| [`python/`](python/) | the `opticmix_vision` package, its tests and examples. Start with [python/README.md](python/README.md) |
| [`rust/`](rust/) | `opticmix-vision`, the Rust crate behind camera controls and device listing, `opticmix-geom`, the calibration-file checks and the rectification maps (preview, not run with the camera), and the extension that exposes them to Python as `opticmix_vision._core`. `opticmix-vision` can also be used from Rust (camera, controls, the installed calibration file) as a preview that has not yet been verified against the camera — see [its README](rust/opticmix-vision/README.md) |
| [`docker/`](docker/) | a Dockerfile: this package from PyPI on Ubuntu 22.04 or 24.04, without ROS. Preview, not run with the camera; see [python/README.md](python/README.md#docker) |
| [`ros2/`](ros2/) | weevia_ros — experimental ROS 2 package, not a supported feature; see [ros2/README.md](ros2/README.md) |

What changed between releases: [python/CHANGELOG.md](python/CHANGELOG.md). We aim to release about once a month.

## Upgrading from 0.0.2

Upgrade over 0.0.2 with `pip install --upgrade opticmix-vision`, with no
uninstall first. Every name 0.0.2 exported from the package is still there with
the same arguments; 0.0.3 only adds optional ones. `set_prop()` and `get_prop()`
behave differently in the cases listed under *Changed* of [python/CHANGELOG.md](python/CHANGELOG.md),
and the viewer dropped options that did nothing in the package (*Removed*). Installing from the
repository instead of the wheel: the package is now in `python/`, so add
`#subdirectory=python` to the URL, and the build needs a Rust toolchain, 1.88 or newer (the package has been built and tested with 1.88 and 1.99), and on
Windows the Microsoft C++ Build Tools, which Rust's default MSVC toolchain links with. New in the distribution: `THIRD_PARTY_NOTICES.txt`, the licenses of the
Rust crates compiled into the extension.

## Getting help

Open an issue at https://github.com/Opticmix/opticmix-vision/issues, or write to
contact@opticmix.kr if you cannot post publicly. We reply within 2 business days
(Korea time). What to include: [python/README.md](python/README.md#getting-help).
Questions and ideas are also welcome in GitHub Discussions:
https://github.com/Opticmix/opticmix-vision/discussions.

## License

Apache-2.0. See [LICENSE](LICENSE). The compiled extension also contains Rust
crates under MIT / Apache-2.0; their notices are in
[python/THIRD_PARTY_NOTICES.txt](python/THIRD_PARTY_NOTICES.txt).
