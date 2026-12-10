import importlib.util
import re
import types
from pathlib import Path

import pytest

from weevia_ros.caminfo import load_camera_info

YAML = """image_width: 800
image_height: 800
camera_name: weevia_right
camera_matrix:
  rows: 3
  cols: 3
  data: [300.0, 0.0, 400.0, 0.0, 300.0, 400.0, 0.0, 0.0, 1.0]
distortion_model: equidistant
distortion_coefficients:
  rows: 1
  cols: 4
  data: [0.1, -0.01, 0.001, 0.0]
rectification_matrix:
  rows: 3
  cols: 3
  data: [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
projection_matrix:
  rows: 3
  cols: 4
  data: [300.0, 0.0, 400.0, -19.2, 0.0, 300.0, 400.0, 0.0, 0.0, 0.0, 1.0, 0.0]
"""


def test_load_camera_info(tmp_path):
    p = tmp_path / "r.yaml"
    p.write_text(YAML)
    ci = load_camera_info(p)
    assert (ci["width"], ci["height"]) == (800, 800)
    assert ci["distortion_model"] == "equidistant"
    assert len(ci["k"]) == 9 and len(ci["r"]) == 9 and len(ci["p"]) == 12 and len(ci["d"]) == 4
    assert ci["k"] == [300.0, 0.0, 400.0, 0.0, 300.0, 400.0, 0.0, 0.0, 1.0]       # camera_matrix → k
    assert ci["r"] == [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]                # rectification_matrix → r
    assert ci["p"] == [300.0, 0.0, 400.0, -19.2, 0.0, 300.0, 400.0, 0.0, 0.0, 0.0, 1.0, 0.0]   # projection_matrix → p
    assert ci["d"] == [0.1, -0.01, 0.001, 0.0]                                     # distortion_coefficients → d
    assert all(type(v) is float for key in ("k", "r", "p", "d") for v in ci[key])


def test_empty_path_is_a_clear_error():
    # 빈 경로는 Path("") = "." → IsADirectoryError 가 아니라 분명한 ValueError (빈 값 = 미보정은 splitter 가 정한다)
    with pytest.raises(ValueError, match="camera_info"):
        load_camera_info("")


def _load_launch(name):
    path = Path(__file__).parents[1] / "launch" / name
    spec = importlib.util.spec_from_file_location(name.replace(".", "_"), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _flags(node):
    args = ["".join(getattr(sub, "text", "") for sub in part) for part in node.cmd[1:]]
    args = args[:args.index("--ros-args")]
    return dict(zip(args[::2], args[1::2]))


@pytest.mark.parametrize("name", ["camera.launch.py", "replay.launch.py"])
def test_launch_files_camera_info_optional(name, monkeypatch, tmp_path):
    from launch import LaunchContext
    from launch.actions import DeclareLaunchArgument, GroupAction, IncludeLaunchDescription
    from launch.utilities import perform_substitutions
    from launch_ros.actions import Node
    mod = _load_launch(name)
    monkeypatch.setattr(mod, "get_package_share_directory", lambda pkg: "/share")

    def no_lookup(pkg):
        raise AssertionError(f"looked up {pkg}")

    monkeypatch.setattr(mod, "get_package_prefix", no_lookup)
    defaults = {a.name: perform_substitutions(LaunchContext(), a.default_value)
                for a in mod.generate_launch_description().entities if isinstance(a, DeclareLaunchArgument)}
    assert [defaults[k] for k in ("left_camera_info", "right_camera_info", "baseline_m")] == ["", "", ""]
    assert [defaults[k] for k in ("camera_name", "compressed", "use_urdf")] == ["weevia", "false", "false"]
    for eye in ("left", "right"):
        (tmp_path / f"{eye}.yaml").write_text(YAML)
    left, right = str(tmp_path / "left.yaml"), str(tmp_path / "right.yaml")

    def optional(**given):
        cfg = {"namespace": "weevia", "camera_name": "weevia", "left_camera_info": "", "right_camera_info": "",
               "baseline_m": "", "compressed": "false", "use_urdf": "false", **given}
        return mod._optional(types.SimpleNamespace(launch_configurations=cfg), "stereo.launch.py", URDF)

    only_left = optional()
    assert [type(a) for a in only_left] == [Node]
    assert _flags(only_left[0])["--frame-id"] == "weevia_link"
    assert _flags(only_left[0])["--child-frame-id"] == "weevia_left_optical_frame"
    assert [type(a) for a in optional(left_camera_info=left)] == [Node]
    assert [type(a) for a in optional(right_camera_info=right)] == [Node]
    given = optional(baseline_m="0.066")
    assert [type(a) for a in given] == [Node, Node]
    assert _flags(given[1])["--y"] == "-0.066"
    assert _flags(given[1])["--child-frame-id"] == "weevia_right_optical_frame"
    both = optional(left_camera_info=left, right_camera_info=right)
    assert [type(a) for a in both] == [Node, Node, GroupAction]
    assert float(_flags(both[1])["--y"]) == pytest.approx(-19.2 / 300.0)
    assert any(isinstance(e, IncludeLaunchDescription) for e in both[2].get_sub_entities())
    with pytest.raises(ValueError, match="more than 1 %"):
        optional(left_camera_info=left, right_camera_info=right, baseline_m="0.066")
    named = optional(camera_name="cam2", baseline_m="0.066")
    assert [(_flags(a)["--frame-id"], _flags(a)["--child-frame-id"]) for a in named] == [
        ("cam2_link", "cam2_left_optical_frame"), ("cam2_link", "cam2_right_optical_frame")]


URDF = str(Path(__file__).parents[1] / "urdf" / "weevia_s1.urdf.xacro")


def _joints(baseline_m, camera_name="weevia"):
    import xml.etree.ElementTree as ET

    import xacro
    xml = xacro.process_file(URDF, mappings={"camera_name": camera_name, "baseline_m": baseline_m}).toxml()
    robot = ET.fromstring(xml)
    return {j.find("child").get("link"): (j.find("parent").get("link"),
                                          [float(v) for v in j.find("origin").get("xyz").split()],
                                          [float(v) for v in j.find("origin").get("rpy").split()])
            for j in robot.iter("joint")}


@pytest.mark.parametrize("name", ["camera.launch.py", "replay.launch.py"])
def test_urdf_gives_the_same_transforms_as_the_static_tf(name, monkeypatch):
    from launch_ros.actions import Node
    mod = _load_launch(name)
    cfg = {"namespace": "weevia", "camera_name": "cam2", "left_camera_info": "", "right_camera_info": "",
           "baseline_m": "0.066", "compressed": "false"}
    static = mod._optional(types.SimpleNamespace(launch_configurations={**cfg, "use_urdf": "false"}),
                           "stereo.launch.py", URDF)
    urdf = mod._optional(types.SimpleNamespace(launch_configurations={**cfg, "use_urdf": "true"}),
                         "stereo.launch.py", URDF)
    assert [a.node_executable for a in static] == ["static_transform_publisher"] * 2
    assert [type(a) for a in urdf] == [Node] and urdf[0].node_executable == "robot_state_publisher"
    joints = _joints("0.066", "cam2")
    for tf in static:
        f = _flags(tf)
        parent, xyz, rpy = joints[f["--child-frame-id"]]
        assert parent == f["--frame-id"]
        assert xyz == pytest.approx([float(f.get("--x", 0)), float(f.get("--y", 0)), float(f.get("--z", 0))])
        assert rpy == pytest.approx([float(f["--roll"]), float(f["--pitch"]), float(f["--yaw"])])
    assert set(_joints("")) == {"weevia_left_optical_frame"}


@pytest.mark.parametrize("name", ["camera.launch.py", "replay.launch.py"])
def test_compressed_nodes_only_when_asked(name, monkeypatch):
    mod = _load_launch(name)
    monkeypatch.setattr(mod, "get_package_prefix", lambda pkg: "/opt/ros/x")
    cfg = {"namespace": "weevia", "camera_name": "weevia", "left_camera_info": "", "right_camera_info": "",
           "baseline_m": "", "use_urdf": "false", "compressed": "true"}
    acts = mod._optional(types.SimpleNamespace(launch_configurations=cfg), "stereo.launch.py", URDF)
    assert [a.node_executable for a in acts] == ["static_transform_publisher", "republish", "republish"]


@pytest.mark.parametrize("bad", ["../x", "a/b", "", " ", "cam 2", "kameraé", "weevia-1", "_", "__"])
def test_camera_name_check_rejects(bad):
    from weevia_ros.caminfo import check_camera_name
    with pytest.raises(ValueError, match="camera_name .* letters, digits and _ only, with at least one letter or digit"):
        check_camera_name(bad)


@pytest.mark.parametrize("good", ["weevia", "cam2", "left_rig_1"])
def test_camera_name_check_accepts(good):
    from weevia_ros.caminfo import check_camera_name
    assert check_camera_name(good) == good


@pytest.mark.parametrize("name", ["camera.launch.py", "replay.launch.py"])
@pytest.mark.parametrize("bad", ["../x", "a/b", "", " "])
def test_launch_rejects_camera_name_before_any_node(name, bad):
    mod = _load_launch(name)
    cfg = {"namespace": "weevia", "camera_name": bad, "left_camera_info": "", "right_camera_info": "",
           "baseline_m": "", "compressed": "false", "use_urdf": "false"}
    with pytest.raises(ValueError, match="camera_name"):
        mod._optional(types.SimpleNamespace(launch_configurations=cfg), "stereo.launch.py", URDF)


def test_baseline_from_right_projection_and_mismatch():
    from weevia_ros.caminfo import right_eye_baseline_m
    right = {"p": [300.0, 0.0, 400.0, -19.2, 0.0, 300.0, 400.0, 0.0, 0.0, 0.0, 1.0, 0.0]}
    assert right_eye_baseline_m("", None) is None
    assert right_eye_baseline_m("0.07", None) == 0.07
    assert right_eye_baseline_m("", right) == pytest.approx(0.064)
    assert right_eye_baseline_m("0.0645", right) == 0.0645
    with pytest.raises(ValueError, match="leave baseline_m empty"):
        right_eye_baseline_m("0.065", right)
    with pytest.raises(ValueError, match="not swapped"):
        right_eye_baseline_m("", {"p": [300.0, 0.0, 400.0, 0.0] + [0.0] * 8})


def test_calibration_of_another_size_is_refused(tmp_path):
    from weevia_ros.caminfo import load_stereo_camera_info
    (tmp_path / "left.yaml").write_text(YAML)
    (tmp_path / "right.yaml").write_text(YAML.replace("image_width: 800", "image_width: 1600"))
    with pytest.raises(ValueError, match="right_camera_info .* 1600x800 images.*800x800"):
        load_stereo_camera_info(tmp_path / "left.yaml", tmp_path / "right.yaml")


def test_save_camera_info_round_trip(tmp_path):
    from weevia_ros.caminfo import save_camera_info
    (tmp_path / "in.yaml").write_text(YAML)
    ci = load_camera_info(tmp_path / "in.yaml")
    save_camera_info(tmp_path / "sub" / "out.yaml", ci, "weevia_right")
    assert load_camera_info(tmp_path / "sub" / "out.yaml") == ci
    with pytest.raises(ValueError, match="800x800"):
        save_camera_info(tmp_path / "bad.yaml", {**ci, "width": 1600}, "weevia_right")


def test_point_cloud_uses_mono_rect():
    # upstream stereo_image_proc.launch.py wires the cloud to image_rect_color → debayer runs on mono input
    launch = Path(__file__).parents[1] / "launch"
    for name in ("camera.launch.py", "replay.launch.py"):
        src = (launch / name).read_text(encoding="utf-8")
        assert "stereo_image_proc.launch.py" not in src and '"stereo.launch.py"' in src, name
    stereo = (launch / "stereo.launch.py").read_text(encoding="utf-8")
    assert '("left/image_rect_color", "left/image_rect")' in stereo
    assert "DebayerNode" not in stereo
    assert 'remappings=[("image", "image_raw")]' in stereo   # 보정 입력이 image_mono 면 배선이 끊김


def test_stereo_container_preloads_components_and_opencv_tbb():
    # 구독 뒤 종료 exit -11: dlclose 로 컴포넌트·OpenCV 의 TBB 가 언매핑되지 않게 예압.
    path = Path(__file__).parents[1] / "launch" / "stereo.launch.py"
    assert '"LD_PRELOAD": [_preload()' in path.read_text(encoding="utf-8")
    spec = importlib.util.spec_from_file_location("stereo_launch", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    names = mod._preload().split()
    assert [Path(n).name for n in names[:2]] == ["librectify.so", "libstereo_image_proc.so"], names
    assert all(Path(n).is_file() for n in names[:2]), names
    tbb = names[2:]
    assert tbb and all(re.fullmatch(r"libtbb\.so\.[\d.]+", n) for n in tbb), names   # Lyrical·Jazzy .12, Humble .2
