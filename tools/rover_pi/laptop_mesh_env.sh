# LAPTOP: ROS env to see the rover over the BATMAN-adv MESH. The discovery server runs ON THE PI
# (192.168.123.2:11811, started by mapping_start.sh --mesh / mesh_drive.sh). Use in each laptop terminal:
#     source ~/ros2_ws/tools/rover_pi/laptop_mesh_env.sh        then e.g.  rviz2   or   ros2 topic list
# Overrides ~/.bashrc (which points to a server on the laptop, 192.168.123.1) for this terminal only.
source /opt/ros/jazzy/setup.bash
source ~/ros2_ws/install/setup.bash
unset ROS_AUTOMATIC_DISCOVERY_RANGE ROS_STATIC_PEERS
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp ROS_DOMAIN_ID=34 ROS_LOCALHOST_ONLY=0
export ROS_DISCOVERY_SERVER=192.168.123.2:11811
export FASTRTPS_DEFAULT_PROFILES_FILE=$HOME/ros2_ws/tools/rover_pi/super_client_pi.xml
ros2 daemon stop >/dev/null 2>&1
echo "ROS over the mesh: discovery server on the Pi $ROS_DISCOVERY_SERVER (domain 34)"
