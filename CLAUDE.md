# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A ROS 2 Jazzy colcon workspace for the explorer robot. It relays SLAM output (`/map`, `/tf`)
over a lossy BATMAN-adv mesh, holds the robot's URDF/Gazebo model, and explores autonomously
(frontier/TAD + Nav2). This is the sender side only. The receiver is external.

| Package                    | Type         | Contents |
|----------------------------|--------------|----------|
| `src/my_mesh_interfaces`   | ament_cmake  | `MeshMap`, `MeshTf`, `MeshScan`, `SenderStatus` |
| `src/mesh_nodes`           | ament_python | `explorer_relay_node` (exe `explorer_relay`), launch + YAML |
| `src/explorer_description` | ament_cmake  | URDF/xacro, Gazebo Harmonic launch, cave world generator, wheel+IMU EKF config |
| `src/explorer_exploration` | ament_python | frontier/TAD exploration nodes, Nav2 + SLAM Toolbox params, bringup launch |
| `src/explorer_bringup`     | ament_python | real robot: Pi nodes `esp32_bridge` + `x2_lidar`, robot launch, ESP32 firmware: CURRENT = `firmware/explorer_rover_esp32/` (as-built StemVolt rover, see `firmware/CLAUDE.md`); `firmware/explorer_esp32/` = older Oct-28 design |

## ESP32 low-level controller (moved here 2026-12-08)
Session notes, hardware truth, test history and next steps: **`src/explorer_bringup/firmware/CLAUDE.md`** (read it first
for any ESP32 / motor / encoder / IMU / odometry work). Tools: `tools/rover_esp32/`, wiring + hardware lists: `docs/esp32/`,
new logs: `data/esp32_logs/`, firmware backups: `data/esp32_fw_backups/`.
Status 2026-12-15: Pi at fyp@10.69.97.79. Straight driving 0.05-0.30 m/s OK; turns weak (spins and arcs turn
4-33 % of the command, left spins stall), ESP32 went silent once in a left arc (cause open), motor supply
cut out after ~16 runs. SLAM mapping on the Pi + laptop RViz over Wi-Fi works. See firmware/CLAUDE.md "Where we are".
Status 2026-12-11: rover drives through ROS on the Pi (esp32_bridge + EKF + robot_state_publisher PASS, ~/explorer_ws on
the Pi, local-only ROS env in Pi ~/rover_tests/env.sh). Speed tuning + track_width calibration DEFERRED to Nav2 tuning
(ideas: stall boost + kick start, see firmware/CLAUDE.md "Where we are"). LiDAR X2 on the Pi steps 0-5 PASS
(2026-12-11: by-path ports, URDF `real_lidar`, angle_offset 180, /esp32/ready pauses the X2 during gyro calibration).
Next: mesh + laptop RViz, then mapping.launch.py with teleop.
Status 2026-12-08: CURRENT firmware `explorer_rover_esp32` speaks the SAME line protocol as `esp32_bridge.py` /
`fake_robot.py` / `esp32_check` (`S,<l>,<r>*HH` in, 50 Hz `T,...*HH` out, `G`, 0.5 s watchdog); debug CSV until the first
`S`. Odometry validated on the ESP32 (wheel Ø effective 65.7 mm, track 0.188 m, IMU ICM-20948 chip Z UP). Before running
the bridge on the real rover: `config/robot.yaml` wheel_radius → 0.03285, calibrate effective track_width on the floor,
and fix the URDF imu_link orientation (chip faces UP; fake_robot assumes DOWN). Speed PI tuning is paused (must finish
before Nav2); the rover cannot hold speeds below ~0.2 m/s yet.

## Commands

No symlink install: after editing YAML, launch or Python files in `src/`, rebuild, or the old
installed copy runs.

```bash
# Build
colcon build && source install/setup.bash
colcon build --packages-select explorer_exploration          # after nav/exploration edits only

# Simulation, explore the cave (Gazebo + RViz + SLAM + Nav2 + frontier exploration)
ros2 launch explorer_exploration tunnel_reverse.launch.py    # CURRENT best: reverse only in tunnels (exp/nav-speed)
ros2 launch explorer_exploration tunnel_reverse.launch.py rviz:=false
ros2 launch explorer_exploration tunnel_reverse.launch.py $(ros2 run explorer_exploration spawn_point random)   # random safe start
ros2 launch explorer_exploration tunnel_reverse.launch.py $(ros2 run explorer_exploration spawn_point 9.0 -1.5 1.57)   # chosen start, checked
ros2 launch explorer_exploration tunnel_reverse.launch.py log_level:=controller_server:=debug  # e.g. rotation-shim debug
ros2 launch explorer_exploration sim_loop.launch.py sim_args:='rviz:=false'   # relay tests: fresh sim at 85 %, + relay, until Ctrl-C
# tunnel_reverse.launch.py fixes heading_weight 1.0, explored_cancel true, unknown_margin 2 in its
# include: change them there (a command-line value does not override an include's argument)

# Review demo (docs/concepts/Demo recording.md): tunnel_reverse + Gazebo chase camera + box-view
# RViz + live explored %/time HUD + side-by-side MP4 to ~/demo_recordings; Ctrl-C stops and saves
ros2 launch explorer_exploration demo_record.launch.py                    # start at (0, 0), record
ros2 launch explorer_exploration demo_record.launch.py record:=false      # live demo, no recording
ros2 launch explorer_exploration demo_record.launch.py spawn:=random      # random safe start (seed:=N repeats one)
ros2 launch explorer_exploration demo_record.launch.py x:=9.0 y:=-1.5 yaw:=1.57   # chosen start (unsafe -> nearest safe)
ros2 launch explorer_exploration demo_record.launch.py hud_x:=-3.8 hud_y:=4.7     # HUD place (m from view centre)
ros2 launch explorer_exploration demo_record.launch.py box_x:=6.0 box_y:=6.0 glide_s:=0.0   # view box size, snap
ros2 launch explorer_exploration demo_record.launch.py start_sim:=false x:=9.0 y:=-1.5 yaw:=1.57   # onto a running sim (rviz:=false), its start
# HUD: RViz Interact tool (key i), drag the plate; saved in ~/.ros/demo_hud_position.json (delete = default)
# by hand: ros2 run explorer_exploration demo_chase_cam | demo_view_box | demo_hud | demo_recorder

# Simulation, robot model only (no exploration)
ros2 launch explorer_description explorer_gazebo.launch.py rviz:=true

# Manual driving (pauses exploration while it runs)
ros2 run explorer_exploration manual_drive

# Real robot, on the Pi
ros2 launch explorer_exploration bringup.launch.py sim:=false rviz:=false
ros2 launch explorer_exploration real_explore.launch.py esp_port:=... lidar_port:=...   # REAL autonomy on the Pi: the finalized tunnel_reverse stack, Nav2 composed; Pi: ~/rover_tests/explore_start.sh / explore_stop.sh
ros2 launch explorer_bringup robot.launch.py mock:=true          # drivers only, no hardware
ros2 launch explorer_bringup robot.launch.py esp_port:=/dev/serial/by-path/... lidar_port:=...   # lidar:=none|x2|ydlidar
arduino-cli compile --fqbn esp32:esp32:esp32doit-devkit-v1 src/explorer_bringup/firmware/explorer_rover_esp32   # CURRENT ESP32 firmware (upload: arduino-cli upload ... -p /dev/ttyUSB0)
ros2 run explorer_bringup hw_selftest --all       # real-robot software, no hardware: must end "0 failed"
ros2 launch explorer_bringup mapping.launch.py rviz:=true esp_port:=... lidar_port:=...   # HARDWARE GOAL: robot + LiDAR + SLAM, drive by hand (manual_drive -p topic:=/cmd_vel)
ros2 run explorer_bringup fake_robot              # simulated ESP32 + X2; then esp_port:=socket://localhost:47001 lidar_port:=socket://localhost:47002
ros2 run explorer_bringup esp32_check PORT        # | x2_check PORT : look at a device without ROS
# Hardware docs (wiring, bring-up, debugging, protocol): docs/hardware/Hardware.md. The serial
# protocol is in pilink.h + explorer_esp32.ino + esp32_bridge.py + fake_robot.py: change all four.

# Mesh relay (sender side; /map and /tf onto the BATMAN-adv mesh)
ros2 launch mesh_nodes explorer_relay.launch.py                  # on the robot
ros2 launch mesh_nodes explorer_relay.launch.py use_sim_time:=true   # with Gazebo
```

Sim runs for tuning and comparisons go through the `rover` MCP tools, not the launches above
(isolated env, metrics, run folders). From a shell when the tools are not loaded:

```bash
R=tools/rover_mcp; PY=$R/.venv/bin/python
$PY $R/mcp_call.py 'preflight {}'                                  # check env, stale sims, unbuilt edits
$PY $R/mcp_call.py 'smoke_test {}'                                 # 150 s pass/fail gate after a change
$PY $R/mcp_call.py 'sim_start {"args":"rviz:=false"}' 'observe {"seconds":120}' 'sim_stop {}'
$PY $R/mcp_call.py 'experiment_start {"spec":"name: ab\nn: 3\ncap_s: 1500\nstop: {target_pct: 95}\narms:\n  base: {launch: tunnel_reverse.launch.py, args: \"\"}\n  cand: {launch: tunnel_reverse.launch.py, args: \"\"}"}'
# an arm can run an older commit: build it in a worktree and add  overlay: <worktree>/install
#   git worktree add --detach /tmp/base <commit> && (cd /tmp/base && colcon build --packages-select explorer_exploration)
source $R/simenv.sh        # in a terminal, so a sim started by hand is visible to the rover tools
```

Run analysis (run folders are `tools/rover_mcp/runs/<date>_<name>/`, git-ignored):

```bash
python3 tools/rover_mcp/gates.py RUN_OR_EXPERIMENT_DIR...     # Must/stretch gates table per run
python3 tools/rover_mcp/compare.py EXP_DIR... [--out DIR]     # comparison.md + comparison.png
python3 docs/assets/navigation/nav-speed/before_after.py RUN_DIR...   # validate.py-style p90 table
python3 docs/assets/navigation/nav-speed/ceiling.py 0.22 OUT.npz      # coverage ceiling for a planner radius
python3 docs/assets/comparisons/make_figures.py               # redraw the Comparisons.md charts
```

**Simulation work goes through the `rover` MCP server** (`tools/rover_mcp/`, `.mcp.json`): any
request to run, watch, screenshot, debug, tune or compare the robot in Gazebo/RViz, or a report of
it spinning, stalling, leaving the path or not starting. Follow the `rover-tune` skill
(`.claude/skills/rover-tune/SKILL.md`): preflight → smoke_test → observe → diagnose → change one
thing → smoke_test → experiment. Do not hand-write launch/recorder/`pkill` scripts for this. If the
`mcp__rover__*` tools are not loaded, call them from a shell:
`tools/rover_mcp/.venv/bin/python tools/rover_mcp/mcp_call.py 'sim_start {}' 'observe {"seconds":60}'`.

There is no test suite or linter. The xacro include uses `$(find explorer_description)`, so
source the workspace before running `xacro` or `check_urdf`.

## Old commands

Superseded or rarely needed; kept so earlier runs and docs can be reproduced. Use the commands
above for new work.

```bash
ros2 launch explorer_exploration bringup.launch.py           # plain defaults (world:=cave.sdf), before tunnel-reverse tuning
ros2 launch explorer_exploration bringup.launch.py world:=cave_open.sdf
ros2 launch explorer_exploration reverse_out.launch.py       # backs out anywhere (rejected by the user, 2026-10-20)
ros2 launch explorer_exploration benchmark_headless.launch.py   # headless + metrics_logger (reported results are GUI runs)
ros2 launch explorer_exploration benchmark_headless.launch.py scoring_mode:=nearest
ros2 launch explorer_exploration explore.launch.py           # only frontier_tad_node + explore_coordinator (TAD weights as args)
```

## Project report: `reports/`

Review reports for Overleaf (pdfLaTeX + BibTeX). Every review copies `reports/review_3/` and
follows `reports/FORMAT_GUIDE.md` (the Amrita template in `reports/reference/`, exactly). Figures:
`reports/review_3/scripts/*.py`. Local build: `~/.local/tinytex/.TinyTeX/bin/x86_64-linux/pdflatex`.
Journal paper (IEEEtran, communication first, from Review 3): `reports/journal_paper/`; its notes are in
`docs/log/2026-12-08.md`.

## Documentation: `docs/` is an Obsidian vault and the single source of truth

Design rationale lives in the vault, not here: QoS, the envelope, the throttle, PDR, robot
dimensions and limitations. Start at `docs/Home.md`. Before changing relay behaviour, read
`docs/concepts/` (especially `QoS design.md` and `Map-in-flight throttle.md`). The receiver's
QoS must stay compatible with the relay's.

Rules for updating docs (the user asked for this to happen automatically, without asking):
- One note per idea, and each fact lives in exactly one note. Other notes link with
  `[[Note name]]` instead of repeating it.
- Frontmatter `tags:` is one of `moc`, `package`, `concept`, `robot`, `issue`, `external`, `log`.
- Topics are listed only in `concepts/Topics.md`. Limitations are listed only in
  `Known limitations.md`.
- Every session that changes something appends to `log/YYYY-MM-DD.md` with the sections
  Done / Verified / Not yet verified / Found, and links it from `Home.md`.
- Pictures and the scripts that draw them go in `docs/assets/<area>/<topic>/`, one folder per
  note. Each folder has a `<Topic> figures.md` (tag `moc`) giving every picture a one-line
  meaning; add a line there for each new picture. Raw run data goes in `data/` (git-ignored),
  never in `docs/`.
- Keep notes short, but don't drop information. The user builds their project report from
  these notes.
