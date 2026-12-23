#!/bin/bash
# LAPTOP: RViz showing the rover from the MESH DATA ONLY (map, TF, robot model), same domain 34 as the rover.
#   ./mesh_view.sh     closing RViz stops what this script started.
# Data: the one-process receiver (receiver_one.py, laptop_mesh.sh start one) publishes /base/map and /base/tf
# from /mesh/map and /mesh/tf (one copy over the mesh, shared with the recordings); started here if not
# running. Robot model: a LAPTOP robot_state_publisher with the same URDF (explorer.urdf.xacro, imu_up:=true
# real_lidar:=true as on the rover) gives /base/robot_description and the fixed frames on /base/tf_static;
# the wheel frames come from the rover's /tf over the mesh. RViz: /tf -> /base/tf, /tf_static -> /base/tf_static.
# It subscribes to NO raw rover topic. Do NOT add raw displays (/scan, /plan, /map ...): each one makes the
# Pi's own nodes send over the mesh (EKF stalls when the link is slow, 2026-12-22).
HERE=$(cd "$(dirname "$0")" && pwd)
source $HERE/laptop_mesh_env.sh >/dev/null
STARTED_RX=0
pgrep -f "__node:=tf_rolling_metrics_node" >/dev/null || { $HERE/laptop_mesh.sh start one || exit 1; STARTED_RX=1; }
P=/tmp/mesh_view_rsp.yaml
python3 - "$P" <<'PY'
import subprocess, sys, yaml, os
x = os.path.expanduser('~/ros2_ws/src/explorer_description/urdf/explorer.urdf.xacro')
urdf = subprocess.run(['xacro', x, 'imu_up:=true', 'real_lidar:=true'], capture_output=True, text=True, check=True).stdout
yaml.safe_dump({'base_robot_state_publisher': {'ros__parameters': {'robot_description': urdf}}}, open(sys.argv[1], 'w'))
PY
# the binary itself (not `ros2 run`, whose child survived the cleanup: 3 stale copies found 2026-12-23)
$(ros2 pkg prefix robot_state_publisher)/lib/robot_state_publisher/robot_state_publisher --ros-args -r __node:=base_robot_state_publisher \
  --params-file $P -r /tf:=/base/rsp_tf -r /tf_static:=/base/tf_static -r /joint_states:=/base/joint_states \
  -r /robot_description:=/base/robot_description > /tmp/mesh_view_rsp.log 2>&1 &
RSP=$!
cleanup() {
  kill $RSP 2>/dev/null
  # stop the receiver only if this script started it and no recording is running
  [ $STARTED_RX = 1 ] && [ ! -f ~/ros2_ws/data/mesh_results_pi_to_laptop/logs/collect.state ] && $HERE/laptop_mesh.sh stop >/dev/null
}
trap cleanup EXIT
trap 'exit 0' INT TERM HUP
rviz2 -d $HERE/mesh_view.rviz --ros-args -r __node:=rviz_mesh -r /tf:=/base/tf -r /tf_static:=/base/tf_static
