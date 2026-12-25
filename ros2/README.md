# Weevia S1 ROS 2 driver

**Experimental — not a supported feature.**

A ROS 2 package, `weevia_ros`, that publishes the Weevia S1 stereo infrared camera as left and right mono
image streams with per-eye `camera_info`. When you give it calibration files, the launch also runs
rectification, disparity and a point cloud with the standard `image_proc` / `stereo_image_proc` nodes.

The driver opens the camera through the `opticmix_vision` Python SDK. It does not write camera controls (exposure, gain, illuminator).

## What it publishes

Default namespace `weevia` (launch argument `namespace`) and frame names starting with `weevia` (launch argument
`camera_name`: `<camera_name>_link`, `<camera_name>_left_optical_frame`, `<camera_name>_right_optical_frame`).

| Topic | Type | Notes |
|---|---|---|
| `/weevia/sbs/image_raw` | `sensor_msgs/Image` | camera frame, both eyes side by side, `mono8` 1600×800 |
| `/weevia/left/image_raw`, `/weevia/right/image_raw` | `sensor_msgs/Image` | one eye each, `mono8` 800×800 |
| `/weevia/left/camera_info`, `/weevia/right/camera_info` | `sensor_msgs/CameraInfo` | from your calibration files; without them uncalibrated (image size only, K, R, P all zero, D empty) |
| `/weevia/left/image_raw/compressed`, `/weevia/right/image_raw/compressed` | `sensor_msgs/CompressedImage` | only with `compressed:=true` (`image_transport` `republish`, JPEG) |
| `/diagnostics` | `diagnostic_msgs/DiagnosticArray` | `eye stall` status from `sbs_splitter`: per-eye state, mean brightness, frame rate; `device` status from `weevia_driver`: frame rate and frame count |
| `/tf_static` | `tf2_msgs/TFMessage` | `weevia_link` → `weevia_left_optical_frame`; `weevia_link` → `weevia_right_optical_frame` when `baseline_m` or the calibration files are given |
| `/weevia/robot_description` | `std_msgs/String` | only with `use_urdf:=true` |

The transforms come from two `static_transform_publisher` nodes inside the namespace (`/weevia/tf_left`,
`/weevia/tf_right`), or with `use_urdf:=true` from `robot_state_publisher` (`/weevia/robot_state_publisher`) and the
model `urdf/weevia_s1.urdf.xacro` (xacro arguments `camera_name`, `baseline_m`; frames only, no visual or collision
geometry). Both give the same transforms.

Services: `/weevia/left/set_camera_info`, `/weevia/right/set_camera_info` (`sensor_msgs/SetCameraInfo`, see Making
calibration files); `/weevia/weevia_driver/get_device_info` (`std_srvs/Trigger`): the message names the
`opticmix_vision` version, `/dev/videoN` and its device name, the negotiated mode (size, format, fps, capture backend)
and the measured frame rate; `success` is false until the stream is open. No service changes camera settings.

The publishers of `sbs/image_raw` and of the left and right `image_raw` and `camera_info` accept QoS overrides by
parameter (`qos_overrides.<topic>.publisher.<policy>`, for example
`-p qos_overrides./weevia/sbs/image_raw.publisher.reliability:=best_effort`).

With both calibration files, also:

| Topic | Type | Notes |
|---|---|---|
| `/weevia/left/image_rect`, `/weevia/right/image_rect` | `sensor_msgs/Image` | rectified (`image_proc`) |
| `/weevia/disparity` | `stereo_msgs/DisparityImage` | `stereo_image_proc` |
| `/weevia/points2` | `sensor_msgs/PointCloud2` | in `weevia_left_optical_frame` |

The camera sends the right eye in the first half of the side-by-side frame (columns 0–799; measured on one
unit, 2026-09-16); `sbs_splitter` takes care of that. Optical frames follow REP 103 (x right, y down, z forward). `weevia_link` is x forward,
y left, z up, with its origin at the left eye.

## Requirements

- Linux on x86_64.
- ROS 2 with `image_proc`, `stereo_image_proc`, `image_transport`, `compressed_image_transport`,
  `diagnostic_updater`, `std_srvs`, `tf2_ros`, `robot_state_publisher`, `xacro`, `python3-opencv`, `python3-yaml` and
  colcon, for example:

  ```bash
  sudo apt install ros-$ROS_DISTRO-image-proc ros-$ROS_DISTRO-stereo-image-proc \
    ros-$ROS_DISTRO-image-transport ros-$ROS_DISTRO-compressed-image-transport \
    ros-$ROS_DISTRO-diagnostic-updater ros-$ROS_DISTRO-std-srvs ros-$ROS_DISTRO-tf2-ros \
    ros-$ROS_DISTRO-robot-state-publisher ros-$ROS_DISTRO-xacro \
    python3-opencv python3-yaml python3-pip python3-colcon-common-extensions
  ```

- The `opticmix-vision` Linux wheel from PyPI, installed into the Python that ROS uses (the system `python3`,
  not a virtual environment) without its pip dependencies, so that ROS keeps using the `numpy` and OpenCV from
  `python3-opencv`:

  ```bash
  sudo pip3 install --break-system-packages --no-deps "opticmix-vision==0.0.13"
  ```

  0.0.13 is the version the Docker images install (see Docker). With 0.0.14 in those images the SDK's own tests
  gave 2 failed and 1083 passed in each (2026-12-10, no device passed in): `examples/detect_markers.py` calls
  `cv2.aruco` functions that apt's OpenCV (4.6.0 on Jazzy, 4.5.4 on Humble) does not have.
  `--break-system-packages` is needed on Ubuntu 24.04 and newer, where pip refuses to write into the system
  Python otherwise. Our Jazzy camera run (Tested configurations) installed a candidate build of 0.0.3 this way (in a container,
  as root); SDK 0.0.12 and 0.0.13 have not been opened with the camera on Linux.
  On Ubuntu 22.04 (ROS 2 Humble) pip does not know that option: leave it out. Humble's `numpy` (1.21) is
  older than the wheel's `numpy>=1.24` requirement (the SDK's tests of 0.0.10, 0.0.12 and 0.0.13 passed with it without
  the camera, see Docker); Humble has not been run with the camera.

  On Linux the SDK supports capture, and reading the numeric controls' ranges and defaults, on one verified setup
  only (one unit, Ubuntu 26.04.1, x86_64, USB connected directly, the published 0.0.9 wheel and crate); writing camera
  controls on Linux is not verified and not supported. Known issue: one eye sometimes stops when the stream is reopened
  (see Known issues). apt's OpenCV (4.6.0 on Jazzy, 4.5.4 on Humble) is older than the wheel's `opencv-python>=4.14`;
  FFV1 recording with OpenCV before 4.14 can fail (see the SDK changelog).

Replay (see below) needs neither the camera nor `opticmix_vision`.

## Linux permissions

The driver opens the camera's `/dev/videoN` as the user running `ros2 launch`. Without `sudo`, that user needs
read and write access to it: on Ubuntu add the user to the `video` group (`sudo usermod -aG video $USER`, then
log out and back in). For systems whose udev rules do not give video devices to that group, the SDK has a rule
file for the Weevia S1 only, `linux/99-opticmix-weevia.rules` in the opticmix-vision repository (`sdk/linux/` here);
how to install it and how it was checked: the SDK README, section "Linux permissions". The SDK opening the camera
without root through the desktop seat's access is verified on one setup only (SDK README); this driver as a user other
than root is not counted in that check.

## Build

```bash
git clone https://github.com/Opticmix/opticmix-vision
mkdir -p ~/weevia_ws/src
cp -r opticmix-vision/ros2 ~/weevia_ws/src/weevia
cd ~/weevia_ws
source /opt/ros/$ROS_DISTRO/setup.bash
colcon build
source install/setup.bash
```

The package tests need no camera:

```bash
colcon test
colcon test-result --verbose
```

The last line should read `Summary: 66 tests, 0 errors, 0 failures, 0 skipped`.

## Docker

`docker/Dockerfile.jazzy` (ROS 2 Jazzy, Ubuntu 24.04) and `docker/Dockerfile.humble` (ROS 2 Humble, Ubuntu 22.04)
build this package on Docker's official `ros` images (`ros:<distro>-ros-base`), with the dependencies listed in
`package.xml` (rosdep), and install `opticmix-vision` 0.0.13 from PyPI without its pip dependencies, so that ROS keeps
the numpy and OpenCV from apt. The Humble image also installs `ros-humble-rosbag2-storage-mcap`, MCAP storage for
`ros2 bag` (the Jazzy image has it without that). apt's OpenCV (4.6.0 on Jazzy, 4.5.4 on Humble) is older than the wheel's
`opencv-python>=4.14`; FFV1 recording with OpenCV before 4.14 can fail (see the SDK changelog). Build from this folder
(`ros2/`):

```bash
docker build -f docker/Dockerfile.jazzy -t weevia-ros:jazzy .
```

Run it with the camera at `/dev/videoN` on the host:

```bash
docker run --rm -it --ipc=host --device /dev/videoN:/dev/video0 weevia-ros:jazzy
```

- The image starts `camera.launch.py`. To pass launch arguments or run something else, put the command after the
  image name, for example `weevia-ros:jazzy ros2 launch weevia_ros camera.launch.py left_camera_info:=/cal/left.yaml ...`
  with the files mounted by `-v <folder>:/cal`.
- `--device /dev/videoN:/dev/video0` passes the camera in as `/dev/video0`, the launch's default `device:=0`.
- The container runs as root. To run it as another user, add
  `--user $(id -u):$(id -g) --group-add $(getent group video | cut -d: -f3)` (the host's numeric ID of the `video` group).
- `--ipc=host`: the launch's Fast DDS profile uses a 64 MB shared-memory segment, and Docker gives a container 64 MB of
  `/dev/shm`. Without `--ipc=host`, `ros2 topic hz` in the same container logged `Failed to create segment`.
  Our Jazzy camera runs (Tested configurations) used `--ipc=host --net=host`; `--shm-size` has not been tried.

The base images are built from [osrf/docker_images](https://github.com/osrf/docker_images) (Apache-2.0); like any
image, they contain Ubuntu and ROS 2 packages under those packages' own licenses.

Without the camera (2026-12-01, Ubuntu 26.04.1 host, Docker 29.1.3, no device passed in), both images built, and in
each `colcon test` printed `Summary: 28 tests, 0 errors, 0 failures, 0 skipped`, `import opticmix_vision` worked
with apt's numpy and OpenCV (Jazzy: numpy 1.26.4, OpenCV 4.6.0; Humble: numpy 1.21.5, OpenCV 4.5.4), and the SDK's
own tests of the v0.0.10 tag passed against the installed wheel (885 passed in each; the rest skipped or, for two
tests that read the source tree, left out). Replaying generated frames (`fps:=90.0`, one run each, counted for 20 s
by a C++ subscriber), the left and right images arrived at:

| Image | without `--ipc=host` | with `--ipc=host` |
|---|---|---|
| Jazzy | 71.7 / 45.9 messages/s | 90.0 / 90.0 messages/s |
| Humble | 80.9 / 71.7 messages/s | 90.1 / 90.1 messages/s |

On Humble, the generated message code checks an image's data byte by byte unless it is an `array.array` (about 100 ms
for one side-by-side frame); the nodes pass an `array.array`. Before that change the Humble replay reached about
8 messages/s.

The images above installed SDK 0.0.10. With SDK 0.0.12 (2026-12-06, WSL 2 Ubuntu 24.04 host, Docker 29.1.3, no device
passed in, tests run with `--network none`), both images built, in each `colcon test` printed
`Summary: 28 tests, 0 errors, 0 failures, 0 skipped`, `import opticmix_vision` worked with the same apt numpy and
OpenCV, and the SDK's own tests of the v0.0.12 tag passed against the installed wheel (919 passed in each; Jazzy:
15 skipped, 2 deselected; Humble: 16 skipped). Replaying generated frames published the images in both; that host
was busy with other jobs, so those rates are not compared with the table above (replay does not use
`opticmix_vision`).

With SDK 0.0.13 (2026-12-09, the same host and Docker, no device passed in, tests run with `--network none`), both
images built, in each `colcon test` printed `Summary: 66 tests, 0 errors, 0 failures, 0 skipped`,
`import opticmix_vision` worked with the same apt numpy and OpenCV, and the SDK's own tests of the v0.0.13 tag passed
against the installed wheel (1040 passed in each; Jazzy: 15 skipped, 2 deselected; Humble: 16 skipped). Replaying
generated frames (`fps:=90.0`) with `--ipc=host`, `ros2 topic hz` in the same container counted the left image at
90.0 messages/s in both (one run each, about 15 s; not the C++ subscriber of the table above).

Not run with the camera: these two images (with SDK 0.0.10, 0.0.12 or 0.0.13), renaming the device
(`/dev/videoN:/dev/video0`), running as a user other than root. (The 2026-11-22 Jazzy camera runs used another image,
as root, with `--device /dev/video0`.) SDK 0.0.12 and 0.0.13 have not been opened with the camera on Linux.

`docker/check_replay.sh` checks recording and playback without the camera, inside either image: it replays 30
generated frames at 30 fps, records `/weevia/left/image_raw` with `ros2 bag record -s mcap` for 6 s, stops the
launch, plays the bag with `ros2 bag play`, and counts the messages a subscriber receives. It exits with 0 only when
that count equals the bag's count for the topic. From this folder:

```bash
docker run --rm --network none --ipc=host -v "$PWD/docker:/check:ro" weevia-ros:humble bash /check/check_replay.sh
```

On 2026-12-07 (WSL 2 Ubuntu 24.04 host, Docker 29.1.3, no device passed in, one run per image) it printed
`storage: mcap, messages in bag: 168, received from ros2 bag play: 168` in the Humble image and
`storage: mcap, messages in bag: 163, received from ros2 bag play: 163` in the Jazzy image.
In the Humble image the counts differed once in the first 6 runs (169 in the bag, 155 received) and did not differ in the 29 runs after that; the cause is not known.

## Run without calibration

```bash
ros2 launch weevia_ros camera.launch.py
```

This publishes the images, uncalibrated `camera_info`, `/diagnostics` and the left-eye transform. No stereo
processing is started.

Check that frames arrive with `ros2 topic hz /weevia/left/image_raw` in a second terminal (after
`source install/setup.bash`).

If the driver cannot open the camera, or its stream stops, it logs `weevia_driver: cannot stream (...)`, publishes
the same line once as an ERROR `device` status on `/diagnostics`, and stops. The rest of that line says which:
`opticmix_vision` is not installed in the Python ROS uses (see Requirements); no frame came (check that the camera
shows up as `/dev/videoN` and see Linux permissions); or the stream stopped after some frames (try re-inserting the
USB cable, then launch again).

| Argument | Default | Meaning |
|---|---|---|
| `device` | `0` | V4L2 camera index N (`/dev/videoN`) |
| `backend` | `v4l2` | capture backend passed to `opticmix_vision` |
| `namespace` | `weevia` | namespace for the nodes and topics |
| `camera_name` | `weevia` | prefix of the frame names (`<camera_name>_link`, ...); ASCII letters, digits and `_` only, with at least one letter or digit — a name such as `weevia-1` stops the launch at start |
| `compressed` | `false` | `true` also publishes `left/image_raw/compressed` and `right/image_raw/compressed` |
| `use_urdf` | `false` | `true` publishes the transforms with `robot_state_publisher` from the bundled model, in place of the two `static_transform_publisher` nodes |
| `use_shm_profile` | `true` | use the bundled Fast DDS shared-memory profile (see Known issues) |
| `left_camera_info`, `right_camera_info` | empty | calibration files — both or neither |
| `baseline_m` | empty | distance between the eyes in metres; empty = taken from the right calibration file, or no right-eye transform without calibration files |

Without a camera, `ros2 launch weevia_ros replay.launch.py folder:=<directory>` plays a folder of
side-by-side mono PNG frames (1600×800) in place of the camera. It takes the same calibration arguments,
plays at `fps:=90.0` by default and reads at most the first 300 frames, looping. Frames of another shape
stop it with `not SBS mono (H, 2H)`.

## Run with calibration

```bash
ros2 launch weevia_ros camera.launch.py \
  left_camera_info:=/path/to/left.yaml right_camera_info:=/path/to/right.yaml \
  baseline_m:=<baseline in metres>
```

- The two files are `camera_calibration_parsers` YAML (`image_width`, `image_height`, `camera_name`,
  `camera_matrix`, `distortion_model`, `distortion_coefficients`, `rectification_matrix`,
  `projection_matrix`), one per eye, from a stereo calibration of your camera.
- Both files must be for 800×800 images (one eye); a file for another size stops the launch at start.
- `baseline_m` can be left out: the launch then takes the baseline of that calibration, `-P[3] / P[0]` of the right
  file's `projection_matrix` (ROS stores `Tx = -fx' * B` there), for the right-eye transform. If you give `baseline_m`
  as well and it differs from that value by more than 1 %, the launch stops at start and says so.
- Give both files or neither. With only one, `sbs_splitter` stops at start with a `ValueError`.

## Making calibration files

The standard ROS `camera_calibration` package (`cameracalibrator`) calibrates a stereo pair from a
checkerboard. Run it in stereo mode with its left and right image inputs remapped to
`/weevia/left/image_raw` and `/weevia/right/image_raw`; see that package's documentation for the arguments
and lens-model options. Either save the result (the saved archive contains a YAML file per eye), or commit it:
`sbs_splitter` provides `left/set_camera_info` and `right/set_camera_info`, which write the eye's YAML file (the file
given in `left_camera_info` / `right_camera_info`, or `~/.ros/camera_info/<camera_name>_<eye>.yaml` without one) and
publish it as `camera_info` from then on. Pass the files at the next launch: the right-eye transform and the stereo
processing follow the files only from that launch.

**Not tested with Weevia.** The services were called only by a test client, not by `cameracalibrator`.

## Stopping

Press Ctrl-C in the terminal running `ros2 launch`.

From a script, start the launch in its own process group and send SIGINT to the whole group. Signalling only
the `ros2 launch` process can leave the nodes running.

```bash
setsid ros2 launch weevia_ros camera.launch.py &
LAUNCH_PID=$!
# ...
kill -INT -- -$LAUNCH_PID
```

## Known issues

- **Docker: run with `--ipc=host`** (see Docker).

- **Camera controls on Linux are not verified and not supported.** Exposure, gain and illuminator controls have
  not been run on Linux. The driver does not call them.
- **One eye sometimes stops when the stream is reopened.** Seen through the SDK on Windows, and on Linux on
  2026-12-05 (one unit, one PC). Cause not established. The ROS driver reports a stopped eye on /diagnostics
  (status `eye stall`, level ERROR, for example `left eye sent the same image for 90 frames`; checked on generated
  frames; it has not fired with the camera).
- **Tools started outside the launch need the same DDS profile.** With `use_shm_profile:=true` (default) the
  launch points `FASTRTPS_DEFAULT_PROFILES_FILE` at the bundled Fast DDS profile, which enlarges the
  shared-memory segment for 1600×800 images. `rviz2`, `ros2 bag` and other tools you start yourself need the
  same variable. `ros2 bag record` and `ros2 bag play` were run with it (and `FASTDDS_DEFAULT_PROFILES_FILE`) set to
  this file on 2026-12-02 (see Tested configurations); running them without it, and `rviz2`, have not been tried:

  ```bash
  export FASTRTPS_DEFAULT_PROFILES_FILE=$(ros2 pkg prefix weevia_ros)/share/weevia_ros/config/fastdds_shm.xml
  ```

- **Stereo container preload.** `stereo.launch.py` preloads (`LD_PRELOAD`) into the component container the two
  component libraries it loads (`librectify.so`, `libstereo_image_proc.so`) and the TBB library that OpenCV uses,
  found with `ldd`. Without the TBB preload the container often crashes (exit code -11) when it is stopped. With the
  TBB preload alone, the Humble stereo replay still logged exit -11 when stopped (2026-12-05 with SDK 0.0.10,
  2026-12-06 with 0.0.12, and 3 of 3 stops on 2026-12-07). With the component libraries also preloaded, the container
  finished cleanly in 9 of 9 stops on Humble and 6 of 6 on Jazzy (2026-12-07, generated frames, no camera). Cause not
  established.
- **`compressed:=true` preload.** The launch also preloads `libcompressed_image_transport.so` into the two
  `republish` processes. Without it, on Humble, `republish` was seen to end with a segmentation
  fault when stopped (2026-12-07, generated frames, no camera); with it, all processes finished cleanly in 3 of 3 stops of the stereo replay with
  `compressed:=true` on Humble and 3 of 3 on Jazzy (generated frames, no camera).
- **Jazzy: `class_loader` warnings when stopping with `compressed:=true`.** On Jazzy, stopping the launch with
  `compressed:=true` was seen to print `class_loader.ClassLoader: SEVERE WARNING!!! Attempting to unload library while
  objects created by this loader exist in the heap!` (2026-12-07, generated frames, no camera).

## Tested configurations

Run on 2026-11-22 with one Weevia S1 (firmware version not recorded), connected directly over USB SuperSpeed to
an Ubuntu 26.04 (kernel 7.0) mini PC. PipeWire and WirePlumber were stopped during the runs. The driver was
built from an earlier commit of this package, before calibration files became optional and before image data was
passed as array.array (PR #152); both changes were checked without the camera (tests on generated frames). On
2026-12-02 (one Weevia S1 unit, one PC, ROS 2 Lyrical, Ubuntu 26.04, USB connected directly, two runs after separate
USB re-inserts)
`camera.launch.py` delivered a left and a right image in each run and left no process after SIGINT; the workspace's
note of its source, copied after the runs, names a commit that includes both changes. Recording a bag in MCAP,
verified on one setup only in the same two runs (the published SDK 0.0.10 wheel): while `camera.launch.py` ran,
`ros2 bag record -s mcap` of the left and right `image_raw` and `camera_info` topics wrote a bag that `ros2 bag info`
showed as storage `mcap` with 753 and 772 messages, more than zero for each of the four topics; after the launch was
stopped, a subscriber on the left image topic received one message from `ros2 bag play` of it (the check stops at the
first message; whether every recorded message plays back was not checked). The ROS 2 driver stays experimental.

| Configuration | What was run | Result |
|---|---|---|
| SDK wheel (a candidate build of 0.0.3 from the same source), Ubuntu 26.04 | 20 s capture, 1600×800 MJPG 90 fps negotiated | both eyes changed on every frame; about 85.6 unique frames/s (our measurement script), 88.95/s by kernel buffer count; no kernel USB errors |
| ROS 2 Lyrical, Ubuntu 26.04 | `camera.launch.py` with calibration files, 3 runs | image topic received at a mean of 86.9–88.3 messages/s (30 s each) |
| ROS 2 Jazzy user space (Docker), Ubuntu 26.04 host kernel | the same, 2 runs | driver ran; image topic received at about 82 messages/s |
| ROS 2 Lyrical, Ubuntu 26.04 (2026-12-02) | `ros2 bag record -s mcap` of the left and right `image_raw` and `camera_info` topics, then `ros2 bag play` after the launch was stopped, 2 runs | storage `mcap`, 753 and 772 messages, every topic more than zero; after the launch was stopped, one replayed message was received on the left image topic (first message only checked) |
| Stopping | SIGINT to the launch's process group, 5 times (Lyrical 3, Jazzy 2) | no process left running |
| Reopening | stream opened and closed 20 times, 3 s each | neither eye stopped in these 20 (2026-11-22); the stop has since been seen on Linux through the SDK (2026-12-05) — see Known issues |

Not run with the camera: the additions of 2026-12-07
(`camera_name`, the right-eye transform taken from the calibration file, `compressed:=true`, `set_camera_info`, the
`device` status, `use_urdf`, `get_device_info`; checked without the camera, the `device` status with a stand-in for `opticmix_vision`), running
without calibration files, ROS 2 Humble, Ubuntu 22.04 or 24.04 as the host, camera controls on Linux, depth and
point-cloud accuracy, more than one camera, long runs. SIGTERM was checked only on replayed generated frames.
