SIMPLE TEST SKETCHES - one part at a time
==========================================
Each folder is one small Arduino sketch. Flash it, open the serial monitor
(115200 baud, "No line ending"), follow the "Pass" line.
Pins: see ~/ros2_ws/docs/esp32/PIN_CONNECTIONS.txt

Build + flash (from ~/ros2_ws/src/explorer_bringup/firmware):
  arduino-cli compile --fqbn esp32:esp32:esp32doit-devkit-v1 esp32_tests/simple/t2_motors
  arduino-cli upload  --fqbn esp32:esp32:esp32doit-devkit-v1 -p /dev/ttyUSB0 esp32_tests/simple/t2_motors
Serial monitor:
  arduino-cli monitor -p /dev/ttyUSB0 -c baudrate=115200
After testing, flash the main firmware again (explorer_rover_esp32/).

Test             | Needs                       | Keys                    | Pass when
-----------------+-----------------------------+-------------------------+-----------------------------------------
t1_alive         | ESP32 + USB only            | any key                 | LED blinks, uptime counts, keys echo back
t2_motors        | motor battery ON, lifted    | w s a d 1 2 x + -       | w all fwd, s all rev, 1 left only,
                 |                             | (each run 2 s)          | 2 right only
t3_encoders      | motor battery OFF           | r = reset               | 1 hand turn = 40 counts on that wheel,
                 |                             |                         | others 0
t4_motor_speed   | motor battery ON, lifted    | w s 1 2 x + -           | running wheels similar m/s,
                 |                             | (each run 5 s)          | still side 0
t5_imu_id        | IMU wired on SPI            | none                    | a known chip ID, same every time
t6_all_motors_  | motor battery ON, lifted    | g start, x stop, + -    | report after run: all 4 wheels within
  report         | (fwd 5 s, pause, rev 5 s)   |                         | 15 %, no DEAD/LOW, longest gap < 60 ms
t7_drive_check   | motor battery ON, lifted    | g all, f b l r one run, | report after: fwd/back all 4 OK; left
                 | (5 s per run, open loop)    | x stop, + - PWM         | only = LF+LR turn, RF+RR still; right
                 |                             |                         | only = RF+RR turn, LF+LR still

Safety: laptop charger UNPLUGGED for any motor test (ground loop -> ESP32 freezes).
Motors always stop by themselves (2 s / 5 s) - no need to hurry with 'x'.
