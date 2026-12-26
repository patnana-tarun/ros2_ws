#!/bin/bash
# MAP-FIRST SEND QUEUE on a mesh node (meant for the RELAY, nodepi1 192.168.123.4). Software only, undo any time.
#   ./mesh_prio.sh apply     replace the Wi-Fi send queue (default fq_codel) with 3 strict-priority bands:
#        band 0 (sent first): MAP frames (BATMAN frames over 1000 bytes: only map pieces are that big)
#                             + BATMAN route messages (OGM, tiny; if they wait, routes and TQ break)
#                             map frames are also tagged Wi-Fi priority 5 (video class) for the driver
#        band 1: everything else (TF, DDS acks/heartbeats, ping ...)
#        each band is a plain FIFO: no early drops (fq_codel dropped 39 026 frames on this relay on
#        24 Dec, it drops anything that waits > 5 ms); a frame is dropped only when its band is full
#   ./mesh_prio.sh status    queues + how many frames each rule matched + drops per band
#   ./mesh_prio.sh remove    back to the system default queue (fq_codel)
# Not kept over a reboot or a mesh restart of wlan0: run apply again. On the Pi Zero node (192.168.123.3) the
# mesh start does it (/usr/local/sbin/mesh-prio = this script, called by mesh-start as root).
# Effect: maps leave the relay before TF; TF waits behind a map burst (~9 frames) -> TF latency goes up a bit
# while a map is sent; on a weak link TF is what waits / drops first. It does not add capacity.
set -u
IF=${PRIO_IF:-wlan0}
SUDO=sudo; [ "$(id -u)" = 0 ] && SUDO=          # as root (mesh-start at boot) no sudo needed
TC=$(command -v tc || echo /usr/sbin/tc)          # /usr/sbin is not in a normal user's PATH on Raspbian
MAP_MIN=${MAP_MIN:-1000}          # bytes: BATMAN frames bigger than this are map pieces
L0=${L0:-500}; L1=${L1:-200}      # queue lengths (frames) of band 0 / band 1
case "${1:-}" in
apply)
  $SUDO modprobe -a sch_prio cls_basic em_meta em_cmp act_skbedit 2>/dev/null
  $SUDO $TC qdisc replace dev $IF root handle 1: prio bands 3 priomap 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1 || exit 1
  $SUDO $TC qdisc replace dev $IF parent 1:1 handle 10: pfifo limit $L0
  $SUDO $TC qdisc replace dev $IF parent 1:2 handle 20: pfifo limit $L1
  $SUDO $TC qdisc replace dev $IF parent 1:3 handle 30: pfifo limit 100
  # BATMAN ethertype 0x4305. Rule 1: big frame = map piece -> band 0, Wi-Fi priority 5
  $SUDO $TC filter add dev $IF parent 1: protocol 0x4305 prio 1 basic match "meta(pkt_len gt $MAP_MIN)" \
       classid 1:1 action skbedit priority 5 || { echo "map rule failed"; exit 1; }
  # Rule 2: BATMAN OGM (packet type 0 right after the 14-byte Ethernet header) -> band 0
  $SUDO $TC filter add dev $IF parent 1: protocol 0x4305 prio 2 basic match "cmp(u8 at 14 layer link eq 0)" \
       classid 1:1 || { echo "OGM rule failed"; exit 1; }
  echo "map-first queue ON for $IF (band 0: maps > $MAP_MIN B + OGM, limit $L0; band 1: rest, limit $L1)"
  "$0" status ;;
status)
  $TC -s qdisc show dev $IF | grep -E '^qdisc|Sent|backlog'
  echo "--- rules (Sent = frames matched):"; $TC -s filter show dev $IF 2>/dev/null | grep -E 'basic|meta|cmp|Sent|skbedit' ;;
remove)
  $SUDO $TC qdisc del dev $IF root 2>/dev/null
  echo "back to the default queue:"; $TC qdisc show dev $IF ;;
*) sed -n 2,14p "$0" ;;
esac
