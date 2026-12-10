"""weevia_driver — opticmix_vision 으로 열어 sbs/image_raw 발행(Linux 실험 단계, 카메라 제어 없음). 열 수 없으면 원인과 함께 끝 코드 2."""
from __future__ import annotations

import sys
import threading
import time

import rclpy
from diagnostic_msgs.msg import DiagnosticStatus
from diagnostic_updater import Updater
from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import qos_profile_system_default
from rclpy.qos_overriding_options import QoSOverridingOptions
from sensor_msgs.msg import Image
from std_srvs.srv import Trigger

from weevia_ros.driver_core import DeviceDiag, capture, device_info, device_name, next_step
from weevia_ros.rosconv import to_image


def main() -> None:
    rclpy.init()
    node = Node("weevia_driver")
    device = node.declare_parameter("device", 0).value
    backend = node.declare_parameter("backend", "v4l2").value
    frame_id = node.declare_parameter("frame_id", "weevia_link").value
    pub = node.create_publisher(Image, "sbs/image_raw", qos_profile_system_default,
                                qos_overriding_options=QoSOverridingOptions.with_default_policies())
    diag = DeviceDiag(time.monotonic())
    updater = Updater(node)
    updater.setHardwareID("weevia_s1")

    def device_status(stat):
        level, message, values = diag.report(time.monotonic())
        stat.summary((DiagnosticStatus.OK, DiagnosticStatus.WARN, DiagnosticStatus.ERROR)[level], message)
        for k, v in values:
            stat.add(k, v)
        return stat

    updater.add("device", device_status)
    state = {"version": "not installed", "mode": None}

    def get_device_info(req, resp):
        resp.success, resp.message = device_info(state["version"], device_name(device), device, state["mode"], diag)
        return resp

    node.create_service(Trigger, "~/get_device_info", get_device_info)
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    def spin_until_shutdown():
        try:
            executor.spin()
        except ExternalShutdownException:
            pass

    threading.Thread(target=spin_until_shutdown, daemon=True).start()

    def send(sbs, ns):
        pub.publish(to_image(sbs, node.get_clock().now().to_msg(), frame_id))
        diag.on_frame()
    try:
        import opticmix_vision as sdk
        state["version"] = getattr(sdk, "__version__", "unknown")
        capture(sdk, device=device, backend=backend, publish=send, should_stop=lambda: not rclpy.ok(),
                opened=lambda mode: state.update(mode=mode))
    except Exception as exc:                              # SDK 없음·카메라 없음·열기 실패
        if not rclpy.ok():                                # Ctrl-C·SIGTERM 으로 문맥이 닫힌 뒤 publish 가 RCLError = 정상 종료(끝 코드 0)
            return
        message = f"weevia_driver: cannot stream ({type(exc).__name__}: {exc}). {next_step(exc, diag.frames)}"
        executor.shutdown()
        diag.error = message
        updater.force_update()
        node.get_logger().error(message)
        rclpy.shutdown()
        sys.exit(2)
