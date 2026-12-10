"""녹화 재생(sbs_player) → 좌우 분리 → (보정 파일이 있으면) 보정·시차·점구름(stereo.launch.py). 카메라 없음.

left_camera_info·right_camera_info 를 둘 다 주면 stereo.launch.py 를 띄우고, 둘 다 없으면 미보정 camera_info 만 낸다.
baseline_m 이 있거나 보정 파일이 있으면 오른쪽 눈 tf 를 낸다.
"""
import math
import os

from ament_index_python.packages import get_package_prefix, get_package_share_directory
from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, GroupAction, IncludeLaunchDescription, OpaqueFunction,
                            SetEnvironmentVariable)
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import EnvironmentVariable, LaunchConfiguration as L
from launch_ros.actions import Node, PushRosNamespace
from launch_ros.parameter_descriptions import ParameterValue

from weevia_ros.caminfo import check_camera_name, load_stereo_camera_info, right_eye_baseline_m

RPY = ["--roll", str(-math.pi / 2), "--pitch", "0", "--yaw", str(-math.pi / 2)]   # weevia_link → 광학 축(REP 103)


def _optional(context, stereo, urdf):
    """tf(정적 tf 또는 use_urdf 면 robot_state_publisher), 두 camera_info 가 다 있으면 stereo.launch.py, compressed 면 republish."""
    c = context.launch_configurations
    name, ns = check_camera_name(c["camera_name"]), c["namespace"]
    both = c["left_camera_info"].strip() and c["right_camera_info"].strip()
    info = load_stereo_camera_info(c["left_camera_info"], c["right_camera_info"]) if both else None
    baseline = right_eye_baseline_m(c["baseline_m"], info["right"] if info else None)
    if _true(c["use_urdf"]):
        import xacro
        description = xacro.process_file(urdf, mappings={
            "camera_name": name, "baseline_m": "" if baseline is None else str(baseline)}).toxml()
        acts = [Node(package="robot_state_publisher", executable="robot_state_publisher", namespace=ns,
                     parameters=[{"robot_description": ParameterValue(description, value_type=str)}])]
    else:
        acts = [Node(package="tf2_ros", executable="static_transform_publisher", name="tf_left", namespace=ns,
                     arguments=["--frame-id", f"{name}_link", "--child-frame-id", f"{name}_left_optical_frame",
                                *RPY])]
        if baseline is not None:
            acts.append(Node(package="tf2_ros", executable="static_transform_publisher", name="tf_right",
                             namespace=ns, arguments=["--y", str(-baseline), "--frame-id", f"{name}_link",
                                                      "--child-frame-id", f"{name}_right_optical_frame", *RPY]))
    if both:
        acts.append(GroupAction([PushRosNamespace(ns),
                                 IncludeLaunchDescription(PythonLaunchDescriptionSource(stereo))]))
    if _true(c["compressed"]):
        plugin = os.path.join(get_package_prefix("compressed_image_transport"), "lib",
                              "libcompressed_image_transport.so")
        acts += [_compressed(e, plugin, ns) for e in ("left", "right")]
    return acts


def _true(value):
    return value.strip().lower() in ("true", "1")


def _compressed(eye, plugin, ns):
    return Node(package="image_transport", executable="republish", name=f"{eye}_compressed", namespace=ns,
                arguments=["raw", "compressed"], parameters=[{"in_transport": "raw", "out_transport": "compressed"}],
                remappings=[("in", f"{eye}/image_raw"), ("out", f"{eye}/image_raw"),
                            ("out/compressed", f"{eye}/image_raw/compressed")],
                additional_env={"LD_PRELOAD": [plugin + " ", EnvironmentVariable("LD_PRELOAD", default_value="")]})


def generate_launch_description():
    share = get_package_share_directory("weevia_ros")
    cfg = os.path.join(share, "config", "weevia.yaml")
    shm = os.path.join(share, "config", "fastdds_shm.xml")   # Fast DDS 공유 메모리 64 MB — 기본 설정은 1600×800 을 잃음
    stereo = os.path.join(share, "launch", "stereo.launch.py")   # 흑백 전용 — 업스트림 launch 는 컬러 경로를 늘 돌림
    urdf = os.path.join(share, "urdf", "weevia_s1.urdf.xacro")
    args = [DeclareLaunchArgument(n, default_value=d) for n, d in (
        ("namespace", "weevia"), ("camera_name", "weevia"), ("folder", ""), ("use_shm_profile", "true"),
        ("compressed", "false"), ("use_urdf", "false"),
        ("fps", "90.0"))]   # fps 는 소수점으로(정수면 매개변수 형 불일치)
    args += [DeclareLaunchArgument(e, default_value="", description=f"{e} YAML (camera_calibration_parsers format); "
                                   "give both or neither — without them camera_info is uncalibrated")
             for e in ("left_camera_info", "right_camera_info")]
    args.append(DeclareLaunchArgument("baseline_m", default_value="",
                                      description="stereo baseline in m (per unit); empty = -P[3]/P[0] of "
                                                  "right_camera_info, or no right-eye tf without calibration files"))
    env = SetEnvironmentVariable("FASTRTPS_DEFAULT_PROFILES_FILE", shm, condition=IfCondition(L("use_shm_profile")))
    link = ParameterValue([L("camera_name"), "_link"], value_type=str)
    frames = {f"{e}_frame_id": ParameterValue([L("camera_name"), f"_{e}_optical_frame"], value_type=str)
              for e in ("left", "right")}
    group = GroupAction([
        PushRosNamespace(L("namespace")),
        Node(package="weevia_ros", executable="sbs_player",
             parameters=[cfg, {"folder": L("folder"), "fps": L("fps"), "frame_id": link}]),
        Node(package="weevia_ros", executable="sbs_splitter",
             parameters=[cfg, {"left_camera_info": L("left_camera_info"), "right_camera_info": L("right_camera_info"),
                               "camera_name": L("camera_name"), **frames}]),
    ])
    return LaunchDescription([*args, env, OpaqueFunction(function=_optional, args=[stereo, urdf]), group])
