#!/bin/bash
source /opt/ros/$ROS_DISTRO/setup.bash
source /ws/install/setup.bash
export FASTRTPS_DEFAULT_PROFILES_FILE=$(ros2 pkg prefix weevia_ros)/share/weevia_ros/config/fastdds_shm.xml
WORK=$(mktemp -d)
TOPIC=/weevia/left/image_raw

python3 - "$WORK/frames" <<'PY'
import os
import sys

import cv2
import numpy as np

folder = sys.argv[1]
os.makedirs(folder)
for i in range(30):
    sbs = np.empty((800, 1600), np.uint8)
    sbs[:, :800] = 50 + i
    sbs[:, 800:] = 150 + i
    cv2.imwrite(f"{folder}/{i:04d}.png", sbs)
PY

setsid ros2 launch weevia_ros replay.launch.py folder:="$WORK/frames" fps:=30.0 > "$WORK/launch.log" 2>&1 &
LAUNCH=$!
sleep 8
timeout -s INT 6 ros2 bag record -s mcap -o "$WORK/bag" "$TOPIC" > "$WORK/record.log" 2>&1
kill -INT -- -$LAUNCH
wait $LAUNCH

INFO=$(ros2 bag info "$WORK/bag" 2>&1)
STORAGE=$(grep -oP 'Storage id:\s*\K\S+' <<< "$INFO")
IN_BAG=$(grep -oP "Topic: $TOPIC \| .*?Count: \K\d+" <<< "$INFO")
if [ "$STORAGE" != mcap ] || [ -z "$IN_BAG" ] || [ "$IN_BAG" -eq 0 ]; then
  echo "recording failed: storage '${STORAGE}', messages '${IN_BAG}'"
  tail -5 "$WORK/record.log"
  exit 1
fi

python3 - "$TOPIC" "$IN_BAG" > "$WORK/received.txt" <<'PY' &
import sys
import time

import rclpy
from rclpy.qos import QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import Image

topic, expected = sys.argv[1], int(sys.argv[2])
rclpy.init()
node = rclpy.create_node("check_replay_counter")
count = [0]
node.create_subscription(Image, topic, lambda m: count.__setitem__(0, count[0] + 1),
                         QoSProfile(depth=expected + 10, reliability=ReliabilityPolicy.RELIABLE))
deadline = time.monotonic() + 60
while count[0] < expected and time.monotonic() < deadline:
    rclpy.spin_once(node, timeout_sec=0.1)
print(count[0])
PY
COUNTER=$!
sleep 3
ros2 bag play "$WORK/bag" > "$WORK/play.log" 2>&1
wait $COUNTER
RECEIVED=$(cat "$WORK/received.txt")

echo "storage: $STORAGE, messages in bag: $IN_BAG, received from ros2 bag play: $RECEIVED"
[ "$RECEIVED" = "$IN_BAG" ]
