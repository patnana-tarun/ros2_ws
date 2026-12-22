#!/bin/bash
# LAPTOP: RViz showing the rover from the MESH DATA ONLY (map + TF), same domain 34 as the rover.
#   ./mesh_view.sh            starts mesh_view_bridge.py + rviz2 (mesh_view.rviz); closing RViz stops both.
# RViz gets /tf -> /base/tf and /tf_static -> /base/tf_static (empty), its map display reads /base/map, so it
# subscribes to no raw rover topic. Do NOT add raw displays (/scan, /plan, /map, RobotModel ...) to it:
# each one makes the Pi's own nodes send over the mesh (EKF stalls when the link is slow, 2026-12-22).
HERE=$(cd "$(dirname "$0")" && pwd)
source $HERE/laptop_mesh_env.sh >/dev/null
source ~/mesh_rx_ws/install/setup.bash 2>/dev/null     # my_mesh_interfaces (MeshMap, MeshTf)
python3 $HERE/mesh_view_bridge.py > /tmp/mesh_view_bridge.log 2>&1 &
BR=$!
trap 'kill $BR 2>/dev/null' EXIT
rviz2 -d $HERE/mesh_view.rviz --ros-args -r __node:=rviz_mesh -r /tf:=/base/tf -r /tf_static:=/base/tf_static
