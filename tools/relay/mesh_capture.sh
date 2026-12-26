#!/bin/bash
# ONE COMMAND for the whole mesh path (run on the LAPTOP): records on the ROVER, the RELAYS and the LAPTOP at once.
#   Relays: "relay" = nodepi1 (Pi 4, 192.168.123.4), "zero" = node1 (Pi Zero 2 W, 192.168.123.3).
#   ./mesh_capture.sh start [name]   brings the scripts on every Pi up to date (copies them when they differ),
#                                    turns each relay's map-first queue on if it is off (lost at every reboot),
#                                    then starts node_capture.sh on rover, relays and laptop with the same name.
#                                    A relay that can't be reached is SKIPPED (warning); the rover is required.
#   ./mesh_capture.sh status         one line per node
#   ./mesh_capture.sh stop           stops all, copies them to ~/ros2_ws/data/relay/<name>/{rover,relay,zero,laptop}
#                                    and runs mesh_path.py (where each map / TF frame was lost, per relay)
# Only records: does not start the rover stack and does not move the rover. Start the stream separately.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
ROVER=${ROVER:-fyp@192.168.123.2}
RELAY=${RELAY:-nodepi1@192.168.123.4}
ZERO=${ZERO:-node1@192.168.123.3}
DATA=$HOME/ros2_ws/data/relay
SSH="ssh -o ConnectTimeout=8 -o ServerAliveInterval=3 -o ServerAliveCountMax=3 -o BatchMode=yes"
FILES="node_capture.sh relay_counters.py mesh_prio.sh"
STATE=$HOME/relay_logs/mesh_capture.name      # line 1: recording name, line 2: Pi nodes that were started
mkdir -p $HOME/relay_logs $DATA

host_of() { case $1 in rover) echo $ROVER ;; relay) echo $RELAY ;; zero) echo $ZERO ;; esac; }

deploy() {   # bring ~/relay_tools on a Pi up to date: copy the scripts when they differ from the laptop's
  local h=$1 want raw rc
  want=$(cd $HERE && md5sum $FILES | awk '{print $1}' | tr '\n' ' ')
  raw=$($SSH $h "cd ~/relay_tools 2>/dev/null && md5sum $FILES 2>/dev/null"); rc=$?
  [ $rc = 255 ] && return 1                                   # not reachable
  if [ "$want" != "$(echo "$raw" | awk '{print $1}' | tr '\n' ' ')" ]; then
    $SSH $h 'mkdir -p ~/relay_tools' && (cd $HERE && scp -q -o ConnectTimeout=8 $FILES $h:relay_tools/) \
      && $SSH $h 'chmod +x ~/relay_tools/*' && echo "$h: scripts updated" || return 1
  else
    echo "$h: scripts already up to date"
  fi
}

case "${1:-}" in
start)
  NAME=${2:-mesh}_$(date +%Y%m%d_%H%M%S)
  [ -f $STATE ] && { echo "already recording $(head -1 $STATE): ./mesh_capture.sh stop first"; exit 1; }
  deploy $ROVER || { echo "cannot reach the rover $ROVER"; exit 1; }
  started="rover"
  for n in relay zero; do
    h=$(host_of $n)
    if ! deploy $h; then echo "WARNING: $n ($h) not reachable - SKIPPED, it won't be recorded"; continue; fi
    # map-first queue on every relay (user's choice, 24 Dec): lost at every relay reboot, so put it back here
    $SSH $h "/usr/sbin/tc qdisc show dev wlan0 | grep -q '^qdisc prio 1: root' && echo '$n: map-first queue already ON' \
             || { ~/relay_tools/mesh_prio.sh apply >/dev/null && echo '$n: map-first queue was OFF -> ON now'; }"
    started="$started $n"
  done
  ok=1
  for n in $started; do $SSH $(host_of $n) "~/relay_tools/node_capture.sh start $NAME" || ok=0; done
  $HERE/node_capture.sh start $NAME || ok=0
  printf '%s\n%s\n' "$NAME" "$started" > $STATE
  [ $ok = 1 ] && echo "ALL RECORDING ($started laptop): $NAME   (stop: $0 stop)" \
             || echo "NOT ALL STARTED - check above; '$0 stop' stops what is running" ;;
status)
  [ -f $STATE ] && echo "recording: $(head -1 $STATE)  nodes: $(sed -n 2p $STATE) laptop" || echo "mesh_capture: not recording"
  for n in rover relay zero; do
    $SSH $(host_of $n) '~/relay_tools/node_capture.sh status' 2>&1 | sed "s/^/$(printf '%-6s' $n) /"
  done
  $HERE/node_capture.sh status | sed 's/^/laptop /' ;;
stop)
  NAME=$(head -1 $STATE 2>/dev/null || echo '')
  NODES=$(sed -n 2p $STATE 2>/dev/null); NODES=${NODES:-rover relay zero}
  fail=""
  for n in $NODES; do
    # ssh exit 255 = node not reachable (mesh down): its capture is STILL RUNNING
    out=$($SSH $(host_of $n) '~/relay_tools/node_capture.sh stop' 2>&1); rc=$?
    echo "$out" | sed "s/^/$(printf '%-6s' $n) /"
    [ $rc = 255 ] && fail="$fail $n"
  done
  $HERE/node_capture.sh stop | sed 's/^/laptop /'
  if [ -n "$fail" ]; then
    echo "COULD NOT REACH:$fail - its capture is STILL RECORDING. Run '$0 stop' again when the mesh is back."
    exit 1                                    # state kept: the next stop finishes the job and copies
  fi
  rm -f $STATE
  [ -n "$NAME" ] || exit 0
  OUT=$DATA/$NAME; mkdir -p $OUT
  for n in $NODES; do
    scp -q -r -o ConnectTimeout=8 $(host_of $n):relay_logs/$NAME $OUT/$n 2>/dev/null || echo "could not copy the $n's files"
  done
  cp -r $HOME/relay_logs/$NAME $OUT/laptop
  echo "copied -> $OUT"
  python3 $HERE/mesh_path.py $OUT ;;
*) sed -n 2,11p "$0" ;;
esac
