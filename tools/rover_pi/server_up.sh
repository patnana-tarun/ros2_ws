#!/bin/bash
# Fast DDS discovery server ON THE PI on the mesh (bat0 192.168.123.2:11811), for laptop control and viewing.
# Sourced by mapping_start.sh --mesh, explore_start.sh --mesh and rover_supervisor.py.  Usage: source server_up.sh
# Mesh only (2026-12-21, the user's choice: no hotspot modes). Sets SERVER_OK=1 on success.
_HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd); SERVER_OK=0; SRV=192.168.123.2
source /opt/ros/jazzy/setup.bash
if ! ip -4 -o addr show bat0 2>/dev/null | grep -q "$SRV/"; then
  echo "NO MESH: bat0 has no $SRV (run sudo ~/demo_com/start-mesh.sh)"
elif pgrep -f "fast-discovery-server -i 0 -l $SRV " >/dev/null; then
  echo "discovery server: already running on $SRV:11811"; SERVER_OK=1
else
  setsid nohup fastdds discovery -i 0 -l $SRV -p 11811 > $_HERE/logs/discovery_server.log 2>&1 < /dev/null &
  for _i in $(seq 1 20); do sleep 0.5; ss -uln | grep -qE "$SRV:11811\b" && { SERVER_OK=1; break; }; done
  [ $SERVER_OK = 1 ] && echo "discovery server: started on $SRV:11811" \
    || echo "discovery server FAILED: $_HERE/logs/discovery_server.log"
fi
