ROVER TESTS ON THE PI  (~/rover_tests on the Pi, master copy: laptop ~/ros2_ws/tools/rover_pi)
=====================================================================================
NETWORK: MESH ONLY from 2026-12-21 (BATMAN-adv, both sides: sudo ~/demo_com/start-mesh.sh; Pi 192.168.123.2,
laptop 192.168.123.1). Hotspot modes are not used.
Run on the Pi:   ssh fyp@192.168.123.2   then   cd ~/rover_tests
Update the Pi from the laptop:   ~/ros2_ws/tools/rover_pi/deploy_to_pi.sh [pi_address]

LAPTOP CONTROL OVER ROS TOPICS (no ssh; mesh; 2026-12-21)
 Pi:      rover-supervisor.service runs rover_supervisor.py from boot (install once: ./install_supervisor.sh,
          remove: --remove). It waits for the mesh (bat0 192.168.123.2), then owns the Fast DDS discovery
          server on the Pi. Log: logs/supervisor.log, script output: logs/supervisor_action.log.
 Laptop:  ~/ros2_ws/tools/rover_pi/rover_teleop.py
          keys: 1 mapping  2 explore (asks minutes)  3 stop + save (asks name)  4 stop, no save  Esc quit
          drive keys ONLY while mapping: w x a d q e, s/space stop (auto stop 8 s; Pi stops 0.5 s after link loss)
          one shot: rover_teleop.py status | explore [MIN] | mapping | stop [NAME] | stop-nosave | ping
 Topics:  /rover/cmd (String JSON, carries the laptop clock: the Pi sets its clock), /rover/drive
          (TwistStamped -> /cmd_vel, mapping only, |v| <= 0.3, |w| <= 1.2), /rover/status (String JSON, 1 Hz).
          The stacks it starts join the same graph: explore_start.sh / mapping_start.sh --mesh.
 Laptop terminal for ros2 CLI / RViz: source ~/ros2_ws/tools/rover_pi/laptop_mesh_env.sh, then
          ros2 topic list --no-daemon --spin-time 5   (a discovery server needs a few seconds)
Logs: ~/rover_tests/logs/<test>_<date>_<time>.csv   (the Pi clock may be wrong - names stay unique)
PORTS (env.sh): by USB socket, NOT by-id (ESP32 and X2 are both CP2102 serial 0001 -> by-id collides):
  ESP32 = blue USB 3 top ($ESP_PORT), X2 LiDAR = black USB 2 top ($LIDAR_PORT). Keep them in these sockets.
Firmware needed on the ESP32: main firmware explorer_rover_esp32 (step 6, S/T protocol).
Opening the port resets the ESP32 (~3.5 s boot + gyro calibration: rover STILL).
10 k pull-downs on GPIO 25/33 are fitted -> motor power may be ON while the ESP32 resets.

NO-ROS TESTS (raw serial)
 test              setup                      what / pass
 ----------------- -------------------------- ---------------------------------------------------
 ./check_esp32.py  anything, no motion        ESP32 boots? "BOOTED OK", IMU OK, gyro calibrated
 ./drive.py [v s]  wheels LIFTED, power ON    all wheels at v (0.3) for s (5) s; 4 wheels ~equal,
                                              stop < 0.5 s, no FAULT
 ./fwd_rev.py      wheels LIFTED, power ON    forward 5 s + backward 5 s (--fwd-only); all 4 ~equal
 ./sides.py        wheels LIFTED, power ON    left only -> LF+LR move, RF+RR 0; right only -> RF+RR
 ./spin_lifted.py  wheels LIFTED, power ON    left spin + right spin; encoders mirror each other.
                                              WATCH the middle wheels (no encoders)
 ./pwm_steps.py    wheels LIFTED, power ON    open loop PWM 90..190; per-wheel speed + slot period.
                                              Slow everywhere = weak motor battery
 LOW-SPEED TUNING (FLOOR, power ON, >= 1.5 m clear front AND back; each has --dry = nothing turns)
 ./low_speed_ramp.py  open loop PWM up until it rolls, then down: start PWM vs lowest rolling PWM
 ./kick_hold.py       open loop kick (112, 0.4 s) then short holds 92..70 (holds too short: coast-down!)
 ./long_hold.py [--pwm 88]  kick, then ONE PWM until stall / 1.2 m: the real steady speed at that PWM
 ./step_test.py [--leg-m 1.4 --max-s 30]   CLOSED LOOP (kick+PI firmware) 0.05/0.10/0.15/0.30 m/s fwd+rev:
                      settle, error, L/R, re-kicks per leg; ends near the start. Full motor pack first!

ROS TESTS (start esp32_bridge themselves, Pi-only ROS graph, retry if the ESP32 does not start)
 ./ros_check.sh    power may be OFF           /wheel/odom + /imu ~50 Hz, gyro ~0, accel z ~+9.8
 ./imu_turn.sh     power OFF, upright          turn 90 deg LEFT by hand + back: +90 then ~0 deg
AUTONOMOUS EXPLORATION (SLAM + Nav2 + frontier/TAD, all on the Pi; THE ROVER DRIVES ITSELF):
 MINUTES=5 ./explore_start.sh [--peer laptop_ip]   rover STILL ~15 s; Nav2 active ~20 s later; auto stop after 5 min
                             then a START-UP MOVE (2026-12-23): explorer paused, Nav2 drives 0.6 m straight forward
                             (backward if blocked; no spin), explorer released (start_move.py, logs/start_move.log;
                             START_MOVE=0 skips, START_MOVE=0.4 shorter)
 ./explore_stop.sh NAME      halts the rover, saves ~/maps/NAME.*, stops everything (--nosave: just stop)
 log: logs/explore_last.log  (grep -E 'Sending goal|Reached|FAULT|ERROR')
 BAG=1 ...                   also records the drive chain to logs/bag_<time>; laptop: python3 analyze_explore_bag.py BAG
MAPPING (SLAM on the Pi, no mesh needed):
 ./mapping_start.sh          rover STILL ~15 s; starts robot+EKF+X2+SLAM Toolbox + map picture, keeps running
 drive (laptop terminal):    ssh -t fyp@<pi> ~/rover_tests/drive_keys.sh   w fwd, x rev, a/d arcs,
                             q/e spin (avoid), s/space STOP, Esc quit; auto stop after 8 s without a key
 live map (laptop):          ~/ros2_ws/tools/rover_pi/watch_map.sh   (copies logs/map_live.png every 3 s)
 ./mapping_stop.sh NAME      saves ~/maps/NAME.pgm/.yaml/.posegraph/.data, then stops everything
 OVER THE MESH (BATMAN-adv bat0, Pi 192.168.123.2 -> laptop 192.168.123.1; discovery server ON THE PI):
   1 laptop:  sudo ~/demo_com/start-mesh.sh     then Pi: sudo ~/demo_com/start-mesh.sh (syncs the Pi clock)
   2 laptop:  ssh -t fyp@192.168.123.2 ~/rover_tests/mesh_drive.sh
              ONE command: discovery server + SLAM + explorer_relay (sending) + drive keys; on Esc asks
              keep running / s save map + stop / x stop without saving. Re-run = straight back to the keys.
   3 laptop:  ~/ros2_ws/tools/rover_pi/mesh_collect.sh start --st [--laptop-at X,Y]   (2nd laptop terminal;
              --st = single-threaded receiver = true latency; without it the original multi-threaded one)
              clock check (< 5 ms) + receiver (~/mesh_rx_ws, unchanged) + Pi distance_logger.py, 1 row/s each
              stays in the terminal: LIVE view 1 line/s (PDR, latency, jitter, kB/s, hop, TQ, distances);
              Ctrl+C there = stop + save  (or: mesh_collect.sh stop  from another terminal)
              -> data/mesh_results_pi_to_laptop/merged_<stamp>.csv + .xlsx (metrics + odom_dist_m, path_m,
              slam_dist_m, speed_mps, map_gap_s). Any CSV -> .xlsx (columns A, B, C...): csv_to_xlsx.sh FILE.csv
              COMM QUALITY (comm_score.py): Q = sum w*S of TF latency, TF PDR, map latency, map gap (1 = best).
              Live view: Q with all six weight sets (Qfin = FINAL 0.25/0.15/0.20/0.40) + k (maps missed) every second.
              Merged CSV: s_* terms + q_final, q_subjective, q_ahp, q_merec, q_critic, q_entropy per row;
              whole recording -> merged_<stamp>_score.txt + one row in comm_scores.csv
   RViz:      ./mesh_view.sh  (map + TF from the MESH DATA only; plain rviz2 on raw topics stalls the EKF)   receiver: laptop_mesh.sh status|stop
   MISSION (2026-12-22, ONE command = exploration + communication; mesh up on both first):
     ~/ros2_ws/tools/rover_pi/mission.sh start [MIN] [--laptop-at X,Y] [--view]
         checks (mesh, Pi clock < 5 ms, rover IDLE) -> recording (receiver + Pi distance log) -> [--view:
         mesh-only RViz, waits until it is up] -> explore MIN min (start-up ~45 s, 0.6 m straight move, explore)
         -> LIVE COMMUNICATION MONITOR here: 1 line/s + messages WATCH (early) -> WARNING -> DEPLOY (map age > 7 s)
         ends by itself when the explore timer stops the rover; Ctrl+C (or mission.sh stop) = stop rover now
         -> merged_<stamp>.csv/.xlsx/_score.txt (+ v2 columns, QUALITY v2 score) + mission_<stamp>_events.log
         -> "ALL STOPPED: nothing left running on the laptop or the Pi" (or the list of what still runs)
     DEPLOY PROCEDURE (2026-12-23, deploy_manager.py in the monitor + deploy_hold.py on the Pi):
         DEPLOY -> ">>> HOLD": the rover stops (explorer paused), 10 s of measuring ("HOLD  Ns" on the 1 s line)
         -> level OK/WATCH: "<<< RESUME", exploration continues
         -> worse: "!!! DEPLOY RELAY NOW": carry node1 (Pi Zero, 192.168.123.3) to the rover, power it on;
            rover waits ("WAIT RELAY"); node1 answers ping + level OK/WATCH for 3 s -> "<<< RESUME"
         Lost link: no laptop message for 7 s -> the rover holds BY ITSELF; ends 3 s after messages return.
         Hold time counts in the MIN minutes. Pi log: ~/rover_tests/logs/deploy_hold.log
     mission.sh start --still   same, but SLAM mapping only and the rover stays still (communication test)
     RViz (mesh_view.sh / --view) also shows Nav2's PLANNED PATH (blue) + TAD FRONTIERS (green = chosen,
         orange = candidates, grey = outside the DFS window) + chosen goal arrow, via viz_relay.py on the Pi
         (/mesh/viz/plan <= 60 poses 1/s, /mesh/viz/frontiers 1/2 s, /mesh/viz/goal; sent ONLY while RViz is open)
     QUALITY v2 (comm_quality.py; calibration: comm_calibrate.py -> docs/comm_quality_v2_calibration.md):
         Q = 0.45 S(map gap) + 0.25 S(map latency) + 0.10 S(on-time TF PDR) + 0.20 S(TF latency p95)
         WATCH Q < 0.90 or TQ < 200 for 5 s | WARNING Q < 0.70, or 2+ of TF p95 > 500 ms, on-time TF PDR < 80 %,
         map latency > 1000 ms, TQ < 150, for 3 s | clear after 5 s good | DEPLOY map age > 7 s at once
         ROVER = heartbeats arrive but no TF (rover-side stall) | OFF = route good, nothing sent. No RSSI.
 ./system_check.sh [soak_s] [--no-drop]   ONE-COMMAND CHECK of everything, power OFF, rover STILL:
                   preflight -> mapping.launch.py (robot+EKF+X2+SLAM) -> nodes/rates/TF/map -> REAL ESP32
                   USB drop (unbind/bind: X2 must pause, gyro re-calibrate, /scan resume, odom no jump)
                   -> soak (120 s) -> clean stop. Ends "SYSTEM CHECK: N passed, M failed" + "ALL PASS"
 ./lidar_offset.sh [deg]  X2 only, power may be OFF   objects within 1.2 m + flat-face perpendicular angle;
                                              after calibration (robot.yaml 180.0): front 0, left +90
 ./robot_check.sh [s]  power OFF, rover STILL 15 s   robot.launch.py lidar:=x2 (bridge+EKF+RSP+X2, by-path
                                              ports, retry): rates, TF odom->laser_frame, then watches
                                              under-voltage / USB / FAULT for s (300) seconds
 ./lidar_check.sh [s]  X2 only, power may be OFF   x2_lidar + /scan summary every 5 s (ROS angles: 0 front,
                                              +90 left, -90 right); pass ~11 Hz, 360 ranges, ~200 valid
 ./arc_test.py [track]  FLOOR, ~1.5 m clear, power ON: 6 arcs at Nav2 rates (v 0.15-0.20, w 0.3-0.6), each
                   forward then back along the same curve; per-wheel speeds + gyro vs command + eff. track
 ./spin_wheels.py [track]   FLOOR, power ON: same 6 spins, raw serial, PER-WHEEL speeds + gyro + eff. track
 ./straight_test.py [v] [--on-only]  FLOOR, ~1.5 m clear, power ON: forward 4 s + back 4 s with the ESP32
                   heading hold OFF, then ON; heading change, sideways drift, side speeds + PWM per leg
 ./spin_test.sh [track] [--arc]
                   FLOOR, >= 1.5 m clear, no cables off the rover, power ON, hands off 15 s
                   6 spins (L/R at 1.0, 1.5, 2.0 rad/s). Result line "EFFECTIVE TRACK at 2.0 rad/s".
                   Then ./analyze_spin.py logs/spin_<...>.csv for the timeline.

Results so far (2026-12-10): right spins on a fresh battery 0.37-0.38 m; both directions on a
weak battery ~0.53 m; left/right swapped strength from run to run (cable / floor / weight).
Per-wheel floor spins (spin_wheels.py): in LEFT spins LF and RR stop (0.000) on the floor -> suspect LF/RR axle play.
Track-width + speed tuning DEFERRED to Nav2 tuning (ideas: stall boost when encoders read 0, kick start).
