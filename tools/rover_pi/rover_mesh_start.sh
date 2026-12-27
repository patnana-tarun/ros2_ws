#!/bin/bash
# BATMAN-adv mesh on the EXPLORER ROVER's Pi 4 (192.168.123.2). Copy of ~/demo_com/pi4-node/start-mesh.sh
# (the relay's boot script) with the rover's address. Joins the same IBSS cell as the laptop (192.168.123.1).
# install_mesh_boot.sh installs it as /usr/local/sbin/mesh-start (mesh-node.service runs it at boot).
#
# Usage:  sudo mesh-start [NODE_IP]             default 192.168.123.4
#         mesh-start --boot NODE_IP             used by mesh-node.service: waits until the mesh cell is seen
#         default 192.168.123.2 here
# Undo:   sudo mesh-stop
#
# Node addresses (keep unique):
#   Laptop .1 | this rover Pi 4 .2 | Pi Zero 2W .3 | Pi 4 relay .4      (all 192.168.123.x/24)
#
# Running this over SSH (on wlan0 or bat0) drops that session. The script notices, detaches itself,
# logs to /tmp/start-mesh.log and keeps going. Reconnect from the laptop:  ssh fyp@NODE_IP

set -u

# --- Must match every other node ---
MESH_ID="robot-mesh"
FREQ="2412"                  # 2.4 GHz channel 1
ROUTING_ALGO="BATMAN_IV"
REG_DOMAIN="IN"
# brcmfmac (the Pi's Wi-Fi) does not merge IBSS cells, so it must join the existing cell's BSSID.
# The script scans for it; this is only used if the scan finds no robot-mesh cell.
# Laptop: `iw dev wlp0s20f3 link` shows "Joined IBSS <bssid>". It changes when the laptop restarts its mesh.
FALLBACK_BSSID="f2:60:c5:80:e9:ff"

# --- This node ---
IFACE="wlan0"
NODE_IP="192.168.123.2"
BOOT=0
for a in "$@"; do
    case "$a" in
        --boot) BOOT=1 ;;
        "")     ;;                  # empty NODE_IP from the service's environment file
        *)      NODE_IP="$a" ;;
    esac
done
PREFIX="24"
LAPTOP_IP="192.168.123.1"    # also the time source: chrony on the laptop serves 192.168.123.0/24
LOG="/tmp/start-mesh.log"

die() { echo "ERROR: $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || exec sudo "$0" "$@"

# --- Detach if we are being run over an SSH session that this script is about to cut ---
if [ -z "${MESH_DETACHED:-}" ] && [ "$BOOT" -eq 0 ]; then
    for dev in "$IFACE" bat0; do
        dev_ip=$(ip -4 -o addr show dev "$dev" 2>/dev/null | awk '{split($4, a, "/"); print a[1]}')
        if [ -n "$dev_ip" ] && ss -Htn state established "( sport = :22 )" | grep -q "$dev_ip:22"; then
            echo "SSH session runs over $dev and will drop. Continuing in the background."
            echo "Log: $LOG    Reconnect in ~45 s with:  ssh ${SUDO_USER:-fyp}@$NODE_IP"
            MESH_DETACHED=1 setsid nohup "$0" "$@" >"$LOG" 2>&1 </dev/null &
            exit 0
        fi
    done
fi

# --- Preflight ---
command -v iw >/dev/null || die "iw is not installed (sudo apt install -y iw)"
[ -e "/sys/class/net/$IFACE" ] || die "no $IFACE interface"
phy=$(basename "$(readlink -f "/sys/class/net/$IFACE/phy80211")")
iw phy "$phy" info | awk '/Supported interface modes/ {f=1; next} f && /^[ \t]+\* / {print; next} f {exit}' \
    | grep -q IBSS || die "$IFACE ($phy) does not support IBSS (ad-hoc) mode"
modprobe batman-adv || die "batman-adv kernel module not available"

echo "Configuring BATMAN-adv mesh on Pi 4 ($NODE_IP)..."

# 1. Take wlan0 away from netplan's wpa_supplicant (Ubuntu Server), NetworkManager and wpa_supplicant
systemctl stop "netplan-wpa-$IFACE.service" 2>/dev/null || true
if systemctl is-active -q NetworkManager; then
    nmcli device set "$IFACE" managed no 2>/dev/null || true
fi
systemctl stop wpa_supplicant 2>/dev/null || true
pkill wpa_supplicant 2>/dev/null || true

# 2. Raspberry Pi OS soft-blocks Wi-Fi until a country is set
rfkill unblock wifi 2>/dev/null || true
iw reg set "$REG_DOMAIN" 2>/dev/null || true

# 3. Remove any previous mesh and flush stale addresses
if [ -e /sys/class/net/bat0 ]; then
    ip link set dev bat0 down 2>/dev/null || true
    ip link set dev "$IFACE" nomaster 2>/dev/null || true
    ip link del dev bat0 2>/dev/null || true
fi
ip link set dev "$IFACE" down
ip addr flush dev "$IFACE"

# 4. Find the mesh cell's BSSID (strongest robot-mesh IBSS beacon), scanning in managed mode
iw dev "$IFACE" set type managed 2>/dev/null || true
ip link set dev "$IFACE" up
bssid=""
tries=3
[ "$BOOT" -eq 1 ] && tries=100000   # at boot, keep scanning until the laptop's cell exists
for i in $(seq 1 "$tries"); do
    [ "$BOOT" -eq 1 ] && [ $((i % 30)) -eq 0 ] && echo "  still no $MESH_ID cell after $((i * 2)) s, scanning..."
    bssid=$(iw dev "$IFACE" scan freq "$FREQ" ssid "$MESH_ID" 2>/dev/null | awk -v ssid="$MESH_ID" '
        /^BSS /         { b = substr($2, 1, 17); sig = -999; ibss = 0 }
        /capability:/   { ibss = ($0 ~ /IBSS/) }
        /signal:/       { sig = $2 + 0 }
        $1 == "SSID:" && $2 == ssid && ibss && (found == "" || sig > best) { best = sig; found = b }
        END             { if (found != "") print found }')
    [ -n "$bssid" ] && break
    sleep 2
done
if [ -n "$bssid" ]; then
    echo "Found mesh cell $bssid."
else
    bssid="$FALLBACK_BSSID"
    echo "WARNING: no $MESH_ID cell seen (is the laptop's mesh up?). Using fallback BSSID $bssid."
fi
ip link set dev "$IFACE" down

# 5. Switch to IBSS (ad-hoc) and join that cell
iw dev "$IFACE" set type ibss || die "could not set $IFACE to IBSS"
ip link set dev "$IFACE" up
iw dev "$IFACE" set power_save off 2>/dev/null || true  # brcmfmac power save drops mesh frames
iw dev "$IFACE" ibss join "$MESH_ID" "$FREQ" fixed-freq "$bssid" \
    || die "could not join IBSS $MESH_ID ($bssid) on $FREQ MHz"

# 6. Create bat0 with the same routing algorithm as the other nodes
echo "$ROUTING_ALGO" > /sys/module/batman_adv/parameters/routing_algo 2>/dev/null || true
if ! ip link add name bat0 type batadv 2>/dev/null; then
    command -v batctl >/dev/null || die "could not create bat0 (install batctl)"
fi
if command -v batctl >/dev/null; then
    batctl meshif bat0 if add "$IFACE" || die "could not add $IFACE to bat0"
else
    ip link set dev "$IFACE" master bat0 || die "could not add $IFACE to bat0"
fi
# Fixed bat0 MAC (wlan0's with the locally-administered bit set). A new bat0 otherwise gets a random
# MAC on every run, and the other nodes keep sending to the old one until their ARP entries expire.
wlan_mac=$(cat "/sys/class/net/$IFACE/address")
bat_mac=$(printf '%02x' $(( 0x${wlan_mac%%:*} | 0x02 )))${wlan_mac#??}
ip link set dev bat0 address "$bat_mac" 2>/dev/null || true
ip link set dev bat0 up
ip link set dev bat0 mtu 1468   # 1500 - 32 B BATMAN header: no BATMAN fragmentation (Pi Wi-Fi max MTU is 1500)

# 7. Static address on bat0 (refuse if another node already has it)
# (iputils arping only: the other arping package inverts the exit code)
if arping -V 2>&1 | grep -q iputils && ! arping -D -q -I bat0 -c 2 "$NODE_IP" >/dev/null 2>&1; then
    die "$NODE_IP is already used on the mesh; pick another (sudo ./start-mesh.sh 192.168.123.X)"
fi
ip addr add "$NODE_IP/$PREFIX" dev bat0 || die "could not assign $NODE_IP/$PREFIX to bat0"
# Gratuitous ARP so the other nodes update their cached MAC for NODE_IP straight away
if arping -V 2>&1 | grep -q iputils; then arping -U -q -c 2 -I bat0 "$NODE_IP" >/dev/null 2>&1 || true; fi

# 8. Wait for the laptop to show up on the mesh. A new bat0 starts with an empty originator table, so
#    BATMAN IV has to rebuild the link quality (TQ) from OGMs sent once a second: 30-95 s in tests.
echo "Waiting for laptop $LAPTOP_IP on the mesh (BATMAN routes take 30-90 s to build)..."
laptop_up=0
start=$SECONDS
next_report=15
while [ $((SECONDS - start)) -lt 120 ]; do
    if ping -c1 -W1 "$LAPTOP_IP" >/dev/null 2>&1; then laptop_up=1; break; fi
    if [ $((SECONDS - start)) -ge "$next_report" ]; then
        tq=$(batctl meshif bat0 o 2>/dev/null | awk '/\*/ {gsub(/[()]/, "", $0); print $4; exit}')
        echo "  still waiting ($((SECONDS - start)) s, best TQ ${tq:-none}/255)..."
        next_report=$((next_report + 15))
    fi
    sleep 1
done
if [ "$laptop_up" -eq 1 ]; then
    echo "Laptop reachable after $((SECONDS - start)) s."
else
    echo "WARNING: laptop $LAPTOP_IP not reachable after 120 s. Is its mesh up? (laptop: ~/demo_com/start-mesh.sh)"
fi

# 9. Sync the clock from the laptop (the Pi 4 has no RTC)
synced=0
if systemctl is-active -q chrony; then
    chronyc add server "$LAPTOP_IP" iburst minpoll 2 maxpoll 4 >/dev/null 2>&1 || true
    chronyc online >/dev/null
    chronyc burst 4/4 >/dev/null
    sleep 10
    chronyc makestep >/dev/null
    chronyc waitsync 10 0.1 0 2 >/dev/null && synced=1
elif systemctl cat systemd-timesyncd >/dev/null 2>&1; then
    # Runtime drop-in under /run: gone on reboot, removed by stop-mesh.sh
    mkdir -p /run/systemd/timesyncd.conf.d
    printf '[Time]\nNTP=%s\n' "$LAPTOP_IP" > /run/systemd/timesyncd.conf.d/mesh.conf
    timedatectl set-ntp true
    systemctl restart systemd-timesyncd
    # NTPSynchronized may still be "yes" from an earlier sync, so wait for a reply from the laptop itself.
    # If the laptop isn't reachable yet, don't wait: timesyncd keeps retrying and syncs once it is.
    [ "$laptop_up" -eq 1 ] && tries=30 || tries=0
    for _ in $(seq 1 "$tries"); do
        addr=$(timedatectl show-timesync -p ServerAddress --value 2>/dev/null)
        msg=$(timedatectl show-timesync -p NTPMessage --value 2>/dev/null)
        if [ "$addr" = "$LAPTOP_IP" ] && echo "$msg" | grep -q "Ignored=no" \
           && ! echo "$msg" | grep -q "PacketCount=0"; then
            synced=1; break
        fi
        sleep 1
    done
else
    echo "WARNING: neither chrony nor systemd-timesyncd found."
fi
[ "$synced" -eq 1 ] && echo "Clock synced to laptop: $(date)" \
                    || echo "WARNING: clock not synced yet ($(date)); timesyncd retries. Check: timedatectl timesync-status"

# --- Summary ---
echo
iw dev "$IFACE" link | head -1
ip -br addr show dev bat0
if command -v batctl >/dev/null; then batctl meshif bat0 n 2>/dev/null; fi
echo "BATMAN-adv mesh started on bat0 ($NODE_IP)."
