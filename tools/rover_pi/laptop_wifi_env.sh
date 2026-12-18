# LAPTOP: ROS env to see the Pi over plain Wi-Fi (no mesh). Use in each laptop terminal:
#   source ~/ros2_ws/tools/rover_pi/laptop_wifi_env.sh [pi_ip]      then e.g. rviz2
# Undoes the mesh discovery-server settings of ~/.bashrc for this terminal only.
source /opt/ros/jazzy/setup.bash
source ~/ros2_ws/install/setup.bash
unset ROS_DISCOVERY_SERVER FASTRTPS_DEFAULT_PROFILES_FILE ROS_LOCALHOST_ONLY ROS_SUPER_CLIENT
export ROS_DOMAIN_ID=34 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROS_STATIC_PEERS=${1:-10.91.121.79}
ros2 daemon stop >/dev/null 2>&1
echo "ROS over Wi-Fi to the Pi $ROS_STATIC_PEERS (domain 34)"
