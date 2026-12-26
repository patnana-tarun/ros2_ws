RELAY NODE TOOLS  relays: relay = nodepi1 (Pi 4, ssh nodepi1@192.168.123.4)
                          zero  = node1   (Pi Zero 2 W, ssh node1@192.168.123.3)
Master copy: ~/ros2_ws/tools/relay/ on the laptop. On the Pis: ~/relay_tools/
Deploy: automatic, keeps every Pi up to date (mesh_capture.sh start copies node_capture.sh, relay_counters.py,
        mesh_prio.sh to ~/relay_tools on the rover, relay and zero when they differ from the laptop's)

1. RECORD the whole path, ONE command on the laptop (rover, both relays and laptop at once;
   a relay that is off is skipped with a WARNING, the rover is required):
     ~/ros2_ws/tools/relay/mesh_capture.sh start [name]     before the stream starts
     ~/ros2_ws/tools/relay/mesh_capture.sh status           one line per node: capture / counters running, size, rows
     ~/ros2_ws/tools/relay/mesh_capture.sh stop             stops all, copies them to 
                                                             ~/ros2_ws/data/relay/<name>_<stamp>/{rover,relay,zero,laptop}
                                                             and runs mesh_path.py
   It only records: start the rover stream separately (e.g. rover_teleop.py mapping + mesh_collect.sh start).
   Each node runs node_capture.sh (tcpdump via sudo on the Pis, dumpcap on the laptop: no password), headers
   only (300 bytes/frame), + relay_counters.py 1 row/s (queue drops, BATMAN counters, TQ).
   OK when: "ALL RECORDING (rover relay zero laptop)" at start; status sizes and rows grow; at stop "0 packets dropped by kernel".

2. ANALYSE (run by stop; again any time):
     ~/ros2_ws/tools/relay/mesh_path.py ~/ros2_ws/data/relay/<folder> [--from HH:MM:SS --to HH:MM:SS]
   Follows every frame rover -> relay or zero -> laptop (and back) by its bytes, through the relay BATMAN picked
   as next hop ("next hop" line, "via relay / via zero" lines with per-relay delays), and says per type (map, tf_data,
   dds_ctrl = DDS acks/heartbeats, dds_discovery): OK / LOST hop 1 (air, rover -> relay) / DROP relay (its queue)
   / LOST hop 2 (air, relay -> laptop); delays per hop; MAP MESSAGES lost (one lost frame = map lost);
   per minute. Files: path_frames.csv (every frame), path_maps.csv (every map message).
   Only the relay's capture:  relay_analyze.py <folder>/relay   (received / passed on / wait in the relay).
   Wi-Fi retries are invisible (inside the driver): a frame is lost on the air only when all retries failed.
   The map is DDS writer ...1403 (a user writer); ...c2/c3 writers are discovery.

3. MAP-FIRST QUEUE (on each relay, turned on by mesh_capture.sh start; not kept over a reboot: apply again):
     ~/relay_tools/mesh_prio.sh apply | status | remove
   band 0 (first): BATMAN frames > 1000 B (= map pieces) + BATMAN route messages; band 1: TF and the rest.
   Plain FIFO queues: no fq_codel early drops (fq_codel dropped 39 026 frames on this relay on 24 Dec).
   OK when: status shows the map rule's "Sent" count going up while maps stream.
   Trade-off: TF waits behind a map burst (~22 frames for a 31 KB map) -> TF latency up while a map is sent; no extra capacity.

4. bat0 MTU 1468 (all nodes, in start-mesh.sh since 24 Dec): IP packet + 32 B BATMAN header = 1500 = the Pi
   Wi-Fi maximum (brcmfmac cannot do 1532) -> BATMAN no longer cuts each frame in two: a 12.5 KB map is
   ~9 frames instead of ~17. Check: "sudo batctl s | grep frag_tx" on the rover stays flat while maps stream.
