#!/bin/bash
# Open a SAVED map (map_saver .yaml + .pgm) in RViz, offline: pan / zoom like the live view.
#   ./view_saved_map.sh [MAP.yaml]       (default: the newest .yaml in ~/ros2_ws/data/maps)
# Laptop only (localhost, its own ROS domain): no link to the rover or the mesh, the live run is not touched.
# RViz: scroll = zoom, left drag = move, "Measure" tool = distance between two clicks. Close RViz to end.
HERE=$(cd "$(dirname "$0")" && pwd)
MAP=${1:-$(ls -t ~/ros2_ws/data/maps/*.yaml 2>/dev/null | head -1)}
[ -f "$MAP" ] || { echo "no map .yaml found (give one: ./view_saved_map.sh FILE.yaml)"; exit 1; }
MAP=$(readlink -f "$MAP")
source /opt/ros/jazzy/setup.bash
unset ROS_DISCOVERY_SERVER FASTRTPS_DEFAULT_PROFILES_FILE FASTDDS_DEFAULT_PROFILES_FILE ROS_LOCALHOST_ONLY
export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST RMW_IMPLEMENTATION=rmw_fastrtps_cpp
echo "map: $MAP"
/opt/ros/jazzy/lib/nav2_map_server/map_server --ros-args -r __node:=saved_map_server -p yaml_filename:=$MAP \
    -p topic_name:=map -p frame_id:=map > /tmp/view_saved_map_server.log 2>&1 &
SRV=$!
/opt/ros/jazzy/lib/nav2_lifecycle_manager/lifecycle_manager --ros-args -r __node:=saved_map_lifecycle \
    -p autostart:=true -p "node_names:=['saved_map_server']" > /tmp/view_saved_map_lm.log 2>&1 &
LM=$!
trap 'kill -TERM $LM $SRV 2>/dev/null; wait 2>/dev/null' EXIT
rviz2 -d $HERE/saved_map.rviz --ros-args -r __node:=rviz_saved_map
