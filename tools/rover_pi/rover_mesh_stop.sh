#!/bin/bash
# Leave the BATMAN-adv mesh and give wlan0 back to normal Wi-Fi on the rover's Pi 4.
# Copy of ~/demo_com/pi4-node/stop-mesh.sh. Undoes rover_mesh_start.sh. install_mesh_boot.sh installs it
# as /usr/local/sbin/mesh-stop.
#
# Usage:  sudo mesh-stop
#
# Running this over SSH on bat0 drops that session. The script notices, detaches itself, logs to
# /tmp/stop-mesh.log and keeps going. Reconnect once the Pi is back on your normal Wi-Fi.

set -u

IFACE="wlan0"
LOG="/tmp/stop-mesh.log"

[ "$(id -u)" -eq 0 ] || exec sudo "$0" "$@"

# --- Detach if we are being run over an SSH session that uses bat0 ---
if [ -z "${MESH_DETACHED:-}" ]; then
    bat_ip=$(ip -4 -o addr show dev bat0 2>/dev/null | awk '{split($4, a, "/"); print a[1]}')
    if [ -n "$bat_ip" ] && ss -Htn state established "( sport = :22 )" | grep -q "$bat_ip:22"; then
        echo "SSH session runs over bat0 and will drop. Continuing in the background (log: $LOG)."
        MESH_DETACHED=1 setsid nohup "$0" "$@" >"$LOG" 2>&1 </dev/null &
        exit 0
    fi
fi

echo "Leaving the mesh and restoring normal Wi-Fi..."

# 1. Remove bat0
if [ -e /sys/class/net/bat0 ]; then
    ip link set dev bat0 down 2>/dev/null || true
    if command -v batctl >/dev/null; then
        batctl meshif bat0 if del "$IFACE" 2>/dev/null || true
    fi
    ip link set dev "$IFACE" nomaster 2>/dev/null || true
    ip link del dev bat0 2>/dev/null || true
fi

# 2. Back to managed (station) mode
ip link set dev "$IFACE" down 2>/dev/null || true
ip addr flush dev "$IFACE" 2>/dev/null || true
iw dev "$IFACE" set type managed
ip link set dev "$IFACE" up

# 3. Stop using the laptop as the time server (back to the Debian NTP pool)
if [ -e /run/systemd/timesyncd.conf.d/mesh.conf ]; then
    rm -f /run/systemd/timesyncd.conf.d/mesh.conf
    systemctl restart systemd-timesyncd 2>/dev/null || true
fi

# 4. Hand wlan0 back to netplan (Ubuntu Server), which restarts its own wpa_supplicant
systemctl reset-failed "netplan-wpa-$IFACE.service" wpa_supplicant 2>/dev/null || true
if systemctl is-enabled -q NetworkManager 2>/dev/null; then
    systemctl start wpa_supplicant 2>/dev/null || true
    nmcli device set "$IFACE" managed yes 2>/dev/null || true
    systemctl restart NetworkManager
fi
netplan apply

echo "Wi-Fi restored from netplan. Check with: ip -br addr show $IFACE"
echo "The mesh still starts at next boot unless you run: sudo systemctl disable mesh-node"
