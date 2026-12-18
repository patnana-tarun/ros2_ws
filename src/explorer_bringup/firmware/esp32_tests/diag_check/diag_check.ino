/*
  EXPLORER ROVER - DIAGNOSTIC CHECK v2
  Drives each side / direction one step at a time at a fixed open-loop PWM,
  counts encoder edges on LF, LR, RF, RR during each step, prints PASS/FAIL.
  Middle wheels (LM, RM) have no encoder: watch them by eye.

  v2 adds:
   - glitch counter: edges closer than GLITCH_US apart are counted as noise
     (real edges at 0.5 m/s are ~10 ms apart)
   - cross-wire probes: enable one side's PWM while driving the OTHER side's
     IN pins, to find swapped ENA/ENB or IN wires
   - hand-turn test (key c): motors off, turn one wheel exactly 1 rev -> 40

  Wheels must be OFF THE GROUND.

  SERIAL (115200): g = run full check, x = abort/stop, i = idle noise only,
                   p = cross-wire probes only, c = hand-turn test (15 s),
                   + / - = test PWM +/- 10 (default 160)
  Motors never move until you press g or p.
*/

#include <Arduino.h>
#include "soc/gpio_reg.h"

#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  #define LEDC_CORE3 1
#else
  #define LEDC_CORE3 0
#endif

// IN pins swapped vs. original plan to match actual wiring (found 2026-12-06).
const int L_PWM = 25, L_IN1 = 14, L_IN2 = 13;
const int R_PWM = 33, R_IN1 = 26, R_IN2 = 27;
const int CH_L = 0, CH_R = 1;
const int PWM_FREQ = 5000, PWM_RES = 8, MAX_DUTY = 191;

const int ENC_PIN[4] = {16, 17, 21, 22};
const char* ENC_NAME[4] = {"LF", "LR", "RF", "RR"};

const uint32_t STEP_ON_MS = 12000;  // motor on time per step (12 s for robustness check)
const uint32_t RAMP_MS = 500;       // soft start and soft stop time
const int RAMP_STEPS = 25;
const uint32_t STEP_OFF_MS = 2000;  // pause between steps
const uint32_t MOVING_MIN = 20;     // clean edges in 3 s to call a wheel "turning"
const uint32_t STILL_MAX = 3;       // edges allowed on a wheel that should be still
const uint32_t GLITCH_US = 2000;    // edges closer than this are noise

int testPwm = 160;
bool isrOn = true;
const int LED_PIN = 2;                  // DOIT on-board blue LED = heartbeat (blinks 2 Hz while CPU runs)
void heartbeat() {
  static uint32_t t = 0;
  if (millis() - t >= 250) { t = millis(); digitalWrite(LED_PIN, !digitalRead(LED_PIN)); }
}
volatile uint32_t encCount[4] = {0, 0, 0, 0};   // all edges
volatile uint32_t glitchCount[4] = {0, 0, 0, 0}; // edges < GLITCH_US after previous
volatile uint32_t lastEdgeUs[4] = {0, 0, 0, 0};
volatile uint32_t minIntervalUs[4] = {0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF};

// Stable-level filter (polled, not interrupt): a new level is accepted only after it has
// stayed unchanged for STABLE_US. Real encoder levels last > 1 ms; noise spikes last ns-us.
const uint32_t STABLE_US = 300;
uint32_t filtCount[4];
uint8_t candLvl[4], accLvl[4];
uint32_t candSince[4];

void filterInit() {
  uint32_t in = REG_READ(GPIO_IN_REG), now = micros();
  for (int i = 0; i < 4; i++) {
    candLvl[i] = accLvl[i] = (in >> ENC_PIN[i]) & 1;
    candSince[i] = now; filtCount[i] = 0;
  }
}

void filterPoll() {
  uint32_t in = REG_READ(GPIO_IN_REG), now = micros();
  for (int i = 0; i < 4; i++) {
    uint8_t l = (in >> ENC_PIN[i]) & 1;
    if (l != candLvl[i]) { candLvl[i] = l; candSince[i] = now; }
    else if (l != accLvl[i] && now - candSince[i] >= STABLE_US) {
      accLvl[i] = l;
      if (l) filtCount[i]++;            // count rising edges, like the ISR
    }
  }
}

void IRAM_ATTR onEdge(int i) {
  uint32_t now = micros();
  uint32_t dt = now - lastEdgeUs[i];
  if (lastEdgeUs[i] != 0) {
    if (dt < GLITCH_US) glitchCount[i] = glitchCount[i] + 1;
    if (dt < minIntervalUs[i]) minIntervalUs[i] = dt;
  }
  lastEdgeUs[i] = now;
  encCount[i] = encCount[i] + 1;
}
void IRAM_ATTR isr0() { onEdge(0); }
void IRAM_ATTR isr1() { onEdge(1); }
void IRAM_ATTR isr2() { onEdge(2); }
void IRAM_ATTR isr3() { onEdge(3); }
void (*isr[4])() = {isr0, isr1, isr2, isr3};

void pwmSetup(int pin, int ch) {
#if LEDC_CORE3
  ledcAttachChannel(pin, PWM_FREQ, PWM_RES, ch);
#else
  ledcSetup(ch, PWM_FREQ, PWM_RES);
  ledcAttachPin(pin, ch);
#endif
}

void pwmWrite(int pin, int ch, int duty) {
#if LEDC_CORE3
  (void)ch; ledcWrite(pin, duty);
#else
  (void)pin; ledcWrite(ch, duty);
#endif
}

void setIn(int in1, int in2, int dir) {
  digitalWrite(in1, dir > 0 ? HIGH : LOW);
  digitalWrite(in2, dir < 0 ? HIGH : LOW);
}

// Raw control: each side's enable (PWM on/off) and IN direction set separately.
void driveRawDuty(bool lEn, int lDir, bool rEn, int rDir, int duty) {
  setIn(L_IN1, L_IN2, lDir);
  setIn(R_IN1, R_IN2, rDir);
  pwmWrite(L_PWM, CH_L, lEn ? duty : 0);
  pwmWrite(R_PWM, CH_R, rEn ? duty : 0);
}
void driveRaw(bool lEn, int lDir, bool rEn, int rDir) { driveRawDuty(lEn, lDir, rEn, rDir, testPwm); }

void stopAll() { driveRaw(false, 0, false, 0); }

void resetStats() {
  noInterrupts();
  for (int i = 0; i < 4; i++) {
    encCount[i] = 0; glitchCount[i] = 0; lastEdgeUs[i] = 0;
    minIntervalUs[i] = 0xFFFFFFFF;
  }
  interrupts();
  filterInit();
}

void readStats(uint32_t e[4], uint32_t g[4], uint32_t m[4]) {
  noInterrupts();
  for (int i = 0; i < 4; i++) { e[i] = encCount[i]; g[i] = glitchCount[i]; m[i] = minIntervalUs[i]; }
  interrupts();
}

// Waits ms while watching for 'x'. Returns false if aborted.
bool waitAbortable(uint32_t ms) {
  uint32_t t0 = millis();
  while (millis() - t0 < ms) {
    while (Serial.available()) {
      char c = Serial.read();
      if (c == 'x') { stopAll(); return false; }
    }
    filterPoll();                       // tight loop: polls every few us
    heartbeat();
  }
  return true;
}

// probe = true: no PASS/FAIL, only report which wheels turned.
struct Step { const char* name; bool lEn; int lDir; bool rEn; int rDir; bool probe; const char* watch; };

const Step STEPS[] = {
  {"LEFT FWD",   true,  1, false,  0, false, "LF LM LR forward, right side still"},
  {"LEFT REV",   true, -1, false,  0, false, "LF LM LR reverse, right side still"},
  {"RIGHT FWD",  false, 0, true,   1, false, "RF RM RR forward, left side still"},
  {"RIGHT REV",  false, 0, true,  -1, false, "RF RM RR reverse, left side still"},
  {"BOTH FWD",   true,  1, true,   1, false, "all 6 forward"},
  {"BOTH REV",   true, -1, true,  -1, false, "all 6 reverse"},
  {"SPIN LEFT",  true, -1, true,   1, false, "left reverse, right forward (rover turns LEFT/CCW from above)"},
  {"SPIN RIGHT", true,  1, true,  -1, false, "left forward, right reverse (rover turns RIGHT/CW from above)"},
  // Cross-wire probes: PWM on one side, IN pins on the other.
  {"PROBE A: L_PWM(25) + R_IN(26/27) fwd", true,  0, false, 1, true, "expect NOTHING to turn"},
  {"PROBE B: R_PWM(33) + L_IN(14/13) fwd", false, 1, true,  0, true, "expect NOTHING to turn"},
};
const int N_STEPS = sizeof(STEPS) / sizeof(STEPS[0]);
const int FIRST_PROBE = 8;

void printStats(int i, bool hasExpect, bool shouldMove, int& fails) {
  uint32_t e[4], g[4], m[4];
  readStats(e, g, m);
  uint32_t clean = e[i] - g[i];
  const char* verdict = "";
  if (hasExpect) {
    bool pass = shouldMove ? (clean >= MOVING_MIN) : (e[i] <= STILL_MAX);
    if (!pass) fails++;
    verdict = pass ? "PASS" : "FAIL";
  } else {
    verdict = (clean >= MOVING_MIN) ? "TURNING" : "still";
  }
  Serial.printf("   %s  edges=%5lu  glitch(<%lums)=%5lu  clean=%5lu  FILT300=%5lu  min_gap=%6lu us  %s%s  %s\n",
                ENC_NAME[i], (unsigned long)e[i], (unsigned long)(GLITCH_US / 1000),
                (unsigned long)g[i], (unsigned long)clean, (unsigned long)filtCount[i],
                (unsigned long)(m[i] == 0xFFFFFFFF ? 0 : m[i]),
                hasExpect ? "expect=" : "", hasExpect ? (shouldMove ? "MOVING " : "STILL  ") : "",
                verdict);
}

// Returns number of failed checks in this step, -1 if aborted.
int runStep(int n, uint32_t onMs) {
  const Step& s = STEPS[n - 1];
  Serial.printf("\n## STEP %d/%d  %s  PWM %d  | WATCH: %s\n",
                n, N_STEPS, s.name, testPwm, s.watch);
  resetStats();
  // Soft start / soft stop: ramp PWM over RAMP_MS to avoid inrush and inductive-kick spikes.
  bool ok = true;
  for (int k = 1; k <= RAMP_STEPS && ok; k++) {
    driveRawDuty(s.lEn, s.lDir, s.rEn, s.rDir, testPwm * k / RAMP_STEPS);
    ok = waitAbortable(RAMP_MS / RAMP_STEPS);
  }
  if (ok) ok = waitAbortable(onMs);
  for (int k = RAMP_STEPS - 1; k >= 0 && ok; k--) {
    driveRawDuty(s.lEn, s.lDir, s.rEn, s.rDir, testPwm * k / RAMP_STEPS);
    ok = waitAbortable(RAMP_MS / RAMP_STEPS);
  }
  stopAll();
  if (!ok) return -1;

  int fails = 0;
  for (int i = 0; i < 4; i++) {
    bool moveExpected = (i < 2) ? (s.lEn && s.lDir != 0) : (s.rEn && s.rDir != 0);
    printStats(i, !s.probe, moveExpected, fails);
  }
  return fails;
}

void idleNoiseTest() {
  int dummy = 0;
  stopAll();
  Serial.println("\n## IDLE NOISE: motors off for 3 s, expect ~0 edges");
  Serial.printf("   pin levels now: LF=%d LR=%d RF=%d RR=%d\n",
                digitalRead(ENC_PIN[0]), digitalRead(ENC_PIN[1]),
                digitalRead(ENC_PIN[2]), digitalRead(ENC_PIN[3]));
  resetStats();
  if (!waitAbortable(3000)) return;
  for (int i = 0; i < 4; i++) printStats(i, true, false, dummy);
}

void handTurnTest() {
  int dummy = 0;
  stopAll();
  Serial.println("\n## HAND TURN: motors off. Turn ONE wheel exactly 1 revolution in 15 s.");
  Serial.println("   Expect clean=40 on that wheel, glitch=0.");
  resetStats();
  if (!waitAbortable(15000)) return;
  for (int i = 0; i < 4; i++) printStats(i, false, false, dummy);
}

void runRange(int from, int to) {
  int total = 0;
  for (int n = from; n < to; n++) {
    if (!waitAbortable(STEP_OFF_MS)) { Serial.println("# ABORTED"); return; }
    int f = runStep(n + 1, STEP_ON_MS);
    if (f < 0) { Serial.println("# ABORTED"); return; }
    total += f;
  }
  stopAll();
  Serial.printf("\n######## END: %d encoder checks failed ########\n", total);
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  delay(500);
  pinMode(L_IN1, OUTPUT); pinMode(L_IN2, OUTPUT);
  pinMode(R_IN1, OUTPUT); pinMode(R_IN2, OUTPUT);
  pwmSetup(L_PWM, CH_L);
  pwmSetup(R_PWM, CH_R);
  stopAll();
  for (int i = 0; i < 4; i++) {
    pinMode(ENC_PIN[i], INPUT_PULLUP);
    attachInterrupt(digitalPinToInterrupt(ENC_PIN[i]), isr[i], RISING);
  }
  Serial.println("\nEXPLORER ROVER DIAGNOSTIC v2 READY");
  Serial.println("g = full check, 1-8 = one step 20 s, n = encoder IRQ on/off, p = cross-wire probes, i = idle noise, c = hand turn, +/- = PWM, x = stop");
}

void loop() {
  heartbeat();
  while (Serial.available()) {
    char c = Serial.read();
    if (c == 'g') {
      Serial.println("\n######## DIAGNOSTIC START ########");
      idleNoiseTest();
      runRange(0, N_STEPS);
    }
    else if (c == 'p') runRange(FIRST_PROBE, N_STEPS);
    else if (c == 'i') idleNoiseTest();
    else if (c == 'c') handTurnTest();
    else if (c >= '1' && c <= '8') {   // one step, 20 s, for scope work ('x' aborts)
      int f = runStep(c - '0', 20000);
      Serial.println(f < 0 ? "# ABORTED" : "# step done");
    }
    else if (c == 'n') {                // toggle encoder interrupts (FILT300 polling always runs)
      isrOn = !isrOn;
      for (int i = 0; i < 4; i++) {
        if (isrOn) attachInterrupt(digitalPinToInterrupt(ENC_PIN[i]), isr[i], RISING);
        else detachInterrupt(digitalPinToInterrupt(ENC_PIN[i]));
      }
      Serial.printf("# encoder interrupts %s\n", isrOn ? "ON" : "OFF (raw columns will read 0)");
    }
    else if (c == 'x') { stopAll(); Serial.println("# STOP"); }
    else if (c == '+') { testPwm = min(testPwm + 10, MAX_DUTY); Serial.printf("# test PWM %d\n", testPwm); }
    else if (c == '-') { testPwm = max(testPwm - 10, 0); Serial.printf("# test PWM %d\n", testPwm); }
  }
}
