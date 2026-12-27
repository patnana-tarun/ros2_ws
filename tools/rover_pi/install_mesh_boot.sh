#!/bin/bash
# Rover Pi: join the mesh (bat0 192.168.123.2) at every boot, like the Pi Zero 2W and the Pi 4 relay.
# Run ON THE PI:
#   ~/rover_tests/install_mesh_boot.sh            install mesh-start / mesh-stop + enable mesh-node.service
#   ~/rover_tests/install_mesh_boot.sh --remove   disable + remove (the Pi keeps its normal Wi-Fi at boot)
# It does NOT start the mesh now (that would cut an ssh session on wlan0): the mesh starts at the next boot.
# By hand any time: sudo mesh-start (joins now)  |  sudo mesh-stop (back to normal Wi-Fi until next boot)
# After the mesh is on at boot, wlan0 leaves the normal Wi-Fi: reach the Pi at 192.168.123.2 over the
# mesh (laptop mesh up first), or over Ethernet. rover-supervisor.service already waits for bat0.
# Boot log: journalctl -u mesh-node -b
HERE=$(cd "$(dirname "$0")" && pwd); NODE_IP=192.168.123.2
U=/etc/systemd/system/mesh-node.service
if [ "$1" = "--remove" ]; then
  sudo systemctl disable mesh-node.service 2>/dev/null; sudo rm -f $U /etc/default/mesh-node
  sudo rm -f /usr/local/sbin/mesh-start /usr/local/sbin/mesh-stop; sudo systemctl daemon-reload
  echo "removed: the mesh no longer starts at boot (if it is up now it stays up until reboot)"; exit 0
fi
for f in rover_mesh_start.sh rover_mesh_stop.sh mesh-node.service; do
  [ -f "$HERE/$f" ] || { echo "ERROR: $f missing in $HERE"; exit 1; }
done
miss=""
for c in iw batctl arping ping ss rfkill; do command -v $c >/dev/null || [ -x /usr/sbin/$c ] || miss="$miss $c"; done
[ -n "$miss" ] && echo "WARNING: not installed:$miss (sudo apt install batctl iw iputils-arping rfkill)"
modinfo batman-adv >/dev/null 2>&1 || echo "WARNING: batman-adv kernel module not found: the mesh won't start"
echo batman-adv | sudo tee /etc/modules-load.d/batman-adv.conf >/dev/null
sudo install -m 755 $HERE/rover_mesh_start.sh /usr/local/sbin/mesh-start
sudo install -m 755 $HERE/rover_mesh_stop.sh  /usr/local/sbin/mesh-stop
sudo install -m 644 $HERE/mesh-node.service $U
echo "NODE_IP=$NODE_IP" | sudo tee /etc/default/mesh-node >/dev/null
sudo systemctl daemon-reload && sudo systemctl enable mesh-node.service
systemctl is-enabled mesh-node.service
echo "Installed. The mesh ($NODE_IP) starts at the NEXT boot. Laptop: start its mesh first."
