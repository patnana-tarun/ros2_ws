/*
  EXPLORER ROVER - MAIN FIRMWARE (closed loop: kick start + PI, 2026-12-12)
  Six motors, three L298N drivers, four wheel encoders
  Per-side wheel-speed controller: KICK START + feed-forward + PI.

  WHY (floor tests 2026-12-12, docs/esp32/PWM_VALUES.txt): a side needs PWM 100-118 to START
  (static friction) but rolls at ~88 once moving; at constant PWM < ~88 the speed decays to a
  stall (stick-slip). So:
   KICK: on every start / direction change the side's PWM starts at max(100, feed-forward) and
         climbs +3 per 20 ms tick (cap 125) until the side's two encoders counted 4 edges
         (~2 cm of wheel travel) or 0.7 s passed; then the speed loop takes over.
   PI:   PWM = feed-forward(75 + 155*|v|) + trim + Kp*err + I, I clamped to +-40 PWM, frozen
         while the output is at a limit (anti-windup), reset on stop / direction change.
   2026-12-18: RIGHT side kicks 115..140, min run 90 (RF motor starts late); LEFT output +13 duty counts
         at the pin (DSO: left duty ~5 % below right at the same PWM).
   RE-KICK (stall boost): a side with a target whose two encoders stay silent for 300 ms is
         kicked again; a 4th stall within 4 s = "# FAULT: stalled" and everything stops.
         2026-12-18: each re-kick in the window pushes harder (kick start and cap +25 PWM per
         re-kick: cap 125 -> 150 -> 175 -> 191). Before, every re-kick topped out at 125 and Nav2
         turns on the floor ended in "LEFT side stalled" FAULTs.
   S targets with 0.02 <= |v| < 0.05 are raised to 0.05 m/s (slowest the loop can hold).
   Speed estimate: slot period, but never above what 1.4 x the time since the last edge allows
   (a slowing wheel is seen at once, not only at the next edge).
   1 s task watchdog on the loop: a frozen loop reboots the ESP32 (motors off via pull-downs).
  Keys: k/l Kp +-20, K/L Kp +-100, i/u Ki +-100.

  Board: ESP32 DOIT DEVKIT V1
  API: Arduino ESP32 Core 2.x LEDC API

  MOTOR WIRING
  Left side (all three L298N ENA inputs):
    PWM GPIO25, IN1 GPIO14, IN2 GPIO13
  Right side (all three L298N ENB inputs):
    PWM GPIO33, IN3 GPIO26, IN4 GPIO27
  (IN pins swapped vs. the original plan - matches the actual wiring.)

  ENCODERS (one channel per wheel):
    LF GPIO16, LR GPIO17, RF GPIO21, RR GPIO22
  One-channel encoders infer direction from the applied motor direction.
  This is not true quadrature direction sensing.
  NO encoder interrupts: motor noise makes the pins chatter (10k-35k false
  edges per 12 s). A hardware timer polls all 4 pins every 50 us and accepts
  a new level only after it stayed the same for 300 us (7 equal samples).
  Both edges are counted: disc = 20 slots -> 40 counts per wheel turn.
  Speed = one slot (2 counts) / time from edge n-2 to edge n, so the
  unequal slot/bar widths do not make the speed wobble.

  SOFT START / STOP: the applied PWM moves at most RAMP_STEP per 20 ms tick
  (0 -> MAX_DUTY in ~0.5 s). A direction change ramps to 0 first.
  Closed loop: the ramp is active ONLY while starting, stopping or reversing;
  once a side has reached the controller output, P acts freely (a slew limit
  would flatten the ZN oscillation). Open loop: always ramped.

  BASE PWM = floor feed-forward FF_OFFSET + FF_GAIN * |target| + per-side trim.
  WATCHDOG 1 s: send any drive key or ' ' (space = keep-alive) at least every second.

  IMU SPI pins reserved:
    SCK 18, MISO 19, MOSI 23, CS 5

  SERIAL COMMANDS (115200 baud, No line ending):
    w both sides forward; s both sides reverse; a/d spin; x stop
    1 left side forward only; 2 right side forward only
    + / - change target speed (0.025 m/s steps, 0.05..0.60)
    k / l Kp +20 / -20      K / L Kp +100 / -100
    [ / ] RIGHT base trim -2 / +2
    { / } LEFT base trim -2 / +2
    space keep-alive (refreshes the 1 s watchdog, prints nothing)
    T     TEST ONLY: stop the encoder poll timer to prove the stall guard works

  POLL-TIMER GUARD: every control tick the firmware checks that the 50 us
  encoder poll timer really ran (~400 polls per 20 ms). If it ran < 1/4 of
  that, the speeds are frozen -> motors stop at once (no ramp), targets are
  cleared, "# FAULT: poll timer stalled" is printed and the timer is restarted.

  NO-MOTION GUARD: if a side is driven at PWM >= 140 and neither of its two
  encoders counts for 0.5 s -> motors stop, "# FAULT: no encoder motion".

  ODOMETRY (step 5): ICM-20948 gyro on SPI (SCK 18, MISO 19, MOSI 23, CS 5),
  bias calibrated at boot (keep the rover still ~2 s). Every 20 ms:
    distance = mean of left/right encoder distance (direction = applied duty,
               or the side's LAST driven direction when the duty is 0: coasting,
               hand pushes; forward at boot)
    heading  = gyro (+ ENC_HEADING_WEIGHT x encoder heading change; 0 = gyro only,
               because skid-steer slip makes encoder turns wrong)
    x, y     = sum of distance along the mid-tick heading. CCW = positive (ROS).
  Encoder-only heading is logged separately (enc_heading_deg) to measure slip.
  Keys: O = zero odometry, c = re-calibrate gyro (only when motors are stopped).

  PI LINK (step 6, protocol of ~/ros2_ws esp32_bridge.py / fake_robot.py / esp32_check):
    lines may end in "*HH" = XOR of the characters before '*'; lines with one are checked.
    Pi -> ESP32  S,<left m/s>,<right m/s>   side speed targets (closed loop), 0.5 s watchdog
                 G                          re-measure the gyro bias (only while stopped)
    ESP32 -> Pi  T,<ms>,<lf>,<lr>,<rf>,<rr>,<gx>,<gy>,<gz>,<ax>,<ay>,<az>,<pwmL>,<pwmR>,<flags>*HH  50 Hz
                 wheel travel since boot in micrometres (signed), gyro rad/s (bias removed) and accel
                 m/s^2 in IMU CHIP axes (chip faces UP on this rover), averaged since the last line;
                 applied PWM per side; flags 1 = IMU ok, 2 = drive enabled, 4 = stopped by the watchdog
                 # <text>  log line
    Lines starting with 'S' or 'G' are collected until newline; every other character is a bench key.
    The first valid S line switches the output from debug CSV to T lines; key D switches back.
  SERIAL 115200 baud; CSV every 2nd control tick (25 Hz) - 230400 dropped
  characters on this board's CP2102 (2026-12-08). Control/odometry still 50 Hz.
    r reset encoder counts
    h reprint CSV header

  OPEN-LOOP MODE (for measuring START_PWM_* values):
    o  toggle open-loop mode (motors stop on every toggle)
    w/s/a/d/1/2/x  pick direction / side, as above
    .  raise open-loop PWM by 2      ,  lower by 2
    >  raise open-loop PWM by 10     <  lower by 10
    0  open-loop PWM = 0
  In open-loop mode the PWM goes straight to the driver: no Kp,
  no base PWM, no minimum-start clamp. Ramp up slowly from 0 and
  note the PWM where each wheel starts and keeps turning.
  Middle wheels (LM, RM) have no encoder: watch them by eye.

  LOGGING: one CSV row per 50 Hz control tick (every 20 ms).

  IMPORTANT (floor data, T0 run 5, 2026-12-07):
  1. Sides start rolling at PWM ~102-118 (varies run to run) and jump
     straight to ~0.25 m/s. Targets below ~0.25 m/s cannot be held with
     continuous PWM - do not hide this by changing PI gains.
  2. Per-motor START_PWM was NOT measured (decision 2026-12-07); the
     minimum is per side (MIN_RUN_PWM_*).
  3. Tune ZN at ~0.40 m/s, where speed rises smoothly with PWM.
*/

#include <Arduino.h>
#include <math.h>
#include "soc/gpio_reg.h"
#include <SPI.h>
#include "ICM_20948.h"   // SparkFun ICM-20948 library (tests/imu_gyro proved it on SPI)
#include <esp_task_wdt.h>

// ---------------- LEDC + TIMER API SHIM (core 2.x and 3.x) ----------------
// Core 2.x: ledcSetup/ledcAttachPin, ledcWrite(channel, duty).
// Core 3.x: ledcAttachChannel, ledcWrite(pin, duty).
// The rest of the sketch calls pwmSetup()/pwmWrite() only.
// The same switch selects the hardware-timer API (see startPollTimer()).
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  #define LEDC_CORE3 1
#else
  #define LEDC_CORE3 0
#endif

// ---------------- MOTOR PINS ----------------
const int L_PWM = 25;
// IN pins are SWAPPED between sides compared with the original plan:
// the left drivers' IN1/IN2 wires are physically on GPIO 14/13 and the
// right drivers' IN3/IN4 wires on GPIO 26/27 (found by diag_check probes,
// 2026-12-06). Fixed here in software instead of rewiring.
const int L_IN1 = 14;
const int L_IN2 = 13;

const int R_PWM = 33;
const int R_IN1 = 26;
const int R_IN2 = 27;

const bool INVERT_LEFT  = false;
const bool INVERT_RIGHT = false;

// ---------------- PWM ----------------
const int PWM_FREQ = 5000;
const int PWM_RES = 8;
const int PWM_CHANNEL_L = 0;
const int PWM_CHANNEL_R = 1;
const int MAX_DUTY = 191;
// LEFT DUTY COMPENSATION (2026-12-18, Hansika's DSO measurement): for the same PWM value the LEFT
// drivers' duty measured ~5 % lower than the RIGHT. +13 counts (5 % of 255) is added to every
// non-zero left output at the pin, in all modes; the control loop and the T lines still use the
// uncompensated value. 0 = off.
const int LEFT_DUTY_COMP = 13;

void pwmSetup(int pin, int channel) {
#if LEDC_CORE3
  ledcAttachChannel(pin, PWM_FREQ, PWM_RES, channel);
#else
  ledcSetup(channel, PWM_FREQ, PWM_RES);
  ledcAttachPin(pin, channel);
#endif
}

void pwmWrite(int pin, int channel, int duty) {
#if LEDC_CORE3
  (void)channel;
  ledcWrite(pin, duty);
#else
  (void)pin;
  ledcWrite(channel, duty);
#endif
}

// Floor feed-forward (ROLLING PWM, 2026-12-12, LM2596 11 V, charged battery):
//   PWM ~= 75 + 155 * speed[m/s], fits 0.085-0.40 m/s, forward ~= reverse
//   (long hold PWM 88 -> 0.09 m/s; T0 run13 106 -> 0.20, 134 -> 0.40). See docs/esp32/PWM_VALUES.txt.
const float FF_OFFSET = 75.0f;
const float FF_GAIN = 155.0f;

// Lowest PWM the P term may push a side to while a target is set.
// Deliberately BELOW the floor start PWM (~102-118): a rolling side keeps
// turning lower than it starts, and P must be able to swing both ways
// around the base during ZN (a clamp at the base would cut the oscillation).
// 2026-12-12: 80 (85 = ~0.09 m/s blocked low speeds; < 80 never keeps rolling on the floor).
const int MIN_RUN_PWM_LEFT = 80;
const int MIN_RUN_PWM_RIGHT = 90;      // 2026-12-18: RF motor needs more voltage to turn (Hansika) - was 80

// ---------------- KICK START / STALL RE-KICK (2026-12-12) ----------------
const int KICK_START_PWM = 100;        // floor start PWM 100-118 (varies run to run)
// Per side (0 = left, 1 = right). 2026-12-18: the RF motor starts at a higher voltage than the others
// (Hansika), so the right side kicks from 115 (cap 140); RF read 0 while RR turned at PWM 120-150.
const int KICK_START_SIDE[2] = {100, 115};
const int KICK_MAX_SIDE[2] = {125, 140};
const int KICK_STEP = 3;               // + per 20 ms tick while no motion yet
const int KICK_MAX_PWM = 125;
const uint32_t KICK_MAX_MS = 700;      // give up the kick after this; stall logic takes over
const uint32_t KICK_DONE_COUNTS = 4;   // counts of the side's 2 encoders since kick start (~2 cm)
const uint32_t STALL_MS = 300;         // side silent this long while driven -> re-kick
const int REKICK_LIMIT = 3;            // re-kicks allowed per window, the next stall = FAULT
const uint32_t REKICK_WINDOW_MS = 4000;   // re-kicks come ~1 s apart (0.7 s kick + 0.3 s stall)
// HEADING HOLD (2026-12-19): a straight command (both sides equal, same sign, >= HOLD_MIN_SPEED)
// keeps the heading it started with, from the gyro: the sides drift apart on the floor (weak wheels,
// weight), so equal wheel speeds alone curve. Correction dv (m/s) = KP*heading error - KD*yaw rate
// + I, added to the right side and taken from the left (CCW = +); clamped to HOLD_MAX and to half
// the side speed. Only with a calibrated gyro. Key 'y' toggles it on the bench.
const float HOLD_KP = 0.6f;            // m/s per rad of heading error (5 deg -> 0.05 m/s)
const float HOLD_KD = 0.04f;           // m/s per rad/s of yaw rate (damping)
const float HOLD_KI = 0.3f;            // m/s per rad*s (removes a constant side mismatch)
const float HOLD_I_MAX = 0.04f;        // m/s
const float HOLD_MAX = 0.08f;          // m/s, total correction per side
const float HOLD_MIN_SPEED = 0.05f;    // m/s, slower straight commands are not held
const float HOLD_STRAIGHT_TOL = 0.005f; // m/s, |left - right| below this = a straight command
bool headingHold = true;
bool gyroCalOk = false;                // last gyro calibration accepted
bool holdOn = false;
int holdDir = 0;
float holdYaw = 0.0f;                  // rad turned since the straight command started (CCW +)
float holdInteg = 0.0f;
float holdDv = 0.0f;                   // last correction (m/s), for the 'p' printout
// STUCK BOOST (2026-12-19, user's request): while a side runs well under its target (encoders) or a
// spin does not turn the body (gyro), extra PWM ramps up on top of the speed loop; once it moves
// again the extra ramps back down, so the side returns to the wanted speed. The kick / re-kick
// handle starts and dead stops; the no-motion guard (0.5 s without counts) still stops everything.
const float BOOST_SIDE_STUCK = 0.5f;   // side measured < this x target = stuck
const float BOOST_SIDE_MOVING = 0.8f;  // side measured >= this x target = moving again
const float BOOST_TURN_STUCK = 0.4f;   // spin: gyro rate < this x commanded rate = stuck
const float BOOST_TURN_MOVING = 0.6f;  // spin: gyro rate >= this x commanded rate = turning again
const float BOOST_TRACK = 0.50f;       // m, effective track for the commanded spin rate (robot.yaml)
const float BOOST_MIN_TARGET = 0.05f;  // m/s, slower sides are not boosted
const uint32_t BOOST_DELAY_MS = 150;   // stuck this long before the boost starts
const float BOOST_UP = 200.0f;         // PWM per second while stuck
const float BOOST_DOWN = 600.0f;       // PWM per second once moving again
bool stuckBoost = true;                // key 'j' toggles it
float boostPwm[2] = {0.0f, 0.0f};
float boostPeak[2] = {0.0f, 0.0f};
uint32_t stuckSinceMs[2] = {0, 0};
uint32_t boostCount = 0;
const int REKICK_BOOST_PWM = 25;       // stall boost: + this to the kick start and cap per re-kick
const float MIN_HOLD_SPEED = 0.05f;    // S targets 0.02..0.05 are raised to this (m/s)

// ---------------- ENCODERS ----------------
const int ENC_PIN[4] = {16, 17, 21, 22}; // LF, LR, RF, RR
const char* ENC_NAME[4] = {"LF", "LR", "RF", "RR"};

// Disc = 20 slots. BOTH filtered edges are counted -> 40 counts/rev.
const float TICKS_PER_REV = 40.0f;
const float WHEEL_DIAM_M = 0.0657f;   // EFFECTIVE diameter: 63 mm nominal x 1.0436 (3 floor drive runs vs tape, 2026-12-08)
const float WHEEL_CIRCUMFERENCE = PI * WHEEL_DIAM_M;
const float METRES_PER_TICK = WHEEL_CIRCUMFERENCE / TICKS_PER_REV; // ~4.95 mm
const float METRES_PER_SLOT = 2.0f * METRES_PER_TICK;              // 1/20 rev

// Pulse-period measurement gives much better low-speed resolution than
// counting only 20 ms windows. A stale pulse interval is treated as stopped.
const uint32_t NO_PULSE_TIMEOUT_US = 350000UL;
const float SPEED_FILTER_ALPHA = 0.35f;
const bool SIDE_SPEED_SLOWER = false;  // side loop uses the slower wheel (true) or the mean (false).
                                       // true tried 2026-12-15: LF stayed 0 at PWM 191, left spins turned less.

// Polled stable-level filter (ported from tests/diag_check filterPoll()).
// Real levels last > 1 ms (8 ms per edge at 0.6 m/s); noise lasts ns-us.
// Upper speed limit of this filter: half a slot must last > 300 us,
// i.e. < ~40 wheel rev/s - far above anything this rover does.
const uint32_t POLL_US = 50;
const uint8_t STABLE_POLLS = 7;  // 7 equal samples 50 us apart = 300 us stable
const uint32_t TIMEOUT_POLLS = NO_PULSE_TIMEOUT_US / POLL_US;

// ---------------- ZN P-ONLY TUNING PARAMETERS ----------------
// Integral and derivative action are deliberately disabled.
// Controller output = BASE_PWM + Kp * speed_error.
//
// BASE_PWM comes from the floor feed-forward (+ trim keys). With Kp = 0
// check each side runs close to target; then raise Kp to find Ku and Pu.
// Plant gain on the floor ~ 1/120 (m/s) per PWM.
//
// Kp units: PWM counts per (m/s).
float Kp = 300.0f;   // 2026-12-12: 14 PWM span 0.04 -> 0.13 m/s, so 600 is too strong at low speed
float Ki = 600.0f;   // PWM per (m/s * s): integral time ~0.5 s
const float KI_STEP = 100.0f;
const float INTEG_MAX = 40.0f;   // PWM
const float KP_STEP = 20.0f;
const float KP_BIG_STEP = 100.0f;

int trimLeft = 0;      // { } keys
int trimRight = 0;     // [ ] keys
int basePwmLeft = 0;   // computed every tick (logged in CSV)
int basePwmRight = 0;

float targetSpeed = 0.40f;
float tgtL = 0.0f;
float tgtR = 0.0f;

// ---------------- OPEN-LOOP MODE ----------------
bool openLoop = false;
int olPwm = 0;     // magnitude, 0..MAX_DUTY, no minimum clamp
int olDirL = 0;    // -1, 0, +1
int olDirR = 0;

// ---------------- CONTROL TIMING ----------------
const uint32_t LOOP_INTERVAL_MS = 20; // 50 Hz
const int PRINT_EVERY_N_LOOPS = 2;    // 2 = CSV row every 2nd tick (25 Hz) - keeps 115200 baud under ~45 % load
const uint32_t WATCHDOG_MS = 1000;   // bench keys: stop within 1 s if keys stop
const uint32_t S_CMD_TIMEOUT_MS = 500; // Pi S commands: final 0.5 s watchdog
const float MAX_S_SPEED = 0.45f;       // m/s per side (top speed on 11 V is ~0.42)
const float MIN_S_SPEED = 0.02f;       // |target| below this = stop (Nav2 creep values)
uint32_t cmdTimeoutMs = WATCHDOG_MS;   // set by the last command source
bool watchdogStopped = false;          // flag 4 in T lines, cleared by the next S
bool piMode = false;                   // true: T telemetry lines instead of debug CSV
bool rxSkipToNewline = false;          // after boot: drop input up to the next newline (no half lines)
uint32_t rxSkipStartMs = 0;

// Soft start / stop: max change of the APPLIED duty per control tick.
const uint32_t RAMP_MS = 500;  // 0 -> MAX_DUTY time
const int RAMP_STEP = (MAX_DUTY * (int)LOOP_INTERVAL_MS + (int)RAMP_MS - 1) / (int)RAMP_MS; // = 8

// ---------------- TIMER-POLLED ENCODER FILTER ----------------
// Everything the ISR touches lives in RAM (flash may be busy when it runs).
DRAM_ATTR const uint8_t ENC_BIT[4] = {16, 17, 21, 22}; // = ENC_PIN, all < 32

hw_timer_t* pollTimer = nullptr;
portMUX_TYPE encMux = portMUX_INITIALIZER_UNLOCKED;

// Time base = number of 50 us polls (wraps after ~59 h).
volatile uint32_t pollTick = 0;
volatile uint32_t encCount[4] = {0, 0, 0, 0};    // filtered edges, both directions
volatile uint32_t edgeTick[4] = {0, 0, 0, 0};    // tick of the latest accepted edge
volatile uint32_t prevEdgeTick[4] = {0, 0, 0, 0}; // tick of the edge before it
volatile uint32_t slotTicks[4] = {0, 0, 0, 0};   // edge n-2 -> edge n = one slot period
volatile uint8_t edgesSeen[4] = {0, 0, 0, 0};    // 0..3 since last reset / timeout
volatile uint32_t noiseFlips[4] = {0, 0, 0, 0};  // new levels that died before 300 us

// ISR-only filter state.
uint8_t candLvl[4], accLvl[4], runLen[4];

// Not 'inline': inline + IRAM_ATTR causes an l32r linker error on ESP32.
void IRAM_ATTR onPollTimer() {
  uint32_t in = REG_READ(GPIO_IN_REG);  // all 4 pins in one read
  portENTER_CRITICAL_ISR(&encMux);
  uint32_t t = pollTick + 1;
  pollTick = t;
  for (int i = 0; i < 4; i++) {
    uint8_t l = (in >> ENC_BIT[i]) & 1;
    if (l != candLvl[i]) {
      if (candLvl[i] != accLvl[i]) noiseFlips[i] = noiseFlips[i] + 1;  // candidate died young
      candLvl[i] = l;
      runLen[i] = 1;
    } else if (runLen[i] < STABLE_POLLS) {
      runLen[i]++;
      if (runLen[i] == STABLE_POLLS && l != accLvl[i]) {
        // Level held 300 us -> real edge.
        accLvl[i] = l;
        encCount[i] = encCount[i] + 1;
        // After a long pause, old timestamps are meaningless: restart.
        if (edgesSeen[i] > 0 && (t - edgeTick[i]) > TIMEOUT_POLLS) edgesSeen[i] = 0;
        if (edgesSeen[i] >= 2) slotTicks[i] = t - prevEdgeTick[i];
        if (edgesSeen[i] < 3) edgesSeen[i] = edgesSeen[i] + 1;  // 3 = slotTicks is fresh
        prevEdgeTick[i] = edgeTick[i];
        edgeTick[i] = t;
      }
    }
  }
  portEXIT_CRITICAL_ISR(&encMux);
}

void startPollTimer() {
#if LEDC_CORE3
  pollTimer = timerBegin(1000000);                 // 1 MHz -> 1 us per count
  timerAttachInterrupt(pollTimer, &onPollTimer);
  timerAlarm(pollTimer, POLL_US, true, 0);
#else
  pollTimer = timerBegin(0, 80, true);             // 80 MHz / 80 = 1 us
  timerAttachInterrupt(pollTimer, &onPollTimer, true);
  timerAlarmWrite(pollTimer, POLL_US, true);
  timerAlarmEnable(pollTimer);
#endif
}

// Stop and restart the poll timer (used by the stall guard).
void restartPollTimer() {
  if (pollTimer) timerEnd(pollTimer);
  pollTimer = nullptr;
  uint32_t in = REG_READ(GPIO_IN_REG);
  portENTER_CRITICAL(&encMux);
  for (int i = 0; i < 4; i++) {
    candLvl[i] = accLvl[i] = (in >> ENC_BIT[i]) & 1;
    runLen[i] = STABLE_POLLS;
    edgesSeen[i] = 0;          // old timestamps are stale
  }
  portEXIT_CRITICAL(&encMux);
  startPollTimer();
}

uint32_t readPollTick() {
  portENTER_CRITICAL(&encMux);
  uint32_t t = pollTick;
  portEXIT_CRITICAL(&encMux);
  return t;
}

// Use output references instead of returning a user-defined struct.
// This avoids an Arduino IDE 1.8.x auto-prototype ordering issue.
void readEncoder(int i, uint32_t &count, uint32_t &lastEdge,
                 uint32_t &period, uint32_t &flips) {
  portENTER_CRITICAL(&encMux);
  count = encCount[i];
  lastEdge = edgeTick[i];
  period = (edgesSeen[i] >= 3) ? slotTicks[i] : 0;
  flips = noiseFlips[i];
  portEXIT_CRITICAL(&encMux);
}

// ---------------- SPEED AND CONTROL STATE ----------------
float wheelSpeed[4] = {0, 0, 0, 0}; // signed m/s
float measuredLeft = 0;
float measuredRight = 0;

int pwmL = 0;  // WANTED duty (controller / open-loop), signed
int pwmR = 0;
int outL = 0;  // APPLIED duty after the soft ramp, signed
int outR = 0;
bool rampL = false;  // true while starting / stopping / reversing (closed loop)
bool rampR = false;

uint32_t lastLoopMs = 0;
uint32_t lastPollTickSeen = 0;   // stall guard
uint32_t pollStallCount = 0;

// NO-MOTION GUARD: a side driven at >= NO_MOTION_PWM whose two encoders show
// no count for NO_MOTION_MS -> stop everything. Catches dead/unplugged encoders
// (closed loop would otherwise push PWM to max) and stalled/blocked wheels.
const int NO_MOTION_PWM = 140;
const uint32_t NO_MOTION_MS = 500;
uint32_t lastSideCnt[2] = {0, 0};
uint32_t lastSideMoveMs[2] = {0, 0};
uint32_t noMotionFaults = 0;

// Per-side kick / PI state (0 = left, 1 = right)
bool kicking[2] = {false, false};
int kickPwm[2] = {0, 0};
int kickBoost[2] = {0, 0};             // stall boost of the running kick (0 on a fresh start)
uint32_t kickStartMs[2] = {0, 0};
uint32_t kickCnt0[2] = {0, 0};
float integ[2] = {0.0f, 0.0f};
uint32_t ctlLastCnt[2] = {0, 0};
uint32_t ctlLastMoveMs[2] = {0, 0};
int rekickN[2] = {0, 0};
uint32_t rekickWinMs[2] = {0, 0};
uint32_t kickCount = 0, rekickCount = 0, stallFaults = 0;
bool wdtOn = false;

// ---------------- IMU + ODOMETRY ----------------
const int IMU_SCK = 18, IMU_MISO = 19, IMU_MOSI = 23, IMU_CS = 5;
const uint32_t IMU_SPI_HZ = 4000000;
const uint32_t IMU_READ_US = 10000;      // gyro read + integrate at 100 Hz
const uint32_t GYRO_CAL_MS = 2000;
const float TRACK_WIDTH_M = 0.188f;      // wheel centre to wheel centre (Hansika 2026-12-08)
const float ENC_HEADING_WEIGHT = 0.0f;   // 0 = heading from gyro only
ICM_20948_SPI imu;
bool imuOk = false;
float gyroBiasZ = 0.0f;                  // deg/s
float gyroBiasX = 0.0f, gyroBiasY = 0.0f; // deg/s
double sumG[3] = {0, 0, 0}, sumA[3] = {0, 0, 0};   // IMU sums since the last T line (rad/s, m/s^2)
int imuN = 0;
float lastG[3] = {0, 0, 0}, lastA[3] = {0, 0, 0};
double travelM[4] = {0, 0, 0, 0};        // signed wheel travel since boot (LF, LR, RF, RR), m
float gyroZ = 0.0f;                      // deg/s, bias removed (latest)
float gyroDeltaDeg = 0.0f;               // gyro turn since the last odometry tick
uint32_t lastImuUs = 0;
float odoX = 0.0f, odoY = 0.0f;          // m
float odoHeading = 0.0f;                 // rad (fused, here = gyro)
float encHeading = 0.0f;                 // rad (encoders only, for slip comparison)
uint32_t odoPrevCnt[4] = {0, 0, 0, 0};
int lastDirL = 1, lastDirR = 1;          // last driven direction per side
int loopsSincePrint = 0;
uint32_t lastCmdMs = 0;

// Direction of each side (-1, 0, +1), used to give the single-channel
// encoders a sign. Taken from the APPLIED duty, so while a side ramps
// down before reversing it still reads its true (old) direction.
// Applied duty 0 -> 0: coasting ticks are ignored.
int sideDir(bool left) {
  int o = left ? outL : outR;
  return (o > 0) ? 1 : (o < 0) ? -1 : 0;
}

// ---------------- MOTOR OUTPUT ----------------
void driveSide(int pin, int channel, int in1, int in2, int command, bool invert, int extra = 0) {
  if (invert) command = -command;
  command = constrain(command, -MAX_DUTY, MAX_DUTY);
  if (command != 0) command += (command > 0) ? extra : -extra;   // per-side duty compensation

  if (command == 0) {
    digitalWrite(in1, LOW);
    digitalWrite(in2, LOW);
    pwmWrite(pin, channel, 0);
    return;
  }

  if (command > 0) {
    digitalWrite(in1, HIGH);
    digitalWrite(in2, LOW);
  } else {
    digitalWrite(in1, LOW);
    digitalWrite(in2, HIGH);
  }

  pwmWrite(pin, channel, abs(command));
}

// Move the applied duty one ramp step toward the wanted duty.
// A sign change goes through 0 first (soft stop, then soft start).
int slewToward(int cur, int want) {
  if ((cur > 0 && want < 0) || (cur < 0 && want > 0)) want = 0;
  if (want > cur + RAMP_STEP) return cur + RAMP_STEP;
  if (want < cur - RAMP_STEP) return cur - RAMP_STEP;
  return want;
}

// Called once per control tick: ramp (if active), then drive the pins.
// Open loop: always ramped. Closed loop: ramped only during a start/stop/
// reverse episode, which ends once the applied duty meets the wanted duty.
void applyMotorOutputs() {
  outL = (openLoop || rampL) ? slewToward(outL, pwmL) : pwmL;
  outR = (openLoop || rampR) ? slewToward(outR, pwmR) : pwmR;
  if (outL == pwmL) rampL = false;
  if (outR == pwmR) rampR = false;
  if (outL != 0) lastDirL = (outL > 0) ? 1 : -1;
  if (outR != 0) lastDirR = (outR > 0) ? 1 : -1;
  driveSide(L_PWM, PWM_CHANNEL_L, L_IN1, L_IN2, outL, INVERT_LEFT, LEFT_DUTY_COMP);
  driveSide(R_PWM, PWM_CHANNEL_R, R_IN1, R_IN2, outR, INVERT_RIGHT);
}

// Hard stop, no ramp: only used at boot.
void motorsOffNow() {
  pwmL = pwmR = outL = outR = 0;
  driveSide(L_PWM, PWM_CHANNEL_L, L_IN1, L_IN2, 0, INVERT_LEFT);
  driveSide(R_PWM, PWM_CHANNEL_R, R_IN1, R_IN2, 0, INVERT_RIGHT);
}

void applyOpenLoop() {
  pwmL = olDirL * olPwm;
  pwmR = olDirR * olPwm;
}

int dirOf(float t) {
  return (t > 0.001f) ? 1 : (t < -0.001f) ? -1 : 0;
}

uint32_t sideCount(int sd) {
  uint32_t c1, c2, le, per, fl;
  readEncoder(2 * sd, c1, le, per, fl);
  readEncoder(2 * sd + 1, c2, le, per, fl);
  return c1 + c2;
}

// Arm (on = true) or cancel a kick for one side. The kick PWM is set on the first control tick.
void startKick(int sd, bool on) {
  kicking[sd] = on;
  kickPwm[sd] = 0;
  kickBoost[sd] = 0;
  kickStartMs[sd] = millis();
  kickCnt0[sd] = sideCount(sd);
  ctlLastCnt[sd] = kickCnt0[sd];
  ctlLastMoveMs[sd] = millis();
  if (!on) { rekickN[sd] = 0; }
}

// In open-loop mode the direction keys set olDirL/olDirR instead of
// speed targets. Magnitudes are only used for their sign.
void setTargets(float left, float right) {
  if (openLoop) {
    olDirL = (left > 0.001f) ? 1 : (left < -0.001f) ? -1 : 0;
    olDirR = (right > 0.001f) ? 1 : (right < -0.001f) ? -1 : 0;
    lastCmdMs = millis();
    applyOpenLoop();   // sets the wanted duty; the next tick ramps to it
    return;
  }

  // A change of direction (incl. to/from stop) starts a soft-ramp episode,
  // and a new start / direction change needs a kick (fresh integral).
  if (dirOf(left) != dirOf(tgtL)) { rampL = true; startKick(0, dirOf(left) != 0); integ[0] = 0.0f; }
  if (dirOf(right) != dirOf(tgtR)) { rampR = true; startKick(1, dirOf(right) != 0); integ[1] = 0.0f; }
  tgtL = left;
  tgtR = right;
  lastCmdMs = millis();

  if (fabsf(left) < 0.001f) pwmL = 0;
  if (fabsf(right) < 0.001f) pwmR = 0;
}

// ---------------- ENCODER SPEED ESTIMATION ----------------
void updateEncoders() {
  uint32_t nowTick = readPollTick();

  for (int i = 0; i < 4; i++) {
    uint32_t count, lastEdge, period, flips;
    readEncoder(i, count, lastEdge, period, flips);
    float rawSpeed = 0.0f;

    // period = one full slot (edge n-2 -> n) in 50 us polls; 0 = not valid yet.
    uint32_t sinceEdge = nowTick - lastEdge;
    if (period > 0 && sinceEdge <= TIMEOUT_POLLS) {
      // A slowing wheel: the time since the last edge already exceeds what the last slot allows.
      // Factor 1.4 (not 2): slot and bar differ in width, and 2 x the longer half made the estimate
      // ~6 % low at steady speed (step test 2026-12-12: firmware 0.304 vs counts 0.323 m/s).
      uint32_t slow = sinceEdge + (2 * sinceEdge) / 5;   // 1.4 x
      uint32_t p = (slow > period) ? slow : period;
      rawSpeed = METRES_PER_SLOT / (p * (POLL_US / 1000000.0f));
    }

    // Direction is inferred from the applied side direction.
    // At zero command, speed is forced to zero; coasting direction is unknown.
    float direction = (float)sideDir(i < 2);

    rawSpeed *= direction;

    // Low-pass filter reduces pulse-to-pulse jitter.
    wheelSpeed[i] += SPEED_FILTER_ALPHA * (rawSpeed - wheelSpeed[i]);

    if (direction == 0.0f) wheelSpeed[i] = 0.0f;
  }

  measuredLeft = sideSpeed(wheelSpeed[0], wheelSpeed[1]);
  measuredRight = sideSpeed(wheelSpeed[2], wheelSpeed[3]);
}

// Speed the side loop controls on (2026-12-15): the SLOWER of its two encoder wheels. The mean let a
// stuck wheel (0) + a slipping wheel (2x) read "on target", so the loop never pushed the stuck one
// (LF in left spins). false = old mean. Stall / no-motion guards use the side's counts, not this.
float sideSpeed(float a, float b) {
  if (!SIDE_SPEED_SLOWER) return (a + b) * 0.5f;
  return (fabsf(a) < fabsf(b)) ? a : b;
}

// ---------------- IMU ----------------
// Average the gyro for GYRO_CAL_MS with the rover still. Motors must be stopped.
void calibrateGyro() {
  if (!imuOk) return;
  Serial.println("# gyro calibration: keep the rover STILL for 2 s");
  double sx = 0, sy = 0, sz = 0, sz2 = 0;
  int n = 0;
  uint32_t t0 = millis();
  while (millis() - t0 < GYRO_CAL_MS) {
    if (imu.dataReady()) {
      imu.getAGMT();
      float gz = imu.gyrZ();
      sx += imu.gyrX(); sy += imu.gyrY();
      sz += gz; sz2 += (double)gz * gz; n++;
    }
    if (wdtOn) esp_task_wdt_reset();
    delay(5);
  }
  if (n < 50) { Serial.println("# gyro calibration FAILED (too few samples)"); return; }
  float m = sz / n;
  float sd = sqrt(sz2 / n - (double)m * m);
  if (sd > 0.5f) {
    Serial.printf("# gyro calibration REJECTED: rover moved (sd %.2f deg/s) - press c to retry\n", sd);
    gyroCalOk = false;
    return;
  }
  gyroBiasZ = m;
  gyroCalOk = true;
  gyroBiasX = sx / n;
  gyroBiasY = sy / n;
  gyroDeltaDeg = 0.0f;
  lastImuUs = micros();
  Serial.printf("# gyro bias %.3f %.3f %.3f deg/s (%d samples, Z sd %.3f)\n", gyroBiasX, gyroBiasY, gyroBiasZ, n, sd);
}

void setupImu() {
  pinMode(IMU_CS, OUTPUT);
  digitalWrite(IMU_CS, HIGH);
  SPI.begin(IMU_SCK, IMU_MISO, IMU_MOSI, IMU_CS);
  for (int tries = 0; tries < 5 && !imuOk; tries++) {
    imu.begin(IMU_CS, SPI, IMU_SPI_HZ);
    imuOk = (imu.status == ICM_20948_Stat_Ok);
    if (!imuOk) delay(300);
  }
  if (!imuOk) {
    Serial.printf("# IMU NOT FOUND (%s) - heading falls back to encoders\n", imu.statusString());
    return;
  }
  ICM_20948_fss_t fss;
  fss.a = gpm2;
  fss.g = dps250;
  imu.setFullScale(ICM_20948_Internal_Acc | ICM_20948_Internal_Gyr, fss);
  ICM_20948_dlpcfg_t dl;
  dl.a = acc_d50bw4_n68bw8;
  dl.g = gyr_d51bw2_n73bw3;
  imu.setDLPFcfg(ICM_20948_Internal_Acc | ICM_20948_Internal_Gyr, dl);
  imu.enableDLPF(ICM_20948_Internal_Acc, true);
  imu.enableDLPF(ICM_20948_Internal_Gyr, true);
  Serial.println("# IMU ICM-20948 OK (gyro 250 dps, DLPF ~51 Hz)");
  calibrateGyro();
}

// Called every loop pass: integrate the gyro at ~100 Hz (non-blocking).
void updateImu() {
  if (!imuOk) return;
  uint32_t nowUs = micros();
  if (nowUs - lastImuUs < IMU_READ_US) return;
  if (!imu.dataReady()) return;
  float dt = (nowUs - lastImuUs) / 1000000.0f;
  lastImuUs = nowUs;
  imu.getAGMT();
  gyroZ = imu.gyrZ() - gyroBiasZ;
  gyroDeltaDeg += gyroZ * dt;
  if (holdOn) holdYaw += gyroZ * dt * (PI / 180.0f);
  const float D2R = PI / 180.0f, MG2MS2 = 9.80665f / 1000.0f;
  sumG[0] += (imu.gyrX() - gyroBiasX) * D2R;
  sumG[1] += (imu.gyrY() - gyroBiasY) * D2R;
  sumG[2] += gyroZ * D2R;
  sumA[0] += imu.accX() * MG2MS2;
  sumA[1] += imu.accY() * MG2MS2;
  sumA[2] += imu.accZ() * MG2MS2;
  imuN++;
}

// ---------------- ODOMETRY ----------------
void resetOdometry() {
  odoX = odoY = 0.0f;
  odoHeading = encHeading = 0.0f;
  gyroDeltaDeg = 0.0f;
  for (int i = 0; i < 4; i++) {
    uint32_t c, le, per, fl;
    readEncoder(i, c, le, per, fl);
    odoPrevCnt[i] = c;
  }
}

// Called once per 20 ms control tick, after updateEncoders().
void updateOdometry() {
  float d[4];
  for (int i = 0; i < 4; i++) {
    uint32_t c, le, per, fl;
    readEncoder(i, c, le, per, fl);
    uint32_t dc = c - odoPrevCnt[i];
    odoPrevCnt[i] = c;
    int o = (i < 2) ? outL : outR;
    int dir = (o > 0) ? 1 : (o < 0) ? -1 : ((i < 2) ? lastDirL : lastDirR);
    d[i] = dir * (float)dc * METRES_PER_TICK;
    travelM[i] += d[i];
  }
  float dL = 0.5f * (d[0] + d[1]);
  float dR = 0.5f * (d[2] + d[3]);
  float dist = 0.5f * (dL + dR);
  float dEnc = (dR - dL) / TRACK_WIDTH_M;          // rad, CCW positive
  encHeading += dEnc;

  float dGyro = gyroDeltaDeg * (PI / 180.0f);
  gyroDeltaDeg = 0.0f;
  float dTheta = imuOk ? ((1.0f - ENC_HEADING_WEIGHT) * dGyro + ENC_HEADING_WEIGHT * dEnc) : dEnc;

  float mid = odoHeading + 0.5f * dTheta;
  odoX += dist * cosf(mid);
  odoY += dist * sinf(mid);
  odoHeading += dTheta;
}

// ---------------- PI LINK ----------------
uint8_t xorSum(const char *t) {
  uint8_t c = 0;
  while (*t) c ^= (uint8_t)*t++;
  return c;
}

// One complete line from the Pi (without the newline).
void handleLine(char *line) {
  char *star = strchr(line, '*');
  if (star) {
    *star = 0;
    if (strtoul(star + 1, nullptr, 16) != xorSum(line)) {
      Serial.println("# ERR checksum");
      return;
    }
  }
  float l, r;
  if (sscanf(line, "S,%f,%f", &l, &r) == 2) {
    if (openLoop) {                       // the Pi always means closed loop
      openLoop = false;
      olPwm = 0;
      olDirL = olDirR = 0;
      Serial.println("# S: open loop switched off");
    }
    l = constrain(l, -MAX_S_SPEED, MAX_S_SPEED);
    r = constrain(r, -MAX_S_SPEED, MAX_S_SPEED);
    if (fabsf(l) < MIN_S_SPEED) l = 0.0f;
    if (fabsf(r) < MIN_S_SPEED) r = 0.0f;
    if (l != 0.0f && fabsf(l) < MIN_HOLD_SPEED) l = copysignf(MIN_HOLD_SPEED, l);   // (a): creep, not stop
    if (r != 0.0f && fabsf(r) < MIN_HOLD_SPEED) r = copysignf(MIN_HOLD_SPEED, r);
    setTargets(l, r);
    cmdTimeoutMs = S_CMD_TIMEOUT_MS;
    watchdogStopped = false;
    if (!piMode) {
      piMode = true;
      Serial.println("# Pi link: T telemetry ON (key D = back to debug CSV)");
    }
    return;
  }
  if (strcmp(line, "G") == 0) {
    if (outL || outR || fabsf(tgtL) > 0.001f || fabsf(tgtR) > 0.001f) Serial.println("# ERR stop the robot before G");
    else calibrateGyro();
    return;
  }
  Serial.printf("# ERR unknown command '%s'\n", line);
}

// One T line (50 Hz in Pi mode).
void sendTelemetry() {
  float g[3], a[3];
  if (imuN > 0) {
    for (int k = 0; k < 3; k++) {
      lastG[k] = sumG[k] / imuN;
      lastA[k] = sumA[k] / imuN;
      sumG[k] = sumA[k] = 0.0;
    }
    imuN = 0;
  }
  for (int k = 0; k < 3; k++) { g[k] = lastG[k]; a[k] = lastA[k]; }
  uint8_t flags = (imuOk ? 1 : 0) | 2 | (watchdogStopped ? 4 : 0);
  char buf[200];
  snprintf(buf, sizeof(buf), "T,%lu,%ld,%ld,%ld,%ld,%.5f,%.5f,%.5f,%.3f,%.3f,%.3f,%d,%d,%u",
           (unsigned long)millis(),
           (long)llround(travelM[0] * 1e6), (long)llround(travelM[1] * 1e6),
           (long)llround(travelM[2] * 1e6), (long)llround(travelM[3] * 1e6),
           g[0], g[1], g[2], a[0], a[1], a[2], outL, outR, (unsigned)flags);
  Serial.printf("%s*%02X\n", buf, xorSum(buf));
}

// ---------------- NO-MOTION GUARD ----------------
void checkNoMotion() {
  uint32_t nowMs = millis();
  for (int sd = 0; sd < 2; sd++) {
    uint32_t c1, c2, le, per, fl;
    readEncoder(2 * sd, c1, le, per, fl);
    readEncoder(2 * sd + 1, c2, le, per, fl);
    uint32_t c = c1 + c2;
    int o = (sd == 0) ? outL : outR;
    if (c != lastSideCnt[sd] || abs(o) < NO_MOTION_PWM) lastSideMoveMs[sd] = nowMs;
    lastSideCnt[sd] = c;
    if (nowMs - lastSideMoveMs[sd] > NO_MOTION_MS) {
      motorsOffNow();
      tgtL = tgtR = 0.0f;
      olDirL = olDirR = 0;
      olPwm = 0;
      rampL = rampR = false;
      noMotionFaults++;
      Serial.printf("# FAULT: no encoder motion on %s side at PWM %d for %lu ms - motors stopped, total %lu\n",
                    sd == 0 ? "LEFT" : "RIGHT", o, (unsigned long)NO_MOTION_MS,
                    (unsigned long)noMotionFaults);
      lastSideMoveMs[0] = lastSideMoveMs[1] = nowMs;
      return;
    }
  }
}

// ---------------- P-ONLY CONTROLLER ----------------
int feedForward(float target) {
  if (fabsf(target) < 0.001f) return 0;
  return (int)lroundf(FF_OFFSET + FF_GAIN * fabsf(target));
}

// Stop everything after a stall that re-kicks could not fix.
void stallFault(int sd) {
  motorsOffNow();
  tgtL = tgtR = 0.0f;
  rampL = rampR = false;
  kicking[0] = kicking[1] = false;
  integ[0] = integ[1] = 0.0f;
  rekickN[0] = rekickN[1] = 0;
  stallFaults++;
  Serial.printf("# FAULT: %s side stalled after %d re-kicks in %lu ms - motors stopped, total %lu\n",
                sd == 0 ? "LEFT" : "RIGHT", REKICK_LIMIT, (unsigned long)REKICK_WINDOW_MS,
                (unsigned long)stallFaults);
}

// One side: kick, then feed-forward + PI. Returns the signed wanted duty.
int sideControl(int sd, float target, float measured, int basePwm, int minRunPwm, float dt) {
  if (fabsf(target) < 0.001f) { kicking[sd] = false; integ[sd] = 0.0f; return 0; }
  const int dir = (target > 0.0f) ? 1 : -1;
  const int out = (sd == 0) ? outL : outR;
  const uint32_t now = millis();
  const uint32_t cnt = sideCount(sd);

  // Applied duty still in the old direction (ramping down to reverse): wait, keep the kick armed.
  if (out != 0 && ((out > 0) ? 1 : -1) != dir) {
    kickStartMs[sd] = now; kickCnt0[sd] = cnt; ctlLastCnt[sd] = cnt; ctlLastMoveMs[sd] = now;
    return dir * max(basePwm, minRunPwm);
  }

  if (cnt != ctlLastCnt[sd]) { ctlLastCnt[sd] = cnt; ctlLastMoveMs[sd] = now; }

  if (kicking[sd]) {
    const int kickCap = min(KICK_MAX_SIDE[sd] + kickBoost[sd], MAX_DUTY);
    if (kickPwm[sd] == 0) kickPwm[sd] = max(KICK_START_SIDE[sd], max(basePwm, abs(out)));
    else if (abs(out) >= kickPwm[sd]) kickPwm[sd] = min(kickPwm[sd] + KICK_STEP, max(kickCap, abs(out)));
    if (cnt - kickCnt0[sd] >= KICK_DONE_COUNTS || now - kickStartMs[sd] > KICK_MAX_MS) {
      kicking[sd] = false;                 // moving (or kick gave up): speed loop from now on
      ctlLastMoveMs[sd] = now;
      if (sd == 0) rampL = false; else rampR = false;
    } else {
      return dir * min(kickPwm[sd], MAX_DUTY);
    }
  }

  // Stall while driven -> re-kick (limited).
  if (now - ctlLastMoveMs[sd] > STALL_MS) {
    if (now - rekickWinMs[sd] > REKICK_WINDOW_MS) { rekickWinMs[sd] = now; rekickN[sd] = 0; }
    if (++rekickN[sd] > REKICK_LIMIT) { stallFault(sd); return 0; }
    rekickCount++;
    kicking[sd] = true;
    kickBoost[sd] = rekickN[sd] * REKICK_BOOST_PWM;   // stall boost: harder each time
    Serial.printf("# re-kick %s (%d in window, total %lu, cap %d)\n", sd == 0 ? "LEFT" : "RIGHT",
                  rekickN[sd], (unsigned long)rekickCount, min(KICK_MAX_SIDE[sd] + kickBoost[sd], MAX_DUTY));
    kickPwm[sd] = min(max(KICK_START_SIDE[sd] + kickBoost[sd], abs(out)), MAX_DUTY);
    kickStartMs[sd] = now; kickCnt0[sd] = cnt; ctlLastMoveMs[sd] = now;
    return dir * kickPwm[sd];
  }

  // Feed-forward + PI on the speed magnitude (works both ways).
  const float err = fabsf(target) - fabsf(measured);
  float p = (float)basePwm + Kp * err + integ[sd];
  const bool hiSat = p >= (float)MAX_DUTY, loSat = p <= (float)minRunPwm;
  if (!(hiSat && err > 0.0f) && !(loSat && err < 0.0f)) {
    integ[sd] = constrain(integ[sd] + Ki * err * dt, -INTEG_MAX, INTEG_MAX);
  }
  p = (float)basePwm + Kp * err + integ[sd];
  p = constrain(p, (float)minRunPwm, (float)MAX_DUTY);
  return dir * (int)lroundf(p);
}

// Adds boostPwm[] to pwmL / pwmR (same sign), see STUCK BOOST.
void applyStuckBoost(float l, float r, float dt) {
  const uint32_t now = millis();
  const float tg[2] = {l, r};
  const float meas[2] = {measuredLeft, measuredRight};
  const bool spin = l * r < 0.0f && fabsf(l) >= BOOST_MIN_TARGET && fabsf(r) >= BOOST_MIN_TARGET;
  const bool gyroUse = spin && imuOk && gyroCalOk;
  const float wCmd = fabsf(r - l) / BOOST_TRACK;
  const float wAct = fabsf(gyroZ) * (PI / 180.0f);
  for (int sd = 0; sd < 2; sd++) {
    int &pwm = (sd == 0) ? pwmL : pwmR;
    if (!stuckBoost || fabsf(tg[sd]) < BOOST_MIN_TARGET || kicking[sd] || pwm == 0) {
      boostPwm[sd] = 0.0f; stuckSinceMs[sd] = 0;
      continue;
    }
    const float ratio = fabsf(meas[sd]) / fabsf(tg[sd]);
    const bool stuck = ratio < BOOST_SIDE_STUCK || (gyroUse && wAct < BOOST_TURN_STUCK * wCmd);
    const bool moving = ratio >= BOOST_SIDE_MOVING && (!gyroUse || wAct >= BOOST_TURN_MOVING * wCmd);
    if (stuck) {
      if (stuckSinceMs[sd] == 0) stuckSinceMs[sd] = now;
      if (now - stuckSinceMs[sd] >= BOOST_DELAY_MS) {
        if (boostPwm[sd] == 0.0f) { boostCount++; boostPeak[sd] = 0.0f; }
        boostPwm[sd] = min(boostPwm[sd] + BOOST_UP * dt, (float)MAX_DUTY);
        boostPeak[sd] = max(boostPeak[sd], boostPwm[sd]);
      }
    } else {
      stuckSinceMs[sd] = 0;
      if (moving && boostPwm[sd] > 0.0f) {
        boostPwm[sd] = max(boostPwm[sd] - BOOST_DOWN * dt, 0.0f);
        if (boostPwm[sd] == 0.0f)
          Serial.printf("# stuck boost %s released (peak +%.0f PWM, total %lu)\n",
                        sd == 0 ? "LEFT" : "RIGHT", boostPeak[sd], (unsigned long)boostCount);
      }
    }
    if (boostPwm[sd] > 0.0f) {
      const int mag = min(abs(pwm) + (int)lroundf(boostPwm[sd]), MAX_DUTY);
      pwm = (pwm > 0) ? mag : -mag;
    }
  }
}

void updateMotorControl(float dt) {
  if (dt > 0.1f) dt = 0.1f;   // a stalled loop must not dump a huge step into the integral
  if (openLoop) {
    applyOpenLoop();
  } else {
    float l = tgtL, r = tgtR;
    const int dir = (l > 0.0f && r > 0.0f) ? 1 : (l < 0.0f && r < 0.0f) ? -1 : 0;
    if (headingHold && imuOk && gyroCalOk && dir != 0 && fabsf(l - r) <= HOLD_STRAIGHT_TOL &&
        fabsf(l) >= HOLD_MIN_SPEED) {
      if (!holdOn || holdDir != dir) { holdOn = true; holdDir = dir; holdYaw = 0.0f; holdInteg = 0.0f; }
      const float e = -holdYaw;                              // + = turn left to get back
      const float rate = gyroZ * (PI / 180.0f);
      holdInteg = constrain(holdInteg + HOLD_KI * e * dt, -HOLD_I_MAX, HOLD_I_MAX);
      const float lim = min(HOLD_MAX, 0.5f * fabsf(l));
      holdDv = constrain(HOLD_KP * e - HOLD_KD * rate + holdInteg, -lim, lim);
      l -= holdDv; r += holdDv;                              // same formula forward and reverse
    } else {
      holdOn = false; holdDv = 0.0f;
    }
    basePwmLeft = feedForward(l) + trimLeft;
    basePwmRight = feedForward(r) + trimRight;
    pwmL = sideControl(0, l, measuredLeft, basePwmLeft, MIN_RUN_PWM_LEFT, dt);
    pwmR = sideControl(1, r, measuredRight, basePwmRight, MIN_RUN_PWM_RIGHT, dt);
    applyStuckBoost(l, r, dt);
  }
  applyMotorOutputs();  // soft ramp toward pwmL/pwmR, then drive
}
// ---------------- SERIAL COMMANDS ----------------
bool headerPrinted = false;

void resetEncoders() {
  portENTER_CRITICAL(&encMux);
  for (int i = 0; i < 4; i++) {
    encCount[i] = 0;
    noiseFlips[i] = 0;
    edgesSeen[i] = 0;
    slotTicks[i] = 0;
  }
  portEXIT_CRITICAL(&encMux);

  for (int i = 0; i < 4; i++) { wheelSpeed[i] = 0.0f; odoPrevCnt[i] = 0; }  // odometry must not see a jump
  measuredLeft = measuredRight = 0.0f;
  Serial.println("# Encoder counts and speed estimates reset");
}

void handleCommand(char c) {
  cmdTimeoutMs = WATCHDOG_MS;   // bench keys use the 1 s watchdog
  const float v = targetSpeed;

  switch (c) {
    case 'w':
      setTargets(v, v);
      Serial.println("# BOTH SIDES FORWARD");
      break;
    case 's':
      setTargets(-v, -v);
      Serial.println("# BOTH SIDES REVERSE");
      break;
    case 'a':
      setTargets(-v, v);
      Serial.println("# SPIN LEFT");
      break;
    case 'd':
      setTargets(v, -v);
      Serial.println("# SPIN RIGHT");
      break;
    case '1':
      setTargets(v, 0.0f);
      Serial.println("# LEFT SIDE ONLY");
      break;
    case '2':
      setTargets(0.0f, v);
      Serial.println("# RIGHT SIDE ONLY");
      break;
    case 'x':
      setTargets(0.0f, 0.0f);
      Serial.println("# STOP");
      break;
    case '+':
      targetSpeed = min(targetSpeed + 0.025f, 0.60f);
      if (fabsf(tgtL) > 0.001f) tgtL = copysignf(targetSpeed, tgtL);
      if (fabsf(tgtR) > 0.001f) tgtR = copysignf(targetSpeed, tgtR);
      lastCmdMs = millis();
      Serial.printf("# Target speed: %.3f m/s\n", targetSpeed);
      break;
    case '-':
      targetSpeed = max(targetSpeed - 0.025f, 0.05f);
      if (fabsf(tgtL) > 0.001f) tgtL = copysignf(targetSpeed, tgtL);
      if (fabsf(tgtR) > 0.001f) tgtR = copysignf(targetSpeed, tgtR);
      lastCmdMs = millis();
      Serial.printf("# Target speed: %.3f m/s\n", targetSpeed);
      break;
    case 'k':
    case 'K':
      Kp += (c == 'K') ? KP_BIG_STEP : KP_STEP;
      Serial.printf("# Kp = %.2f PWM/(m/s)\n", Kp);
      break;
    case 'l':
    case 'L':
      Kp = max(0.0f, Kp - ((c == 'L') ? KP_BIG_STEP : KP_STEP));
      Serial.printf("# Kp = %.2f PWM/(m/s)\n", Kp);
      break;
    case '[':
    case ']':
      trimRight = constrain(trimRight + ((c == ']') ? 2 : -2), -40, 40);
      Serial.printf("# Right base trim = %d\n", trimRight);
      break;
    case '{':
    case '}':
      trimLeft = constrain(trimLeft + ((c == '}') ? 2 : -2), -40, 40);
      Serial.printf("# Left base trim = %d\n", trimLeft);
      break;
    case ' ':
      lastCmdMs = millis();  // keep-alive for the 1 s watchdog
      break;
    case 'i':
    case 'u':
      Ki = max(0.0f, Ki + ((c == 'i') ? KI_STEP : -KI_STEP));
      integ[0] = integ[1] = 0.0f;
      Serial.printf("# Ki = %.0f PWM/(m/s*s)\n", Ki);
      break;
    case 'O':
      resetOdometry();
      Serial.println("# odometry reset: x = y = heading = 0");
      break;
    case 'j':
      stuckBoost = !stuckBoost;
      Serial.printf("# stuck boost %s\n", stuckBoost ? "ON" : "OFF");
      break;
    case 'y':
      headingHold = !headingHold;
      Serial.printf("# heading hold %s\n", headingHold ? "ON" : "OFF");
      break;
    case 'c':
      if (outL == 0 && outR == 0 && fabsf(tgtL) < 0.001f && fabsf(tgtR) < 0.001f) calibrateGyro();
      else Serial.println("# c ignored: stop the motors first");
      break;
    case 'D':
      piMode = false;
      headerPrinted = false;
      Serial.println("# debug CSV mode (S line from the Pi switches back to T lines)");
      break;
    case 'T':
      if (pollTimer) timerStop(pollTimer);  // simulate a dead poll timer
      Serial.println("# TEST: poll timer stopped - guard should trip within 20 ms");
      break;
    case 'r':
      resetEncoders();
      break;
    case 'h':
      headerPrinted = false;
      break;
    case 'o':
      openLoop = !openLoop;
      // Always stop on a mode change so nothing jumps.
      olPwm = 0;
      olDirL = olDirR = 0;
      tgtL = tgtR = 0.0f;
      pwmL = pwmR = 0;      // ramps down over <= 0.5 s
      rampL = rampR = true;
      lastCmdMs = millis();
      Serial.printf("# MODE: %s (motors ramping to stop)\n",
                    openLoop ? "OPEN-LOOP" : "CLOSED-LOOP P");
      break;
    case '.':
    case ',':
    case '>':
    case '<':
    case '0':
      if (!openLoop) {
        Serial.println("# Open-loop keys ignored: press 'o' first");
        break;
      }
      if (c == '.') olPwm += 2;
      else if (c == ',') olPwm -= 2;
      else if (c == '>') olPwm += 10;
      else if (c == '<') olPwm -= 10;
      else olPwm = 0;
      olPwm = constrain(olPwm, 0, MAX_DUTY);
      lastCmdMs = millis();
      applyOpenLoop();
      Serial.printf("# Open-loop PWM = %d\n", olPwm);
      break;
    default:
      break;
  }
}

// ---------------- CSV DATA LOGGING ----------------
// One row per control tick. mode: 0 = closed-loop P, 1 = open-loop.
// Columns 0-19 keep their old positions (tools/ramp_table.py still works).
//   pwm_L/pwm_R   = APPLIED duty (after the soft ramp)
//   period_*_us   = one slot period (filtered edge n-2 -> n), 0 = not valid
//   noise_flips   = sum of new levels that vanished before 300 us (noise gauge)
//   cnt_*         = filtered edge counts since boot / 'r' (40 per wheel turn)
//   cmd_L/cmd_R   = WANTED duty from the controller / open-loop keys
void printData() {
  if (!headerPrinted) {
    Serial.println("# Main firmware: closed loop = kick start + feed-forward + PI; open-loop mode for PWM tables");
    Serial.printf("# Kp %.0f, Ki %.0f, feed-forward %.0f + %.0f*v, min run %d, kick %d..%d, stall boost +25/re-kick, kick R %d..%d, min run R %d, left duty +%d\n",
                  Kp, Ki, FF_OFFSET, FF_GAIN, MIN_RUN_PWM_LEFT, KICK_START_PWM, KICK_MAX_PWM,
                  KICK_START_SIDE[1], KICK_MAX_SIDE[1], MIN_RUN_PWM_RIGHT, LEFT_DUTY_COMP);
    Serial.printf("# heading hold %s: Kp %.2f Kd %.2f Ki %.2f m/s, max %.2f m/s, straight >= %.2f m/s\n",
                  headingHold ? "ON" : "OFF", HOLD_KP, HOLD_KD, HOLD_KI, HOLD_MAX, HOLD_MIN_SPEED);
    Serial.printf("# stuck boost %s: side < %.0f %% / spin < %.0f %% of command for %lu ms -> +%.0f PWM/s, back -%.0f PWM/s at %.0f %%\n",
                  stuckBoost ? "ON" : "OFF", 100 * BOOST_SIDE_STUCK, 100 * BOOST_TURN_STUCK,
                  (unsigned long)BOOST_DELAY_MS, BOOST_UP, BOOST_DOWN, 100 * BOOST_SIDE_MOVING);
    Serial.println("# Encoders: timer-polled 300 us filter, both edges, 40 counts/rev");
    Serial.println("time_ms,mode,target_L,target_R,meas_L,meas_R,LF,LR,RF,RR,pwm_L,pwm_R,Kp,base_L,base_R,period_LF_us,period_LR_us,period_RF_us,period_RR_us,noise_flips,cnt_LF,cnt_LR,cnt_RF,cnt_RR,cmd_L,cmd_R,x_m,y_m,heading_deg,gz_dps,enc_heading_deg");
    headerPrinted = true;
  }

  uint32_t cnt[4], periodUs[4], flipsTotal = 0;
  for (int i = 0; i < 4; i++) {
    uint32_t lastEdge, period, flips;
    readEncoder(i, cnt[i], lastEdge, period, flips);
    periodUs[i] = period * POLL_US;
    flipsTotal += flips;
  }

  Serial.printf("%lu,%d,%.4f,%.4f,%.4f,%.4f,%.4f,%.4f,%.4f,%.4f,%d,%d,%.2f,%d,%d,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%d,%d,%.3f,%.3f,%.1f,%.2f,%.1f\n",
                (unsigned long)millis(), openLoop ? 1 : 0,
                tgtL, tgtR, measuredLeft, measuredRight,
                wheelSpeed[0], wheelSpeed[1], wheelSpeed[2], wheelSpeed[3],
                outL, outR, Kp, basePwmLeft, basePwmRight,
                (unsigned long)periodUs[0], (unsigned long)periodUs[1],
                (unsigned long)periodUs[2], (unsigned long)periodUs[3],
                (unsigned long)flipsTotal,
                (unsigned long)cnt[0], (unsigned long)cnt[1],
                (unsigned long)cnt[2], (unsigned long)cnt[3],
                pwmL, pwmR,
                odoX, odoY, odoHeading * (180.0f / PI), gyroZ, encHeading * (180.0f / PI));
}

// ---------------- SETUP ----------------
void setup() {
  Serial.setRxBufferSize(1024);   // the Pi keeps sending S lines while we boot (~3 s): no overflow
  Serial.begin(115200);
  delay(1000);

  Serial.println();
  Serial.println("========================================");
  Serial.println(" EXPLORER ROVER - KICK START + PI SPEED LOOP");
  Serial.println("========================================");

  pinMode(L_IN1, OUTPUT);
  pinMode(L_IN2, OUTPUT);
  pinMode(R_IN1, OUTPUT);
  pinMode(R_IN2, OUTPUT);

  pwmSetup(L_PWM, PWM_CHANNEL_L);
  pwmSetup(R_PWM, PWM_CHANNEL_R);

  motorsOffNow();
  setupImu();   // calibrates the gyro: rover must be still for ~2 s

  // Encoders: plain inputs, NO interrupts. Seed the filter with the
  // current levels so boot does not count a false edge, then start polling.
  for (int i = 0; i < 4; i++) pinMode(ENC_PIN[i], INPUT_PULLUP);
  uint32_t in = REG_READ(GPIO_IN_REG);
  for (int i = 0; i < 4; i++) {
    candLvl[i] = accLvl[i] = (in >> ENC_BIT[i]) & 1;
    runLen[i] = STABLE_POLLS;
  }
  startPollTimer();
  uint32_t t0 = readPollTick();
  lastPollTickSeen = t0;
  delay(100);
  Serial.printf("Poll timer: %lu polls in 100 ms (expect ~2000)\n",
                (unsigned long)(readPollTick() - t0));

  lastLoopMs = millis();
  lastCmdMs = millis();

  Serial.println("Motor and encoder initialization complete.");
  Serial.printf("Ticks/revolution: %.0f (both edges, 20-slot disc)\n", TICKS_PER_REV);
  Serial.printf("Encoder filter: poll %lu us, stable %lu us | soft ramp %d duty/tick\n",
                (unsigned long)POLL_US, (unsigned long)(POLL_US * (STABLE_POLLS - 1)), RAMP_STEP);
  Serial.printf("Wheel diameter: %.1f mm\n", WHEEL_DIAM_M * 1000.0f);
  Serial.printf("Distance/tick: %.5f m\n", METRES_PER_TICK);
  Serial.printf("Feed-forward: PWM = %.0f + %.0f * v | min run PWM L %d R %d | watchdog %lu ms\n",
                FF_OFFSET, FF_GAIN, MIN_RUN_PWM_LEFT, MIN_RUN_PWM_RIGHT, (unsigned long)WATCHDOG_MS);
  Serial.printf("Side speed for the loop: %s\n", SIDE_SPEED_SLOWER ? "SLOWER wheel of the side" : "mean of 2 wheels");
  Serial.printf("Initial target speed: %.2f m/s\n", targetSpeed);
  Serial.println("Commands: w/s both forward/reverse, a/d spin, x stop");
  Serial.println("          1 left only, 2 right only");
  Serial.println("          +/- speed, k/l Kp +-20, K/L Kp +-100, [/] right trim, {/} left trim");
  Serial.println("          space = keep-alive (watchdog 1 s)");
  Serial.println("          r reset counts, h reprint header");
  Serial.println("          o open-loop toggle; then . , (+/-2)  > < (+/-10)  0 (zero)");
  Serial.printf("Speed loop: Kp %.0f Ki %.0f (i/u = Ki +-100) | kick %d..%d +%d/tick, stall re-kick %lu ms\n",
                Kp, Ki, KICK_START_PWM, KICK_MAX_PWM, KICK_STEP, (unsigned long)STALL_MS);
  esp_reset_reason_t rr = esp_reset_reason();
  Serial.printf("# reset reason code %d%s\n", (int)rr,
                (rr == ESP_RST_TASK_WDT || rr == ESP_RST_INT_WDT || rr == ESP_RST_WDT) ? " = WATCHDOG (loop froze)" : "");
  Serial.println("Use a secured test fixture; keep emergency battery disconnect ready.");
  // Input received while booting is stale (and may end in a half line): drop it all, then skip
  // to the next newline so a cut-up "S,...*15" can never be read as bench keys ('1' = drive left!).
  while (Serial.available()) Serial.read();
  rxSkipToNewline = true;
  rxSkipStartMs = millis();

  // Task watchdog on the loop: no reset for 1 s -> reboot (EN pull-downs keep the motors off).
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  esp_task_wdt_config_t wdtCfg = { .timeout_ms = 1000, .idle_core_mask = 0, .trigger_panic = true };
  if (esp_task_wdt_reconfigure(&wdtCfg) != ESP_OK) esp_task_wdt_init(&wdtCfg);
#else
  esp_task_wdt_init(1, true);
#endif
  esp_task_wdt_add(NULL);
  wdtOn = true;
}

// ---------------- MAIN LOOP ----------------
void loop() {
  esp_task_wdt_reset();
  updateImu();

  // Serial input: 'S'/'G' start a protocol line (until newline), anything else is a bench key.
  static char lineBuf[64];
  static int lineLen = -1;               // -1 = not inside a line
  static uint32_t lineStartMs = 0;
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (rxSkipToNewline) {               // resync after boot
      if (c == '\n') rxSkipToNewline = false;
      continue;
    }
    if (lineLen >= 0) {
      if (c == '\n' || c == '\r') {
        lineBuf[lineLen] = 0;
        lineLen = -1;
        handleLine(lineBuf);
      } else if (lineLen < (int)sizeof(lineBuf) - 1) {
        lineBuf[lineLen++] = c;
      } else {
        lineLen = -1;
        Serial.println("# ERR line too long");
      }
      continue;
    }
    if (c == 'S' || c == 'G') {
      lineLen = 0;
      lineBuf[lineLen++] = c;
      lineStartMs = millis();
      continue;
    }
    if (c == '\n' || c == '\r') continue;
    // Pi mode: only x (stop), D (debug CSV), h and y (heading hold on/off) are bench keys; anything
    // else outside a line is a fragment or noise and must never drive the motors.
    if (piMode && c != 'x' && c != 'D' && c != 'h' && c != 'y' && c != 'j') continue;
    handleCommand(c);
  }
  if (rxSkipToNewline && millis() - rxSkipStartMs > 200) rxSkipToNewline = false;   // bench tools send no newlines
  if (lineLen >= 0 && millis() - lineStartMs > 200) {
    lineLen = -1;
    Serial.println("# ERR incomplete line dropped");
  }

  bool driving = openLoop ? (olPwm > 0 && (olDirL != 0 || olDirR != 0))
                          : (fabsf(tgtL) > 0.001f || fabsf(tgtR) > 0.001f);
  if (driving && (uint32_t)(millis() - lastCmdMs) > cmdTimeoutMs) {
    setTargets(0.0f, 0.0f);   // in open-loop this zeroes the directions
    watchdogStopped = true;
    Serial.printf("# WATCHDOG: no command for %lu ms - motors stopped\n", (unsigned long)cmdTimeoutMs);
  }

  uint32_t now = millis();
  if ((uint32_t)(now - lastLoopMs) >= LOOP_INTERVAL_MS) {
    float dt = (now - lastLoopMs) / 1000.0f;
    lastLoopMs = now;

    // ---- poll-timer stall guard ----
    uint32_t pt = readPollTick();
    uint32_t polls = pt - lastPollTickSeen;
    uint32_t expected = (uint32_t)(dt * 1000000.0f) / POLL_US;   // ~400
    lastPollTickSeen = pt;
    if (polls < expected / 4) {
      motorsOffNow();                       // blind -> stop NOW, no ramp
      tgtL = tgtR = 0.0f;
      olDirL = olDirR = 0;
      olPwm = 0;
      rampL = rampR = false;
      pollStallCount++;
      Serial.printf("# FAULT: poll timer stalled (%lu polls in %lu ms, expected %lu) - motors stopped, timer restarted, total %lu\n",
                    (unsigned long)polls, (unsigned long)(dt * 1000.0f),
                    (unsigned long)expected, (unsigned long)pollStallCount);
      restartPollTimer();
      lastPollTickSeen = readPollTick();
    }

    updateEncoders();
    updateOdometry();
    updateMotorControl(dt);
    checkNoMotion();

    // Output right after the control update: T line every tick in Pi mode, else debug CSV.
    if (piMode) {
      sendTelemetry();
    } else if (++loopsSincePrint >= PRINT_EVERY_N_LOOPS) {
      loopsSincePrint = 0;
      printData();
    }
  }
}
