#!/bin/bash
# NODE CAPTURE - run on ANY mesh node (rover Pi, relay nodepi1, laptop). Records every frame on the node's mesh
# Wi-Fi (headers only) + 1 row/s of counters, to see where packets are lost. Nothing here changes the network.
# Normally started for all nodes at once by mesh_capture.sh (laptop); alone:
#   ./node_capture.sh start NAME    -> ~/relay_logs/NAME/  cap_*.pcap (new file every 5 min), counters.csv, meta.txt
#   ./node_capture.sh stop          stops both (by their saved PIDs), adds the final counters to meta.txt
#   ./node_capture.sh status        one line: running or not, folder, size, counter rows
# Capture tool: tcpdump via passwordless sudo (Pis); else dumpcap (laptop: wireshark group, no password).
# Mesh Wi-Fi: wlan0, or the laptop's wlp0s20f3 (set NODE_IF to override).
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
IF=${NODE_IF:-$( [ -e /sys/class/net/wlan0 ] && echo wlan0 || echo wlp0s20f3 )}
BASE=$HOME/relay_logs
ROVER_MAC=${ROVER_MAC:-2c:cf:67:34:1d:9c}     # rover Pi wlan0
LAPTOP_MAC=${LAPTOP_MAC:-28:a4:4a:ac:3c:1c}   # laptop wlp0s20f3
CUR=$BASE/current
SNAP=300                                      # bytes kept per frame: all headers + the start of the data
export PATH=$PATH:/usr/sbin:/sbin
mkdir -p $BASE

alive() { [ -n "${1:-}" ] && kill -0 "$1" 2>/dev/null || { [ -n "${1:-}" ] && sudo -n kill -0 "$1" 2>/dev/null; }; }
meta() {
  echo "### $1 $(date '+%F %T.%N')"
  echo "host=$(hostname) iface=$IF self_mac=$(cat /sys/class/net/$IF/address) rover_mac=$ROVER_MAC laptop_mac=$LAPTOP_MAC tool=${TOOL:-}"
  echo "mtu_$IF=$(cat /sys/class/net/$IF/mtu) mtu_bat0=$(cat /sys/class/net/bat0/mtu 2>/dev/null)"
  tc -s qdisc show dev $IF
  sudo -n batctl n 2>&1; sudo -n batctl o 2>&1; sudo -n batctl s 2>&1 | grep -E 'forward|frag|^\s*(rx|tx):'
  chronyc tracking 2>/dev/null | grep -E 'Reference|System time'
  timedatectl timesync-status 2>/dev/null | grep -E 'Server|Offset'
}

case "${1:-}" in
start)
  NAME=${2:-cap_$(date +%Y%m%d_%H%M%S)}
  if [ -f $CUR ] && alive "$(cat $(cat $CUR)/capture.pid 2>/dev/null)"; then
    echo "$(hostname): ALREADY RECORDING $(cat $CUR) (stop it first)"; exit 1; fi
  D=$BASE/$NAME; mkdir -p $D
  if sudo -n tcpdump --version >/dev/null 2>&1; then
    TOOL=tcpdump
    # -U write each frame at once; -G 300 new file every 5 min; names must end in .pcap (Ubuntu AppArmor rule)
    sudo -n setsid nohup tcpdump -i $IF -s $SNAP -n -U -Z $USER -G 300 -w "$D/cap_%Y%m%d_%H%M%S.pcap" \
      > $D/capture.log 2>&1 < /dev/null &
    sleep 2
    P=$(pgrep -f "^tcpdump -i $IF -s $SNAP -n -U -Z $USER -G 300 -w $D/" | head -1)
  elif command -v dumpcap >/dev/null; then
    TOOL=dumpcap
    # -P classic pcap (the analyzer reads pcap), -b duration:300 new file every 5 min
    setsid nohup dumpcap -i $IF -s $SNAP -P -q -b duration:300 -w "$D/cap.pcap" > $D/capture.log 2>&1 < /dev/null &
    P=$!
    sleep 2
  else
    echo "$(hostname): no capture tool (tcpdump with passwordless sudo, or dumpcap)"; exit 1
  fi
  meta start > $D/meta.txt 2>&1
  if ! alive "$P"; then echo "$(hostname): $TOOL did not start:"; cat $D/capture.log; exit 1; fi
  echo $P > $D/capture.pid
  setsid nohup python3 -u $HERE/relay_counters.py $D/counters.csv $ROVER_MAC $LAPTOP_MAC $IF \
    > $D/counters.log 2>&1 < /dev/null &
  echo $! > $D/counters.pid
  echo $D > $CUR
  sleep 1
  alive "$(cat $D/counters.pid)" || { echo "$(hostname): counters did not start:"; cat $D/counters.log; }
  echo "$(hostname): RECORDING $IF with $TOOL -> $D" ;;
stop)
  [ -f $CUR ] || { echo "$(hostname): not recording"; exit 0; }
  D=$(cat $CUR); P=$(cat $D/capture.pid 2>/dev/null); C=$(cat $D/counters.pid 2>/dev/null)
  TOOL=$(grep -o 'tool=[a-z]*' $D/meta.txt | head -1 | cut -d= -f2)
  [ -n "$P" ] && { kill -INT $P 2>/dev/null || sudo -n kill -INT $P 2>/dev/null; }
  alive "$C" && kill -TERM $C
  for i in $(seq 1 10); do alive "$P" || alive "$C" || break; sleep 0.5; done
  alive "$P" && { kill -TERM $P 2>/dev/null || sudo -n kill -TERM $P; }
  meta stop >> $D/meta.txt 2>&1
  rm -f $CUR $D/capture.pid $D/counters.pid
  echo "$(hostname): STOPPED $D  $(ls $D/*.pcap 2>/dev/null | wc -l) pcap, $(du -sh $D | cut -f1); $(grep -iE 'received by filter|dropped by kernel|Packets captured|Packets received/dropped' $D/capture.log | tr '\n' ' ')" ;;
status)
  if [ -f $CUR ]; then D=$(cat $CUR)
    alive "$(cat $D/capture.pid 2>/dev/null)" && c=running || c=NOT-running
    alive "$(cat $D/counters.pid 2>/dev/null)" && k=running || k=NOT-running
    echo "$(hostname): capture $c, counters $k, $D $(du -sh $D | cut -f1), rows=$(($(wc -l < $D/counters.csv 2>/dev/null || echo 1)-1))"
  else echo "$(hostname): not recording"; fi ;;
*) sed -n 2,9p "$0" ;;
esac
