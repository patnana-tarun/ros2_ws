#!/bin/bash
# Fast DDS discovery server ON THE PI, for laptop control and viewing (sourced by mapping_start.sh,
# explore_start.sh and rover_supervisor.py's start; 2026-12-21).   Usage: source server_up.sh MODE
#   MODE mesh    -> BATMAN-adv: 192.168.123.2 on bat0 (sudo ~/demo_com/start-mesh.sh first)
#   MODE server  -> this Pi's Wi-Fi address (hotspot)
# Writes logs/server_ip (env.sh builds ROS_DISCOVERY_SERVER and the SUPER_CLIENT profile from it) and starts
# the server on that address unless one already listens there. A server left on another address (the
# network changed) is replaced. Sets SERVER_OK=1 on success.
_HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd); SERVER_OK=0
source /opt/ros/jazzy/setup.bash
case "$1" in
  mesh)   SRV=$(ip -4 -o addr show bat0 2>/dev/null | grep -oE '192\.168\.123\.[0-9]+' | head -1)
          [ -n "$SRV" ] || echo "NO MESH: bat0 has no 192.168.123.x address (run ~/demo_com/start-mesh.sh)" ;;
  server) SRV=$(ip -4 -o addr show wlan0 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1)
          [ -n "$SRV" ] || echo "NO WI-FI: wlan0 has no IPv4 address" ;;
  *)      SRV=""; echo "server_up.sh: MODE must be mesh or server" ;;
esac
if [ -n "$SRV" ]; then
  echo $SRV > $_HERE/logs/server_ip
  OLD=$(pgrep -af "fast-discovery-server -i 0 -l" | grep -v pgrep | head -1)
  if [ -n "$OLD" ] && ! echo "$OLD" | grep -q -- "-l $SRV "; then
    echo "discovery server: on another address, restarting ($OLD)"
    pkill -TERM -f "fast-discovery-server -i 0 -l" ; sleep 1
  fi
  if pgrep -f "fast-discovery-server -i 0 -l $SRV " >/dev/null; then
    echo "discovery server: already running on $SRV:11811"; SERVER_OK=1
  else
    setsid nohup fastdds discovery -i 0 -l $SRV -p 11811 > $_HERE/logs/discovery_server.log 2>&1 < /dev/null &
    for _i in $(seq 1 20); do sleep 0.5; ss -uln | grep -qE "$SRV:11811\b" && { SERVER_OK=1; break; }; done
    [ $SERVER_OK = 1 ] && echo "discovery server: started on $SRV:11811" \
      || echo "discovery server FAILED: $_HERE/logs/discovery_server.log"
  fi
fi
