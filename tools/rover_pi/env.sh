# ROS 2 environment for the rover tests, does NOT touch ~/.bashrc. Default: Pi-only (local) graph.
# Mesh to the laptop: see ROVER_NET at the end.
source /opt/ros/jazzy/setup.bash
source ~/explorer_ws/install/setup.bash
unset ROS_DISCOVERY_SERVER FASTRTPS_DEFAULT_PROFILES_FILE ROS_LOCALHOST_ONLY
export ROS_DOMAIN_ID=34 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROBOT_YAML=~/explorer_ws/install/explorer_bringup/share/explorer_bringup/config/robot.yaml
# Ports BY USB SOCKET (by-path). The ESP32 and the X2 adapter are BOTH CP2102 with serial 0001, so their
# /dev/serial/by-id names collide (only one link survives, pointing at whichever was plugged in last).
#   ESP32 = blue USB 3, top  (port 1.1)      X2 LiDAR = black USB 2, top  (port 1.3)
export ESP_PORT=/dev/serial/by-path/platform-fd500000.pcie-pci-0000:01:00.0-usb-0:1.1:1.0-port0
export LIDAR_PORT=/dev/serial/by-path/platform-fd500000.pcie-pci-0000:01:00.0-usb-0:1.3:1.0-port0
# Wi-Fi link to the laptop (no mesh): ROVER_PEER=<laptop IP> before sourcing -> unicast discovery to it
# (static peer; multicast is often blocked on Wi-Fi). Laptop side: ~/ros2_ws/tools/rover_pi/laptop_wifi_env.sh
if [ -n "$ROVER_PEER" ]; then export ROS_STATIC_PEERS=$ROVER_PEER; fi   # (if-form: source must return 0)
# MESH (BATMAN-adv, bat0 192.168.123.0/24): ROVER_NET=mesh, or the mode mapping_start.sh --mesh wrote to
# logs/net_mode. All nodes discover through the Fast DDS discovery server ON THE PI (192.168.123.2:11811,
# started by mapping_start.sh --mesh), so the rover never depends on the laptop; the laptop joins the same
# server (laptop_mesh_env.sh) -> every topic can cross the mesh to the laptop.
ROVER_NET=${ROVER_NET:-$(cat ~/rover_tests/logs/net_mode 2>/dev/null)}
if [ "$ROVER_NET" = "mesh" ]; then
  unset ROS_AUTOMATIC_DISCOVERY_RANGE ROS_STATIC_PEERS
  export ROS_DISCOVERY_SERVER=192.168.123.2:11811 \
         FASTRTPS_DEFAULT_PROFILES_FILE=$HOME/rover_tests/super_client_pi.xml
fi
true
