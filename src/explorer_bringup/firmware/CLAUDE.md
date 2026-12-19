# Explorer Rover — ESP32 Low-Level Control (FYP context)

You are continuing an ongoing session with me (Hansika). Read this whole file before doing anything.
Confirm you understand by summarising the current stage and the next step in 5 lines, then wait for my go.

## Locations (moved 2026-12-08 from ~/Downloads/explorer_rover_test5_pi; that old folder was deleted 2026-12-15)
- Main firmware: `explorer_rover_esp32/explorer_rover_esp32.ino` (was `explorer_rover_test5_pi.ino`; this folder).
- Tests: `esp32_tests/` (`simple/` t1–t5, `imu_gyro/`, `diag_check/`).
- Tools: `~/ros2_ws/tools/rover_esp32/` (rover_serial, floor_ramp, zn_run, drive_dist, ramp_table, pilink_test).
- Docs: `~/ros2_ws/docs/esp32/` (PIN_CONNECTIONS.txt, HARDWARE_TODO.txt, PWM_VALUES.txt).
- New logs: `~/ros2_ws/data/esp32_logs/`. Firmware backups: `~/ros2_ws/data/esp32_fw_backups/` (never put a 2nd .ino in a sketch folder).
- OLD logs named below as `logs/...` (2026-12-06 … 12-08, old Downloads folder) were DELETED 2026-12-15;
  their results are kept as text in this file.
- Pi side of the link (protocol must match ALL of these): `../explorer_bringup/esp32_bridge.py`, `fake_robot.py`,
  `checks.py` (esp32_check) and the old `explorer_esp32/pilink.h`.

## How I want you to work
- Teach the concept briefly BEFORE writing code (short definition + short elaboration, simple English).
- One module at a time. I review and approve before we move on.
- Every step ends with a clear success check ("Pass when ...").
- Short, direct answers. No long recaps.
- Before each new phase, give a short side-by-side comparison of the technology options.
- Be honest: if something I chose is a bad idea, say so and why. Ask if unsure; don't guess hardware facts.

## Project
Final Year Project: "Communication-Aware Autonomous Exploration and Relay Framework".
- A Raspberry Pi "Explorer" rover does LiDAR SLAM exploration.
- A laptop base station (ROS 2 Jazzy) talks to it over a BATMAN-adv Wi-Fi mesh (ad-hoc IBSS, fixed IPs 192.168.123.x).
- When link quality drops, Raspberry Pi Zero 2 W relay nodes are added (placed BY HAND for now; auto-drop not decided).
- This session's scope: the ESP32 low-level controller (motors, encoders, IMU, odometry) and its link to the Pi.

## Split of jobs
- ESP32 (body): motor PWM + speed control, encoder reading, IMU reading, odometry, watchdog, battery sensing.
- Raspberry Pi (brain): ROS 2, SLAM, LiDAR, planning, link-quality score, relay decisions.
- Link: ESP32 receives `v <linear_m/s> <angular_rad/s>`, sends odometry. Later a ROS 2 bridge node on the Pi
  (subscribe `/cmd_vel`, publish `/odom`, `/imu`, TF odom→base_link). micro-ROS is an option to compare.

## Current hardware (as built — this is the truth; older notes said TB6612FNG, that is OUT OF DATE)
- Chassis: StemVolt 6WD tank kit, skid-steer, 3 motors per side. Wheels 63 mm.
- Motors: 6 × BO motors, rated 9 V (run 3–12 V).
- Drivers: 3 × L298N, one motor per channel (6 channels). No STBY pin. L298N drops ~2 V.
- Controller: ESP32 DOIT DevKit V1 (USB bridge = CP2102; 230400 baud drops characters → stay at 115200). Built with core 3.3.12 via a LEDC/timer shim.
- Encoders: 4 × SINGLE-channel (no direction), on the corner wheels. Disc = 20 slots → 20 rising / 40 both-edge counts per wheel turn
  (old note "40 rising" was WRONG — it was noise double-counting).
  Direction is inferred from the commanded direction; coasting ticks at zero command are ignored.
- IMU: ICM-20948 on SPI (SCK 18, MISO 19, MOSI 23, CS 5), chip Z axis points UP (accZ ≈ +1 g). IN THE MAIN FIRMWARE since 2026-12-08.
  Magnetometer (AK09916) CHECKED 2026-12-08 (`esp32_tests/imu_mag/`, `data/esp32_logs/imu_mag_rest.csv`): WHO_AM_I OK,
  |B| 54.1 µT steady, uncalibrated (hard-iron offset). DECISION (Hansika): NOT used — gyro + SLAM give heading.
  ANSWERED 2026-12-08 by `tests/simple/t5_imu_id`: reg 0x00 = 0xEA → **ICM-20948** on SPI (reg 0x75 read 0x40).
  Magnetometer is NOT needed (indoor, motor interference). Heading = gyro + encoders (+ SLAM later).
- Power: two separate 3S Li-ion packs (12.6 V full, 11.1 V nominal), each with its own 3S BMS.
  - Motor pack: 2200 mAh cells → (since 2026-12-08) LM2596 BUCK set to 11 V → L298N drivers. LM2596 = buck-only, 3 A:
    holds 11 V only while the pack is > ~12.5 V. XL4015 5 A planned (advice: set ~9 V so it regulates the whole discharge).
  - Pi pack: 2600 mAh cells → XY-3606 buck → 5 V Pi.
  - Grounds shared (ESP32, drivers, Pi). Never join the two + terminals.
  - Planned: 0.1 µF ceramic across each motor, 470–1000 µF 25 V + 0.1 µF at each driver VM,
    5 A fuse (motor pack), 3 A fuse (Pi pack), switches, battery-sense dividers 100 k + 27 k on ADC1 pins.
  - Pi should shut down safely at ~10 V on its pack.

## ESP32 pin map (current)  — full wiring reference: `~/ros2_ws/docs/esp32/PIN_CONNECTIONS.txt` (keep it in sync)
| Function | Pin(s) |
|---|---|
| Left side PWM (all three left L298N enable inputs) | GPIO 25 (LEDC ch 0) |
| Left IN1 / IN2 | GPIO 14 / 13 (SWAPPED vs. original plan — see note) |
| Right side PWM (all three right enable inputs) | GPIO 33 (LEDC ch 1) |
| Right IN3 / IN4 | GPIO 26 / 27 (SWAPPED vs. original plan — see note) |
| Encoders LF / LR / RF / RR | GPIO 16 / 17 / 21 / 22 (confirmed by Hansika 2026-12-07) |
| IMU SPI SCK / MISO / MOSI / CS | GPIO 18 / 19 / 23 / 5 |
| Free for battery sense (ADC1, input-only) | GPIO 34, 35, 36, 39 |
Note: GPIO 21/22 are used by encoders, so I2C default pins are taken.
Note (2026-12-06): the IN wires are physically crossed between sides (left drivers' IN on 14/13, right on 26/27).
Found with `tests/diag_check` cross-wire probes. Fixed in SOFTWARE (pin constants), not rewired.
Symptom it caused: single-side drive (`1`/`2`) did nothing; `w`/`s` worked; spin direction mirrored.

## Toolchain on the laptop
- arduino-cli with ESP32 core **3.3.12** (NOT 2.x). Sketches use a small `#if ESP_ARDUINO_VERSION_MAJOR >= 3`
  LEDC shim (`pwmSetup`/`pwmWrite`) so they build on 2.x and 3.x. FQBN `esp32:esp32:esp32doit-devkit-v1`, port `/dev/ttyUSB0`.
- Don't use `inline` with `IRAM_ATTR` (l32r linker error). Don't pass structs to functions in .ino (auto-prototype error).
- Tools in `~/ros2_ws/tools/rover_esp32/` (all 115200 baud, write new logs to `~/ros2_ws/data/esp32_logs/`):
  `rover_serial.py LOG 'KEYS@SEC' ...` keys + log (watchdog is 1 s for keys: use ' *N@0.3' keep-alive patterns);
  `floor_ramp.py` open-loop floor ramp (PWM table); `zn_run.py --kp N` ZN trial; `drive_dist.py` closed-loop drive
  until odometry x = dist (tape check); `pilink_test.py LOG bench|turn|drive` acts like the Pi (S lines, checks T lines);
  `ramp_table.py LOG` tabulates an open-loop ramp. All motion tools abort on missing key acks, no CSV, `# FAULT`, dead encoders.
- FLASHED NOW: main firmware `explorer_rover_esp32/` (step 6). Boot: IMU init + 2 s gyro calibration → keep the rover STILL.
- `esp32_tests/diag_check/` = motor/encoder self-test. Keys: g full (idle + 8 motions + 2 probes, 12 s/step,
  ~2.7 min), 1-8 one step 20 s, p probes, i idle, c hand turn 15 s, n encoder IRQ on/off, +/- PWM, x stop.
  Prints raw edges + FILT300 (polled 300 us stable-level filter = the trustworthy count). 500 ms soft start/stop.
  On-board LED (GPIO 2) blinks 2 Hz = CPU alive. Raw serial capture helper was a scratchpad script (re-create if needed).
- `esp32_tests/simple/` = 5 minimal one-part tests (t1_alive, t2_motors, t3_encoders, t4_motor_speed, t5_imu_id) + README.
  t5_imu_id reads WHO_AM_I (0x00 / 0x75) → answers the IMU-model question.
- `esp32_tests/imu_gyro/` = standalone ICM-20948 gyro test (bias, heading, 90° check).
- `tests/enc_only/` (motors-OFF encoder counter) was in the old Downloads folder, deleted 2026-12-15.
- Serial quirk: occasionally 64 × 0xFF bytes replace a line start, or a header repeats — USB artifact, ignore.
- Opening the serial port does NOT reset this ESP32 (keep DTR/RTS low); send `h` to reprint the CSV header.
- An RTS reset sometimes shows ~80 boot-loop resets before a clean boot (also with motor power off) — unexplained, harmless so far.

## Current software settings (main firmware, 2026-12-08 step 6)
- PWM 5 kHz, 8-bit, `MAX_DUTY = 191`. Soft ramp 8 duty/20 ms only on start/stop/reverse (open loop: always).
- Encoders: NO interrupts. 50 µs hardware-timer poll, level accepted after 300 µs stable, both edges = 40 counts/rev.
  Speed from one slot period (edge n−2 → n), 350 ms timeout, low-pass 0.35. WHEEL_DIAM_M = 0.0657 (EFFECTIVE, calibrated).
- Speed loop (2026-12-12): kick start + FF 75 + 155·|v| + trim + PI (Kp 300, Ki 600, I ±40), MIN_RUN_PWM 80,
  stall re-kick, 1 s task WDT. Holds 0.05 m/s on the floor. (Before: P-only Kp 600, 74 + 120·v, min 85.)
- Control 50 Hz. Output: debug CSV 31 cols at 25 Hz (bench) OR Pi `T` lines at 50 Hz (after the first `S` line; `D` = back).
- Odometry on the ESP32 (debug/bench only in option A): heading = gyro only, track 0.188 m, x/y in CSV, `O` = zero.
- Safety: watchdog 0.5 s for Pi `S` lines / 1 s for bench keys; poll-timer stall guard (20 ms); no-motion guard
  (PWM ≥ 140 with no counts for 0.5 s). All stop the motors and print `# ...`.
- Keys: w/s/a/d/x, 1/2 one side, +/- target, k/l Kp ±20, K/L ±100, [ ] { } base trim, o open loop (. , > < 0),
  r reset counts, h header, O zero odometry, c gyro re-cal (stopped), D debug CSV, T TEST stop poll timer, space keep-alive.
- Pi protocol lines: `S,<l>,<r>[*HH]`, `G[*HH]` → see the firmware header comment.

## Where we are (2026-12-19)
- FLASHED 12:37: heading hold on straight commands (gyro; HOLD_KP 0.6, KD 0.04, KI 0.3, max 0.08 m/s; key `y`).
  Floor: 0.25 m/s forward drift 7.4 cm -> 0.6 cm over 0.9 m (tools/rover_pi/straight_test.py; docs/log/2026-12-19.md).

## Where we are (2026-12-18) — first autonomous runs (details: docs/log/2026-12-18.md)
- FLASHED: stall boost (each re-kick +25 PWM on kick start + cap: 125/150/175/191). Bridge shapes slow commands
  (min_side_speed 0.10, stop_speed 0.01) and publishes /esp32/drive (targets + PWM).
- Real exploration (real_explore.launch.py, Pi scripts explore_start/stop.sh): run 3 reached 2 goals. Forward is
  fine; slow reversing arcs stall the right side; left spins do not move at all; RF encoder reads 0 (reverse in
  run 3, both ways in run 4). NEXT (hardware): RF encoder + LF/RR left-spin jam, then re-run with BAG=1.

## Where we are (2026-12-15) — floor tests on a fresh pack (details: docs/log/2026-12-15.md)
- Straight driving OK: step_test.py held 0.05-0.30 m/s within 0-6 %, settle 0.7-0.8 s; heading drifts clockwise.
- Turns NOT OK. Left spins do not turn (LF + RR read 0 while LR/RF slip; side speed = MEAN of 2 encoders hides
  the jam). Right spins at ~1/3 of the command. New arc_test.py (Nav2 rates): turns only 4-33 % of the command;
  the inner side is dragged along at PWM 80 (MIN_RUN floor, no braking). Effective track 0.39-0.41 m.
- Motor power lost after ~16 runs (21 "no encoder motion" FAULTs). After power came back the ESP32 went silent
  at 28.9 s in a +0.6 rad/s left arc: no reboot text, no USB drop (12-10 it also froze in a left turn). OPEN:
  did the wheels keep running? Answer before more motor tests.
- SLAM drive afterwards ran clean (no FAULT / reset); map not saved.
- NEXT: firmware lets the inner side go below MIN_RUN (to 0) in turns; per-wheel jam detection instead of
  the mean; LF/RR mechanical check; XL4015 instead of the 3 A LM2596; then re-run arc_test.py (legs 6-12).

## Where we were (2026-12-12) — low-speed tuning (details: docs/log/2026-12-12.md, docs/esp32/PWM_VALUES.txt)
- Pi now at fyp@10.69.97.79 (DHCP changes it). New Pi tools: low_speed_ramp.py, kick_hold.py, long_hold.py,
  step_test.py (all `--dry` / safe options).
- Open loop: start PWM 100-118, rolls at ~88 (0.09 m/s); at constant PWM < ~88 the speed decays to a stall.
  FF fit PWM ~= 75 + 155*v.
- FLASHED: kick start + FF + PI firmware (Kp 300, Ki 600, MIN_RUN 80, kick 100..125, re-kick 300 ms, 4th stall
  in 4 s = FAULT, S 0.02-0.05 -> 0.05, 1 s task WDT). Closed loop held 0.05 m/s both ways (1.4 m forward).
- BLOCKED: motor supply collapsed after ~13 runs (lifted PWM 130: only LR turns, 0.17 m/s). Hansika has no DMM.
  NEXT: charge pack + tug-test LM2596/L298N power terminals -> lifted pwm_steps.py (pass: PWM 130 >= 0.40 m/s
  all 4) -> step_test.py --leg-m 1.4 --max-s 30 on a full pack -> turns / track width at 0.3-0.6 rad/s.
- Reverse turns -14..-16 deg per 1.4 m with all 4 encoders equal (middle wheels / slip) -> gyro/EKF must fix it.

## Where we were (2026-12-11)
- DONE on the Pi (fyp@10.91.121.79, ~/explorer_ws): step 6 protocol fw, step 7 esp32_bridge (50 Hz odom/imu, cmd_vel
  drive + stop, IMU sign), step 8 robot.launch.py (bridge + EKF + robot_state_publisher, lidar:=none) PASS.
- HW: 10 k pull-downs on GPIO 25/33 FITTED 2026-12-09 (motor power may be ON while the ESP32 resets).
- Pi test folder `~/rover_tests` (master: `~/ros2_ws/tools/rover_pi`, deploy `deploy_to_pi.sh`), see its README.txt.
- DEFERRED to Nav2 tuning (Hansika 2026-12-11): speed-loop tuning, track_width calibration, left-spin problem.
  robot.yaml track_width still 0.43 (sim). Floor spin data 2026-12-10: right spins 0.36-0.42 m (fresh battery ~0.38),
  weak battery ~0.53 m. Left spins: LF and RR stop on the floor (encoder 0.000) while LR/RF carry the load; lifted
  they turn fine -> suspect sideways axle play of LF/RR jamming under the CCW spin side load (check by hand).
  Ideas to implement then (firmware):
    1. STALL BOOST: when a side's encoder(s) read 0 while driven (stall), raise that side's / wheel's PWM briefly.
    2. KICK START: only the start needs high voltage -> short high-PWM kick on start, then drop to the running PWM
       (fixes "cannot hold < 0.2 m/s" and low-speed spin stalls).
  Also: 1 s task watchdog in the main fw (it froze once 2026-12-10 15:48 in a left spin; T6/T7 already have one).
- Open: intermittent ESP32 start/USB drop-outs on the Pi (power/cable), Pi reboots (check Pi supply), motor battery
  drains fast (PWM 130 lifted = 0.23 m/s when weak vs 0.45-0.50 charged: `./pwm_steps.py`).
- LiDAR on the Pi 2026-12-11 (docs/log/2026-12-11.md): steps 0-5 PASS. Ports by-path (by-id collides: both CP2102
  serial 0001): ESP32 blue USB3 top, X2 black USB2 top (Pi ~/rover_tests/env.sh). URDF `real_lidar` (x 0.045, y 0,
  scan 0.1975 m above floor), robot.yaml angle_offset_deg 180. X2 vibration made the gyro cal REJECTED -> bridge
  publishes /esp32/ready, x2_lidar pauses (motor off) while false, bridge retries `G`. robot_check.sh PASS.
- NEXT: mesh up + chronyd on the Pi, laptop RViz (step 6), mapping.launch.py + teleop (step 7), save map (step 8).

## Where we were (2026-12-08 14:35)
- DONE: step 0 encoder rewrite, T0 floor PWM table, safety guards, step 4 IMU (ICM-20948), step 5 odometry
  (distance −0.3 % after wheel calibration, 360° spin +359.6°).
- PAUSED (Hansika, 12:30): speed tuning steps 1–3 (no ZN oscillation up to Kp 2000; resume after XL4015 swap:
  re-measure PWM table → PI by step tests from Kp ≈ 600). MUST be done before Nav2.
- NOW: step 6 (option A = existing esp32_bridge protocol) flashed 14:31, boot OK (gyro bias 0.436/−0.250/0.298 °/s).
  NEXT: `pilink_test.py bench` (wheels lifted, motor power ON), then `turn` and `drive` unit checks.
- Open hardware: HARDWARE_TODO items 1–3 (freezes/stalls are electrical); RF encoder under-reads in reverse (mount/axial play).
- History below (2026-12-06 … 12-08) is kept for reference; the `logs/...` files it names were deleted 2026-12-15.

Status 2026-12-06 — tuning PAUSED for two hardware findings:
1. IN wires crossed between sides → fixed in software (see pin map note). Needs re-verify with `diag_check`.
2. Severe encoder noise while motors run: 85–95 % of edges were glitches (gaps down to 2 µs); idle = 0.
   Hand-turning LF one rev gave 56 edges (12 glitches, 44 clean) → edges also bounce with motors off.
   Real speed at open-loop PWM 160, wheels lifted ≈ 300–400 clean edges / 3 s ≈ 190 rpm ≈ 0.6 m/s.
   Fixes: 0.1 µF (104) across each motor (being soldered), 1000 µF 25 V at each L298N input (polarity!),
   software 3 ms lockout (done), small RC on encoder lines (see below).
Re-run `diag_check` after the caps: pass when steps 1–4 pass, probes A/B move nothing, glitches ≈ 0, hand turn = 40.
Then resume step 1 below (START_PWM ramp).

Update 2026-12-06 17:30 — diag v3 after motor + driver caps:
- IN swap CONFIRMED (probes A/B = 0 edges; single side drives).
- Noise NOT improved (95–97 % glitches). A STILL side gets as many ≥2 ms "clean" edges as a moving side,
  so the 3 ms lockout CANNOT separate real ticks from noise. Earlier "≈0.6 m/s real speed" claim was wrong.
- Likely cause: ground/wiring coupling (motor current in shared GND), not only brush noise.
- Hand turn "LF" read LF=0, RF=46, LR=19 → ask which wheel was turned (LF/RF encoder wires may be swapped).
- Open: ground layout (ESP32 GND own wire to battery −?), 103/102 caps on encoder signals + 104 on LM393 VCC,
  stable-level software filter (sample 10–20 kHz, accept edge only if HIGH ≥ 0.3–0.5 ms), FWD direction per side.

Scope session 2026-12-07 (Tek scope, LF encoder, `tests/enc_only` = motors-off counter, `diag_check` keys 1-8 = one step 20 s):
- Motors off: LF/LR/RR silent; RF drifts slowly; edges have 3 us double-flips (LM393, no hysteresis).
- Edge time: ~2 ms hand-turned, ~220 us falling at PWM 160 → output edge is SLOW (follows the slot, not a snap).
  A slow edge sits in the ESP32 grey zone (0.8–2.5 V) → chatter. NOTE: RC cap alone makes this worse; needs Schmitt.
- Motors running: STILL wheels read as many ≥2 ms "clean" edges as moving ones (2100–3600 / 20 s). LR worst.
- Step 3 (right fwd) FROZE the ESP32 (needed reset); step 1 serial text garbled → noise reaches the ESP32 too.
- Ground as built: ESP32 GND → junction (battery − + all 3 driver −); 2nd ESP32 GND → encoder − + IMU − junction.
  ESP32 powered from laptop USB only. Encoder wires run to the corner wheels next to motor leads (suspected pickup).
- Still unknown: probed module pin DO or AO?
- All encoders are on DO. KEY RESULT: GPIO 22 unplugged from RR and jumpered to 3V3 (continuity checked) still
  counted 10101 edges in step 1 (LF 11603, LR 12782, RF 4456) → noise is NOT (only) entering via encoder wires;
  the ESP32's own supply/ground (or other pins) is being disturbed by motor switching. Fits the freeze + garbled serial.
- FIX FOUND: polled stable-level filter, 300 us (`diag_check` FILT300 column). Step 1: still RF/RR FILT=0,
  LF 1350 / LR 1396 in 20 s (match 3%). Raw "clean" (≥2 ms) was ~2x that → contained noise.
- Hand turn 1 rev LF: FILT300 = 22 (raw clean 43). → disc likely 20 slots = 20 RISING edges/rev; the old
  "40/rev" was probably each slot counted twice (falling-edge chatter). Confirm by counting disc slots.
  Plan: count BOTH filtered edges (rise+fall) → 40/rev resolution.
- Disc = 20 slots (Hansika confirmed) → 20 rising / 40 both edges per wheel turn. CLAUDE "40 rising" was wrong.
- Step 3 (RIGHT FWD) silences the ESP32 EVERY time (3/3), also with encoder interrupts OFF (`n` key) → not an
  interrupt storm. Left steps never do. No USB disconnect in kernel log, no reboot text. RTS reset recovers it.
  diag_check now blinks the on-board LED (GPIO 2) at 2 Hz as a CPU heartbeat to tell "hung" from "serial dead".
  Raw capture of step 3 (`logs/step3_raw.bin`): no readable text, only garbage bursts repeating every 5 s
  (~680 B then ~130 B) → looks like a REBOOT LOOP with corrupted serial while the right side runs.
  Suspect: a right-side driver's GND path → motor return current flowing through the ESP32 GND / control pins.
  ROOT CAUSE FOUND: loose right-side GND wire (moving it changed freeze ↔ no-run). Re-fixed by Hansika →
  step 3 PASSED 12:43: 20 s, no freeze, RF FILT 1554 / RR 1354, LF/LR FILT 0 (raw noise still 11k–34k edges).
  If ESP32 ever freezes again when motors run: check every GND screw terminal first (tug test).
  BUT freezes continued after that (step 4 twice, then ok after ESP32 moved; full `g` with 12 s steps froze at
  STEP 2 start twice — LEFT side too). Raw capture: ~64 garbage bytes exactly when step 1 motors STOPPED,
  then hang when step 2 motors STARTED → suspect start/stop transients (inrush, inductive kick) on GND/12 V.
  Ideas: PWM soft-start/stop ramp, 330 Ω–1 kΩ series R on 6 control lines, 100 µF+100 nF at ESP32 power,
  10 k pull-downs on EN pins 25/33 (motors OFF while ESP32 resets/hangs), hardware/task watchdog.
  Soft start/stop 500 ms ramp (now in diag_check) did NOT stop the freezes.
  MOTOR BATTERY OFF → full `g` (10 steps × 13 s) completed, NO freeze → freezes need motor current → wiring.
  CORRECTION: the "64 garbage bytes" (exactly 64 × 0xFF at a line start) also happen with battery off →
  serial/USB artifact, NOT motor noise. Don't use it as evidence.
  13:57 + 14:00: full `g` (12 s steps, soft ramp) PASSED twice, no freeze, every still wheel FILT300 = 0.
  FILT300 per 12 s @ PWM 160: LF ~890, RF ~880, RR ~1010, LR only ~570–730 (consistently ~30% low → check LR
  with a hand turn: must read 20/rev; else LR motor slower).
  LR hand turn = 20/rev → LR ENCODER OK; LR MOTOR is ~30% slower (lifted). Expect LR to need the highest START_PWM.
  FREEZE FIX (Hansika, 2026-12-07): the LAPTOP CHARGER was unplugged (laptop on battery) → ground loop through
  charger/mains earth ↔ ESP32 USB GND ↔ battery −. Rule: run motor tests with the laptop on battery
  (or USB isolator) until the ESP32 is powered from the rover. Earlier GND-wire re-seat + ESP32 move also helped.
  Still recommended for the final build: 330 Ω series R on 6 control lines, 10 k pull-downs on EN 25/33,
  100 µF + 100 nF at ESP32 power, each driver its own GND wire to the battery − star point.
- Hand-turn map (2026-12-07): rover was facing the other way, ORIGINAL pin map 16/17/21/22 is correct.
  Hand turning gives ~0 glitches with motors off → sensors clean; noise appears only with motors running.

LiDAR laptop test 2026-12-06 — PASSED (YDLIDAR X2, laptop, no robot):
- Use the existing `~/ros2_ws` explorer_bringup `x2_lidar` driver (pure Python, no SDK). `x2_check PORT` = raw check.
- X2 spins ~11.5 Hz (not 7), ~263 pts/turn, ~210 valid → ~209 of 360 bins filled. `inverted: true` correct (not mirrored).
- `~/.bashrc` sets a Fast DDS discovery server on the mesh (192.168.123.1:11811); for laptop-only tests
  unset it (localhost discovery; NOTE: `tools/rosenv_local.sh` does not exist; on the Pi use ~/rover_tests/env.sh).
- Handheld SLAM: `lidar_test/handheld_slam.launch.py` (static odom, slam_toolbox async, minimum_travel_* = 0).
  Map clean, single straight walls, no drift at rest; out-and-back return error 13.8 cm / 0.4°. rf2o not needed.
  Stop with `tools/stop_lidar_test.sh`. Results: `lidar_test/handheld_map3*`, `logs/handheld_pose2.csv`.
- `angle_offset_deg` NOT calibrated yet — do it after mounting on the rover (robot forward = 0°).
- CONFIRMED 2026-12-07: chassis is the StemVolt 6WD tank. The `~/ros2_ws` URDF (`explorer.urdf.xacro`) describes a
  DIFFERENT chassis (Kit4Curious bogie, 65 mm wheels, plate 198×143, track 176 mm, LiDAR 79 mm ahead) → its
  dimensions and laser TF must be replaced with StemVolt measurements. `robot.yaml` esp32_bridge `track_width: 0.43`
  is also unverified — measure it.

DECISION 2026-12-06 (Hansika): ESP32 tuning PAUSED. Moving to LiDAR + SLAM now; tuning resumes before Nav2.
Nav2 cannot work without fixed encoders + speed loop — don't let that slip.

## Next steps (in order, each with its pass check)
0. (WRITTEN + FLASHED 2026-12-07 14:30, boot check OK: 1989 polls/100 ms, idle counts 0. Old version backed up in
   `tests/old_firmware/`. CSV cols 0-19 unchanged except col 19 = `noise_flips`; pwm_L/R = APPLIED (ramped) duty;
   new cols cnt_LF..cnt_RR (filtered counts), cmd_L/cmd_R (wanted duty). Speed sign = applied duty sign.
   Soft ramp 8 duty/20 ms may distort ZN oscillation at high Kp — watch for it.
   Test 1 hand turn LF = 41 (1 count = 9°, overshoot), others 0, noise_flips 0 → PASS (`logs/fw_handturn_LF.csv`).
   Test 2 (`1`/`2` 20 s each, PWM 120, lifted) → PASS (`logs/fw_test2_sides.csv`): still side 0 counts, no freeze,
   speed sd 1.3–3 %. LF 0.57, LR 0.52, RF 0.52, RR 0.58 m/s. LR did NOT start for 3 s at PWM 120 (then ran).
   At PWM 120 lifted the wheels already do ~0.55 m/s → 0.10 m/s target may be below continuous-PWM range.
   Test 3 (w/s/a/d, PWM 120) FROZE 14 s into `s` (silent, no reboot text, loop timing perfect until the last row;
   charger unplugged, nothing moved). Cross-check 14:39 with OLD diag_check (`logs/diag_recheck_g56.log`): `g` froze
   at STEP 2 start (LEFT REV) → TG0WDT_SYS_RESET reboot ~25 s later; then steps 5/6 (all 6 motors, 20 s) PASSED.
   → Freeze is EXTERNAL (power/ground/transient), NOT the new encoder code. Charger-unplugged alone is not enough.
   Encoder filter OK throughout (still wheels FILT 0 while raw = 600–3800). 14:45 diag `g` again → full PASS
   (freeze is INTERMITTENT). Hardware fixes deferred by Hansika → list in `HARDWARE_TODO.txt`.
   Main firmware re-flashed 14:52 for test 3 retry. 14:53 test 3 retry (`logs/fw_test3_wsad_b.csv`): NO freeze (93 s),
   LF/RF/RR signs + speeds OK (sd < 2 %), still-side 0. BUT LR = 0 counts for all 20 s of `w`, then ~0.23 m/s
   (slot period 45 ms vs 18.6) in s/a/d with 3 s late start → LR MOTOR/mechanics degrading (see HARDWARE_TODO 6b).
   Firmware side of step 0 = PASS; LR hardware open.) Main firmware encoder rewrite:
   remove encoder interrupts; hardware timer polls the 4 pins every 50 us; accept a level only after 300 us stable;
   count BOTH edges (40/rev); speed from time between filtered edges; fix ticks-per-rev constant = 40;
   soft start/stop PWM ramp; drop the 3 ms ISR lockout. Reference implementation: `tests/diag_check` filterPoll().
   Pass: hand turn = 40/rev in CSV; running side steady speed; still side 0; no ESP32 freeze (laptop on battery).
   DONE 2026-12-07 15:00 (option A firmware passes; LR intermittent stall, ran fine in `logs/fw_w_LRwatch.csv`).
   DECISION 15:03 (Hansika): skip the lifted START_PWM measurement — measure PWM only when needed (on the floor).
   T0 floor ramp (`tools/floor_ramp.py`, open-loop +2 PWM / 0.5 s, auto-stop 0.20 m/s or 1.2 m):
   run1 motor battery off; run3 FROZE in reverse at PWM 108 (rover moving! battery cut by Hansika);
   run4 15:21 OK (`logs/floor_ramp4.csv`). LF ENCODER = 0 COUNTS in all floor runs since ~15:15 (it worked at 14:58)
   → LF encoder/wiring fault, not battery. Until fixed, measured left speed = (0 + LR)/2 = HALF the truth.
   run4 (use LR for left, RF/RR for right): FWD left starts ~90, right ~118 (rover pivoted); REV all ~106–108,
   then steep: PWM 108 → ~0.22 m/s, 120 → ~0.40 m/s. Only 1 valid run (pass needs 2 within ±6).
   run5 15:24 to PWM 140 (`logs/floor_ramp5_140.csv`, no freeze; LF STILL 0 after Hansika's "LF fixed"):
   FWD all start ~102–106 (run4 right was 118 → start varies ±15); REV LR 96, right 108.
   Speed (LR/RF/RR agree ±10 %): 112 → ~0.32, 120 → ~0.42, 130 → ~0.50, 140 → ~0.54 m/s, fwd ≈ rev.
   Nothing steady below ~0.25 m/s (stick-slip jump). Rough feed-forward: PWM ≈ 74 + 120·v (v ≥ 0.25).
   15:27:31 (run6, moving ~0.35 m/s): laptop got no data >1 s, then ESP32 serial RX went DEAD (CSV kept coming,
   no key acked incl. x) until RTS reset at 15:36 (battery off). ESP32 also restarted unexplained ~15:26:55.
   `floor_ramp.py` now requires a '#' ack for r/x/0/w/s and aborts if PWM stops following the keys (dry run OK).
   T1 WRITTEN + FLASHED 15:40 (backup `tests/old_firmware/..._optionA_preT1.ino.txt`): ramp only on start/stop/
   reverse (closed loop), base = 74 + 120·|v| + trim ({ } [ ] = trim ±2), MIN_RUN_PWM 100/side, target 0.40,
   k/l ±20 K/L ±100, WATCHDOG 1 s, space = keep-alive (rover_serial `KEYS*N@5` patterns now need ' *N@0.3').
   Desk check `logs/t1_desk.csv` (battery was ON, wheels turned): ramp 8/tick to 122 then free; Kp jump instant;
   watchdog 1 s OK; keep-alive OK; LF COUNTS AGAIN (fixed). Speeds at PWM ~120: 0.35–0.45 m/s.
   NEW FAULT: at ESP t=6904 ms (motors on) loop stalled 53 ms, then the 50 us POLL TIMER STOPPED (counts frozen,
   speed held, never timed out) while loop + serial TX kept running. Same family as 15:27 dead RX?
   Danger: closed loop goes blind. Proposed: pollTick guard (stop motors + restart timer) + motors-off soak test.
   15:43 reset showed ~80 boot-loop resets before a clean boot (EN/supply bounce? ask what changed).
   T0 run9 15:44 (`logs/floor_ramp9_140.csv`) CLEAN: all 4 encoders, no freeze/stall. All wheels start at PWM ~100
   both directions; 106 → 0.28, 114 → 0.37, 122 → 0.43, 130 → 0.49, ~0.5 m/s max (saturates >130).
   Fit 106–130: PWM ≈ 74 + 114·v → firmware FF (74 + 120·v) confirmed. T0 PASS (run5 vs run9 start within ~6).
   Hansika plans a 12 V converter for the motor pack (advised: needs buck-boost ≥5 A, not plain boost).
   2026-12-08: Hansika REWIRED (cleaner, same pins) + added BUCK-BOOST, motor drivers now fixed 11 V.
   ESP32 had t5_imu_id flashed → main fw re-flashed 11:18. run10: no motion (no motor power). run11 11:19
   (`logs/floor_ramp11_11V.csv`): RF ENCODER = 0 all run (new, after rewire). FWD start ~106, speed PEAKS 0.24 @116
   then FALLS to 0.15 @136 while PWM rises (converter current limit? obstacle/cable?). REV start ~112, 120 → 0.32.
   At ESP t=97964 (rev PWM -122) LOOP STALLED 926 ms, then POLL TIMER DEAD again (counts frozen, speed held) —
   SAME signature as 2026-12-07 15:40 (2nd time). 1 s watchdog stopped the rover. No PWM table recorded.
   run12: ESP32 still dead (no ack) → reset 11:34 (78 boot-loop resets again, battery OFF → not motor noise).
   Supply = LM2596 BUCK (3 A) at 11 V — advised: buck-only + 3 A is wrong for 6 motors; prefer direct battery.
   run13 11:35 (`logs/floor_ramp13.csv`) CLEAN, all 4 encoders (RF OK again), no stall. Table in `PWM_VALUES.txt`:
   start ~100–104 both dirs (safe min ~105); 106 → 0.20, 122 → 0.31, 134 → 0.40 m/s; levels off above ~135.
   New FF fit: PWM ≈ 76 + 143·v (firmware still has 74 + 120·v → under-drives; update before ZN, target 0.30).
   Hansika: keep the firmware FF as is for now; plans XL4015 5 A (also BUCK-only → advised set ~9 V, not 11 V).
   GUARD 11:47 (backup `tests/old_firmware/..._T1_preGuard.ino.txt`): each control tick checks the poll timer ran
   ≥ 1/4 of expected polls; else motors off NOW, targets cleared, `# FAULT: poll timer stalled ...`, timer restarted.
   Test key `T` stops the timer → guard tripped on the next tick (2/2), timer restarted OK. Soak test 10 min (motors off)
   → `logs/soak_10min.csv`: PASS — 600 s, 0 FAULT, 0 reboots, no stall > 80 ms (9 single lost rows = USB artifact).
   → Timer code does not fail on its own; the 2 stalls (07 15:40, 08 11:20) happened only with motors running
   → ELECTRICAL cause (HARDWARE_TODO 1–3). Guard keeps closed-loop runs safe meanwhile.
   T2 ZN (tool `tools/zn_run.py LOG --kp N`, target 0.30, fwd 4 s + rev 4 s, analyses last 2.5 s), logs `logs/zn_kp*.csv`:
   Kp 0 → 0.255 m/s @ PWM 110 (RF died in reverse); 100 → 0.27–0.28; 200 → 0.285–0.29; 400 → 0.29; 600 → 0.29–0.30;
   800 → 0.29–0.30 (fwd R clamp 10%); 1000 → left fwd at 100-clamp 28% → MIN_RUN_PWM lowered 100 → 85 (flashed);
   1000b/1300 → 0.29–0.30, clamp 0%, speed sd ≤ 0.007; 1600 fwd calm, rev lopsided: RF read 0.18–0.24 vs RR 0.36
   (RF missing ~30% of counts) → right PWM pushed to 170. NO sustained oscillation up to Kp 1600 (loop very damped).
   RF encoder is INTERMITTENT (dead in run11 + Kp0 reverse, partial at Kp1600) → must be fixed before more tuning.
   RF hand check 12:21 (`logs/rf_check.csv`): 135 counts / ~3.4 turns, no dropouts → OK at rest.
   Kp 2000 run: motor power was OFF → all counts 0 → P pushed PWM 191 for 8 s (would be a runaway with dead encoders).
   NO-MOTION GUARD added 12:23 (backup `..._guard_preNoMotion.ino.txt`): side at PWM ≥ 140 with no count on either
   encoder for 0.5 s → motors off + `# FAULT: no encoder motion`. Test (power off, Kp 1000, `w`): tripped at 0.82 s ✅.
   zn_run.py also aborts on: no counts after 1 s; one wheel 0 vs partner > 20; one wheel < 70 % of its partner.
   Kp 2000 (power ON, `logs/zn_kp2000b.csv`): fwd 0.294/0.295, sd 0.004, PWM 100–144, no oscillation.
   REV: RF counted 205 vs RR 250 (82 %), fwd RF = RR exactly → RF UNDER-READS ONLY IN REVERSE (3rd time: Kp0 dead,
   Kp1600 70 %, Kp2000 82 %) → likely mechanical: disc/shaft shifts axially in reverse, slot partly leaves the sensor.
   DECISION 2026-12-08 12:30 (Hansika): speed tuning PAUSED (suspects converter current limit; XL4015 swap pending).
   Result so far: no ZN oscillation up to Kp 2000; P-only Kp 600–1300 holds 0.30 m/s within 1–3 %. Recommended
   resume path: PWM table re-measure after the converter swap → PI by step tests (Kp ≈ 600 + Ki). MUST finish before Nav2.
   Moving to step 4 (IMU, ICM-20948 on SPI).
   IMU test sketch `tests/imu_gyro/` (SparkFun ICM-20948 lib 1.3.2, SPI 4 MHz, gyro ±250 dps + DLPF ~51 Hz,
   accel ±2 g, read 100 Hz, print 10 Hz `t_ms,gz_dps,heading_deg,accZ_g`, keys c = recalibrate 2 s, z = heading 0).
   FLASHED 12:36 (main fw must be re-flashed after IMU tests). Test A at rest (`logs/imu_rest.csv`): bias Z 0.285 dps
   (= 17°/min uncalibrated), after cal gz mean +0.006 sd 0.084 dps, drift 0.23°/min, accZ +0.986 g (board upright) → PASS.
   Test B 90° hand turns (`logs/imu_turn90.csv`): CCW = POSITIVE ✅ (no flip needed); left +86.8°, right −90.7°
   (asymmetric → hand alignment, not gyro scale). Proposed 360° turn test for scale.
   Test A repeat 12:40 (`logs/imu_rest2.csv`): bias Z 0.274 (vs 0.285), gz mean −0.003 sd 0.086, drift −0.16°/min,
   accZ +0.988 g → PASS, repeatable.
   Test B rerun 12:43 (`logs/imu_turn90b.csv`): +89.73 / +1.01 / −89.45 / −0.13° (turns +89.8, −88.7, −90.5, +89.3)
   → all within ±1.3° of 90, returns to 0 within 0.13° → PASS. Step 4 IMU bring-up DONE (gyro side).
   NEXT: re-flash main firmware; step 5 odometry needs track width measurement.
   STEP 5 ODOMETRY in main fw (13:00, backup `..._noMotion_preOdom.ino.txt`): IMU init + 2 s gyro cal at boot (keep still),
   gyro integrated ~100 Hz in loop; each 20 ms tick: distance = mean L/R encoder distance (dir = applied duty, else LAST
   driven dir per side, + at boot), heading = GYRO ONLY (ENC_HEADING_WEIGHT 0 — a 98/2 absolute-angle blend at 50 Hz
   would follow the slipping encoders within ~1 s), enc_heading logged separately. TRACK_WIDTH 0.188 m (Hansika).
   Keys: O = zero odometry, c = re-cal gyro (motors stopped). CSV +5 cols: x_m,y_m,heading_deg,gz_dps,enc_heading_deg
   (31 cols). 230400 baud DROPPED CHARACTERS (CP2102 clone?) → back to 115200, CSV every 2nd tick = 25 Hz.
   floor_ramp.py now accepts ≥ 26 cols. Boot check OK: IMU OK, bias 0.286, 25 rows/s clean.
   Push 1 m by hand (`logs/odom_push1m.csv`): x 0.858 — FRONT wheels 0.98 m each (scale OK), REAR wheels SKID when
   pushed (gearbox drag: LR 0.60, RR 0.87) → hand push invalid for distance; enc_heading 40.7° vs gyro 2.0°.
   Drive 1 m (`tools/drive_dist.py`, closed loop 0.30 m/s Kp 600, stop at x ≥ 1.0, `logs/odom_drive1m.csv`):
   odometry x 1.108 m (4 wheels 1.098–1.118), y 0.004, heading 0.6°; TAPE 1.15 m → error −4.2 cm (−3.7 %) → PASS (±5 cm).
   Odometry reads ~3.7 % short → effective wheel Ø ≈ 65.4 mm (not 63). Calibrate after 2–3 more runs.
   Run 2 (`logs/odom_drive1m_2.csv`): odometry 1.117, tape 1.16 → −3.7 % again. Ratios 1.0379 / 1.0385 →
   effective wheel Ø = 63 × 1.0382 = 65.4 mm (runs agree within 0.1 %).
   Run 3 (`logs/odom_drive1m_3.csv`): odometry 1.119, tape 1.18 → ratio 1.0545 (outlier, +1.6 %). Mean of 3 = 1.0436
   → WHEEL_DIAM_M = 0.0657 APPLIED + flashed 13:06 (tools floor_ramp/drive_dist updated too).
   Check run (`logs/odom_drive1m_cal.csv`): odometry 1.097 m, TAPE 1.10 m → error −0.3 % → PASS (< 2 %).
   STEP 5 distance DONE.
   360° hand spin CCW (`logs/odom_spin360.csv`): heading +359.6° (pass 360 ± 5) ✅; enc_heading −4.7° (wheels skid
   when turned by hand) → confirms gyro-only heading. x/y stayed within 1 cm. STEP 5 ODOMETRY = PASS (13:09).
   Open for later: powered spin test on the floor to measure skid-steer slip (enc vs gyro heading).
   STEP 6 (option A = existing bridge protocol) WRITTEN 14:25, FLASHED 14:31 (boot OK) (backup data/esp32_fw_backups/
   ..._pre_step6b.ino.txt): lines 'S'/'G' collected to newline (others = bench keys), *HH XOR checked when present,
   S,<l>,<r> → closed-loop side targets (clamp ±0.45, |v|<0.02 → 0), 0.5 s S watchdog (keys 1 s), flag 4;
   first valid S → T lines 50 Hz (travel µm signed totals, gyro rad/s bias-removed XYZ, accel m/s², chip axes,
   applied PWM, flags 1|2|4); key D → debug CSV. Kp default now 600. G = gyro recal (stopped only).
   Test tool: `tools/rover_esp32/pilink_test.py LOG bench|turn|drive`. Pass tests NOT run yet.
   Step 7 notes: fake_robot assumes IMU chip DOWN (gz = -w); ours is UP → fix imu_link in URDF;
   bridge wheel_radius → 0.03285, track_width (effective) needs floor calibration.
1. [PAUSED 12-08] Finish ZN test: measure the 6 START_PWM values; set base PWM per side with Kp = 0; raise Kp to steady
   oscillation → Ku, read Pu from CSV. (If oscillation is irregular, try filter alpha = 1.0.)
   Pass: clear, repeating oscillation period.
2. [PAUSED] PI: Kp = 0.45·Ku, Ki = 0.54·Ku/Pu, with anti-windup. Detune Kp ~30% if it overshoots.
   Pass: 0 → 0.15 m/s settles < 0.5 s, steady error < 5%, sides match.
3. [PAUSED] Floor check (wheels lifted ≠ loaded). Pass: 2 m straight, drift < 10 cm, no low-speed stalls.
4. [DONE 12-08] IMU bring-up on SPI + gyro bias calibration (confirm IMU model first).
   Pass: gyro Z ≈ 0 at rest; 90° hand turn reads ≈ 90°.
5. [DONE 12-08, heading = gyro only] Encoder + IMU odometry (distance from encoders, heading ~98% gyro / 2% encoders, complementary filter;
   need to measure track width). Pass: push 1 m → x ≈ 1.0 m; spin 360° → 360° ± 5°.
6. [IN PROGRESS, option A] Full ESP32 firmware: `S,<l>,<r>` command + `T` telemetry (existing bridge protocol), 0.5 s watchdog.
   Battery sense deferred (dividers not installed). PI loop waits for tuning.
7. Pi link: existing `esp32_bridge` node (/cmd_vel TwistStamped in; /wheel/odom, /imu, /joint_states out; EKF fuses).
   Fix first: wheel_radius 0.03285, IMU chip UP in URDF (fake_robot assumes DOWN), effective track_width on the floor. Pass: teleop_twist_keyboard drives it; RViz shows path.
8. LiDAR (YDLIDAR X2, laptop test passed 12-06) + SLAM on the explorer.

## Explorer Pi (surveyed read-only 2026-12-08 14:45 — nothing changed)
- `ssh fyp@10.91.121.79` (wlan0, normal Wi-Fi now; the mesh `~/demo_com/start-mesh.sh` turns wlan0 into IBSS+BATMAN
  with 192.168.123.2 → this SSH address disappears then). Raspberry Pi 4 Model B Rev 1.5, Ubuntu 24.04.4, ROS 2 Jazzy.
  Installed: robot_localization, slam_toolbox, nav2_bringup, teleop_twist_keyboard, xacro, robot_state_publisher, pyserial 3.5.
- Pi `~/ros2_ws` = DIFFERENT repo `patnana-tarun/ros2_ws_pi`: only `mesh_nodes` (receiver-side tf_rolling_metrics,
  raw_mesh_event_logger) + `my_mesh_interfaces`; uncommitted local edits. NO explorer_bringup / explorer_description
  → the esp32_bridge, x2_lidar, robot.yaml, URDF, EKF config are NOT on the Pi yet.
- `~/demo_com/`: mesh start/stop scripts, pi_parameters.py (batctl link metrics, sudo), draft*_pi*.py (map comms nodes),
  receiver_monitor.py (UDP 5005), result CSVs. Home: mesh_tf metrics CSVs, txpower sweep scripts, stray build/install/log.
- `.bashrc`: sources jazzy + ~/ros2_ws (twice), ROS_DISCOVERY_SERVER 192.168.123.1:11811 + super_client.xml, ROS_DOMAIN_ID 34.
  No ROS/mesh autostart services, no crontab.
- CLOCK NOT SYNCED (Pi said 5 Jun 2026 on 8 Dec) → fix before multi-machine ROS (TF timestamps vs laptop).
- ESP32 on the Pi: `/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0` (= ttyUSB0),
  fyp in dialout. OPENING THE PORT ON THE PI RESETS THE ESP32 (POWERON_RESET, even with DTR/RTS low; laptop doesn't)
  → gyro re-cal at every bridge start (rover still!), motor power OFF while opening (EN pins float in reset).
  Steady stream after boot is clean (complete 25 Hz CSV rows).

## Step 7 progress (2026-12-08)
- Pi workspace `~/explorer_ws` CREATED (README inside): explorer_bringup + explorer_description copied from the laptop
  (no firmware/), built with colcon in 54 s. Pi `~/ros2_ws`, `.bashrc`, mesh setup untouched. Laptop = master copy:
  edit on the laptop, re-copy with `rsync -rlp --no-times --exclude firmware --exclude __pycache__` (Pi clock is wrong).
- Laptop repo edits (uncommitted; backups in data/esp32_fw_backups/): URDF `imu_up` xacro arg (true = flat, chip Z up;
  default false = old chip-down layout for Gazebo/fake_robot), robot.launch.py `imu_up` arg default true (use false
  with fake_robot), robot.yaml wheel_radius 0.03285 (track_width 0.43 still the SIM value).
- esp32_check on the Pi (`--drive 0 0`): 50 T lines/s, 0 bad, IMU+drive flags, gz ≈ 0, |acc| 9.78 → link PASS.
- BUG found + fixed in fw (compiled, NOT flashed yet): boot-time S lines overflowed the 256 B RX buffer → fragments
  read as bench keys ('1'/'2' would drive one side!). Fix: RX buffer 1 kB, drop input + skip to newline at end of setup,
  Pi mode accepts only x/D/h as keys. FLASHED 14:57 FROM THE PI → re-check: clean boot, no fragment keys, 50 Hz, 0 bad ✅.
- FLASHING FROM THE PI (Hansika chose B): `sudo apt install esptool` done (4.7, Debian build has NO stub → use --no-stub).
  Laptop: `arduino-cli compile --fqbn esp32:esp32:esp32doit-devkit-v1 --output-dir data/esp32_build <sketch>`,
  `scp data/esp32_build/explorer_rover_esp32.ino.bin fyp@<pi>:explorer_ws/esp32_bin/`, then on the Pi:
  `esptool --chip esp32 --port /dev/serial/by-id/usb-Silicon_Labs_CP2102_* --baud 460800 --no-stub write_flash 0x10000
  ~/explorer_ws/esp32_bin/explorer_rover_esp32.ino.bin` (app only, ~11 s; bootloader/partitions unchanged).

- Pi drive test x3 (S,0.300,0.300 5 s, lifted, via the Pi): sides L 0.32–0.34 / R 0.28–0.29, stop 0.29–0.31 s, 1403 T
  lines, no faults → link + watchdog OK. Run 1 gyro cal REJECTED (rover handled) → bias 0 (fix: background auto-recal,
  proposed). Runs 2–3 cal OK (rest gz +0.01 °/s). RF READS LOWER EACH RUN: 0.18 → 0.14 → 0.117 m/s vs RR 0.40–0.46
  (LR 0.24–0.27 = known slow motor). Left PWM sits on the 85 clamp lifted. RF must be checked (motor vs encoder)
  before floor driving through ROS.

## Other open questions
- Exact Raspberry Pi model on the explorer, and the YDLIDAR model.
- XY-3606 minimum input voltage (sets the Pi shutdown threshold).
- How the ESP32 is powered (recommended: Pi USB — also removes the laptop-charger ground loop).

## Known pitfalls to keep in mind
- Skid-steer tracks slip on turns → encoder heading overestimates turns; trust the gyro for heading.
- 40 ticks/rev is low resolution → keep period-based speed measurement.
- Avoid ESP32 boot pins 0, 2, 5, 12, 15 for new wiring; 6–11 are flash; 34–39 are input-only, no pull-ups.
- Motor noise: caps at motors and drivers, twisted motor wires, short separated signal wires.

## RF check on the laptop (2026-12-09 11:30-11:40, wheels lifted, open loop PWM 130, logs data/esp32_logs/rf_test_open130*.csv)
- Right-side-only forward, counts/7 s: run b RF 556 / RR 0; run c RF 582 / RR 25; run g (3 s) RF 0.10 / RR 0.51 m/s.
  Reverse all: b RF 0.37 RR 0.02; c RF 0 (dead) RR 0.08.
- RF (21) and RR (22) take turns being dead/low between runs → suspect intermittent encoder connector/VCC/GND joint.
- Electrical: 11:33 ESP32 reboot + USB re-enumeration; 11:34 serial RX died ~1 s after motor start (watchdog stopped
  motors, reset via RTS needed); 11:39 poll-timer stall FAULT at motor run (guard stopped motors, olPwm cleared so the
  reverse phase didn't run). → HARDWARE_TODO 1-3 + 5 (tug test) now urgent.
- Run h (11:41): poll-timer stall AGAIN ~4.3 s after motor start ("262 polls in 69 ms" → whole loop stalled ~50 ms, not
  just the timer). Before it: RF 0.40 / RR 0.51 m/s, all steady periods → RF ≈ 78 % of RR in b, c, h with
  even slot periods = RF wheel really slower (motor/gearbox) + occasional RF dropout (run g 0.10).
- Run i (11:46): ESP32 had rebooted ~11 s before the run (cause unknown). Motor run: loop gaps 60-120 ms from the first
  second, then a 0.9 s CPU freeze → 2 stall FAULTs with garbage dt (3762391296 ms: lastLoopMs > now, wrap → printf
  overflow; harmless, but dt calc should clamp). RF 0 counts, RR 0.48. ESP32 powered from laptop USB →
  check "laptop charger unplugged" rule (ground loop, HARDWARE_TODO 8).
- T6 (esp32_tests/simple/t6_all_motors_report: all motors fwd 5 s / rev 5 s PWM 130, report after; 1 s task WDT; 'q' = serial
  OFF during run). 12:07 'g' froze → WDT reset OK (backtrace: loop() at wdt_reset = loopTask starved on CPU1, not stuck
  in our code; suspect UART RX noise ISR storm via laptop USB). 12:10 'q' AND 'g' both PASS, all 4 wheels OK
  (fwd LF .44-.46 / LR .50-.51 / RF .49 / RR .48-.49; rev .47/.53/.51/.49 m/s; longest gap ≤ 19.7 ms = no dropouts).
  RF no longer slow (97 % of fastest). Logs data/esp32_logs/t6_*.txt.
- 12:22 main fw re-flashed from the Pi (same bin d6b318b6 as 12-08 14:57). Pi drive test S,0.3,0.3 lifted: LF .286 LR .292
  RF .294 RR .294 m/s, PWM L 112-122 R 111-119, stop 0.30 s, 1399 T lines, gyro rest −0.002 °/s, no faults → ALL 4
  WHEELS MATCH (yesterday RF 0.12-0.18). RF issue gone (likely a connection re-seated). Next: esp32_bridge on the Pi.
- 12:30 esp32_bridge on the Pi (ROS local-only: ROS_DISCOVERY_SERVER unset, domain 34, LOCALHOST range; .bashrc untouched):
  /wheel/odom 49.9 Hz, /imu 50.0 Hz, gz rest −0.0002 rad/s. /cmd_vel 0.30 m/s 3 s (lifted): vx mean 0.315, per-msg
  0.13-0.52 (40 counts/rev → ~1.2 counts per wheel per 20 ms = quantization noise; consider smoothing vx in the bridge
  or period-based speed from the fw), stop → vx 0 in 0.48 s, x 0.908 m, wz −0.008. accel Z at rest −8.54 m/s² (expected
  +9.8; pass-through fw→bridge, so rover orientation? ask). No bridge warnings, no ESP32 faults.
- 12:35 stage 5 IMU via ROS (upright, motor power OFF, hand turn): accel (−0.06, −1.34, +9.71) |a| 9.80 → Z up ✅
  (y −1.34 = ~8° roll: floor or IMU mount tilt). Left turn gz +0.73 rad/s, heading +85.6° (hand), back −1.1..−1.8°,
  drift ~1°/min after return. Wheel-odom yaw +2.8° (hand turn = skid). (Earlier −8.5 accel Z: rover was upside down.)
  STEP 7 bridge checks DONE: rates, cmd_vel drive, stop, IMU sign. Next: EKF / robot.launch on the Pi, then laptop RViz.
- 12:40 STEP 8 robot.launch.py on the Pi (lidar:=none, esp_port by-id, ROS local-only): nodes robot_state_publisher,
  esp32_bridge, ekf_filter_node ✅; /odom (EKF) 30.0 Hz, odom → base_footprint; TF odom→imu_link z 0.127,
  base_footprint→base_link z 0.033. Hand turn: EKF +89.3° (gyro +88.8, wheels +1.0 skid), back −0.6°; x/y stay 0.000.
  EKF yaw +1.7° before the turn (rover handled after calibration?). Only errors = normal SIGINT shutdown. PASS.
- 2026-12-10/11 floor spin tests (logs: Pi ~/rover_tests/logs/spin_*.csv, spin_wheels_*.csv; laptop
  data/esp32_logs/track_raw_*.csv): see "Where we are" for results; tuning deferred to Nav2 tuning.
