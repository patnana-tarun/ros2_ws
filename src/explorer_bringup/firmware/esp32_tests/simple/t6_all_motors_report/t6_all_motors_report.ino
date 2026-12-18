// T6 ALL MOTORS + ENCODER REPORT
// Press 'g' -> all motors run FORWARD 5 s, stop 1 s, REVERSE 5 s, stop.
// Nothing is printed while the motors run (keeps the ESP32 busy only with counting).
// After the run it prints one report: counts, speed and longest gap per wheel.
//   g = start test     q = same test with the serial port OFF during the run (noise experiment)
//   x = stop now     + / - = PWM +10 / -10 (start 130, max 191)
// Needs: motor battery ON, wheels LIFTED, laptop charger UNPLUGGED.
// Pass: all 4 wheels within ~15 % of each other in both directions, no "DEAD", gaps < 60 ms.
// SAFETY: task watchdog 1 s. If loop() freezes (motor noise), the ESP32 resets itself and
// setup() switches the motors off. The boot line then says "reset reason: WATCHDOG".

#include <esp_task_wdt.h>
#include <esp_system.h>
const uint32_t WDT_MS = 1000;

const int L_PWM = 25, L_IN1 = 14, L_IN2 = 13;
const int R_PWM = 33, R_IN1 = 26, R_IN2 = 27;
const int MAX_DUTY = 191;

const unsigned long RUN_MS   = 5000;   // each direction
const unsigned long PAUSE_MS = 1000;   // stop between directions
const unsigned long SKIP_MS  = 1000;   // ignore the first 1 s of each run (spin-up)

const int ENC_PIN[4] = {16, 17, 21, 22};            // LF, LR, RF, RR
const char *NAME[4]  = {"LF", "LR", "RF", "RR"};
const unsigned long STABLE_US = 300;                 // noise filter
const float M_PER_COUNT = 3.14159f * 0.0657f / 40.0f; // 65.7 mm effective wheel, 40 counts/turn

int pwm = 130;
bool quiet = false;   // serial port switched off during the run ('q')

// encoder filter state
int candLevel[4], goodLevel[4];
unsigned long candSince[4], lastEdgeUs[4];
long counts[4];

// results: [0] = forward, [1] = reverse
long resCounts[2][4];
unsigned long resMaxGapUs[2][4];

// test sequence: 0 idle, 1 forward, 2 pause, 3 reverse
int phase = 0;
unsigned long phaseStartMs = 0;
bool measuring = false;
long startCounts[4];
unsigned long maxGapUs[4];

void pwmInit(int pin, int ch) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcAttachChannel(pin, 5000, 8, ch);
#else
  ledcSetup(ch, 5000, 8);
  ledcAttachPin(pin, ch);
#endif
}
void pwmOut(int pin, int ch, int duty) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcWrite(pin, duty);
#else
  ledcWrite(ch, duty);
#endif
}

void sideDir(int in1, int in2, int dir) {
  digitalWrite(in1, dir > 0 ? HIGH : LOW);
  digitalWrite(in2, dir < 0 ? HIGH : LOW);
}

// Soft start: ramp 0 -> pwm in ~250 ms (less current spike = less noise).
// The encoders are polled during the ramp so no counts are lost.
void pollEncoders();
void driveAll(int dir) {
  sideDir(L_IN1, L_IN2, dir);
  sideDir(R_IN1, R_IN2, dir);
  if (dir == 0) { pwmOut(L_PWM, 0, 0); pwmOut(R_PWM, 1, 0); return; }
  for (int d = 0; d <= pwm; d += 10) {
    pwmOut(L_PWM, 0, d); pwmOut(R_PWM, 1, d);
    unsigned long t = millis();
    while (millis() - t < 20) pollEncoders();
    esp_task_wdt_reset();
  }
  pwmOut(L_PWM, 0, pwm); pwmOut(R_PWM, 1, pwm);
}

void pollEncoders() {
  unsigned long now = micros();
  for (int i = 0; i < 4; i++) {
    int level = digitalRead(ENC_PIN[i]);
    if (level != candLevel[i]) { candLevel[i] = level; candSince[i] = now; }
    else if (level != goodLevel[i] && now - candSince[i] >= STABLE_US) {
      goodLevel[i] = level;
      counts[i]++;
      if (measuring) {
        unsigned long gap = now - lastEdgeUs[i];
        if (gap > maxGapUs[i]) maxGapUs[i] = gap;
      }
      lastEdgeUs[i] = now;
    }
  }
}

void startMeasuring() {
  unsigned long now = micros();
  for (int i = 0; i < 4; i++) { startCounts[i] = counts[i]; maxGapUs[i] = 0; lastEdgeUs[i] = now; }
  measuring = true;
}

void stopMeasuring(int dirIndex) {
  unsigned long now = micros();
  for (int i = 0; i < 4; i++) {
    resCounts[dirIndex][i] = counts[i] - startCounts[i];
    unsigned long tail = now - lastEdgeUs[i];         // a wheel that stopped counting
    if (tail > maxGapUs[i]) maxGapUs[i] = tail;
    resMaxGapUs[dirIndex][i] = maxGapUs[i];
  }
  measuring = false;
}

void printReport() {
  if (quiet) { Serial.begin(115200); delay(100); quiet = false; Serial.println("(serial was OFF during the run)"); }
  const float secs = (RUN_MS - SKIP_MS) / 1000.0f;
  Serial.println();
  Serial.println("================ T6 ENCODER REPORT ================");
  Serial.printf("PWM %d, measured %.1f s per direction (first %lu ms skipped)\n", pwm, secs, SKIP_MS);
  for (int d = 0; d < 2; d++) {
    long best = 1;
    for (int i = 0; i < 4; i++) if (resCounts[d][i] > best) best = resCounts[d][i];
    Serial.printf("\n%s\n", d == 0 ? "FORWARD" : "REVERSE");
    Serial.println("wheel | counts |  m/s  | vs fastest | longest gap | verdict");
    for (int i = 0; i < 4; i++) {
      long c = resCounts[d][i];
      float pct = 100.0f * c / best;
      float gapMs = resMaxGapUs[d][i] / 1000.0f;
      const char *v = (c < 10) ? "DEAD" : (pct < 85.0f) ? "LOW" : (gapMs > 60.0f) ? "GAPS" : "OK";
      Serial.printf("  %s  | %6ld | %5.3f |   %5.1f %%  | %8.1f ms | %s\n",
                    NAME[i], c, c * M_PER_COUNT / secs, pct, gapMs, v);
    }
  }
  Serial.println("\nCSV,dir,wheel,counts,mps,max_gap_ms");
  for (int d = 0; d < 2; d++)
    for (int i = 0; i < 4; i++)
      Serial.printf("CSV,%s,%s,%ld,%.3f,%.1f\n", d == 0 ? "fwd" : "rev", NAME[i], resCounts[d][i],
                    resCounts[d][i] * M_PER_COUNT / secs, resMaxGapUs[d][i] / 1000.0f);
  Serial.println("===================================================");
  Serial.println("Press 'g' to run again.");
}

void stopAll(const char *why) {
  driveAll(0);
  measuring = false;
  phase = 0;
  Serial.println(why);
}

void setup() {
  Serial.begin(115200);
  pinMode(L_IN1, OUTPUT); pinMode(L_IN2, OUTPUT);
  pinMode(R_IN1, OUTPUT); pinMode(R_IN2, OUTPUT);
  pwmInit(L_PWM, 0);
  pwmInit(R_PWM, 1);
  driveAll(0);
  for (int i = 0; i < 4; i++) {
    pinMode(ENC_PIN[i], INPUT_PULLUP);
    candLevel[i] = goodLevel[i] = digitalRead(ENC_PIN[i]);
    candSince[i] = lastEdgeUs[i] = micros();
    counts[i] = 0;
  }
  // task watchdog on the loop task: no reset for 1 s -> reboot (motors off in setup)
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  esp_task_wdt_config_t wdtCfg = { .timeout_ms = WDT_MS, .idle_core_mask = 0, .trigger_panic = true };
  if (esp_task_wdt_reconfigure(&wdtCfg) != ESP_OK) esp_task_wdt_init(&wdtCfg);
#else
  esp_task_wdt_init(WDT_MS / 1000, true);
#endif
  esp_task_wdt_add(NULL);

  delay(500);
  esp_reset_reason_t rr = esp_reset_reason();
  const char *rrName = (rr == ESP_RST_POWERON) ? "POWER-ON" :
                       (rr == ESP_RST_TASK_WDT || rr == ESP_RST_INT_WDT || rr == ESP_RST_WDT) ? "WATCHDOG (froze - motors were stopped)" :
                       (rr == ESP_RST_BROWNOUT) ? "BROWNOUT (supply dipped)" :
                       (rr == ESP_RST_PANIC) ? "PANIC (crash)" :
                       (rr == ESP_RST_EXT) ? "EN button / USB reset" : "other";
  Serial.printf("reset reason: %s (code %d)\n", rrName, (int)rr);
  Serial.println("T6 ALL MOTORS + ENCODER REPORT ready.");
  Serial.println("Wheels LIFTED, motor power ON, then press 'g'. 'x' = stop.");
}

void loop() {
  esp_task_wdt_reset();
  pollEncoders();

  unsigned long t = millis() - phaseStartMs;
  switch (phase) {
    case 1:  // forward
      if (!measuring && t >= SKIP_MS && t < RUN_MS) startMeasuring();
      if (t >= RUN_MS) { stopMeasuring(0); driveAll(0); phase = 2; phaseStartMs = millis(); }
      break;
    case 2:  // pause
      if (t >= PAUSE_MS) { driveAll(-1); phase = 3; phaseStartMs = millis(); }
      break;
    case 3:  // reverse
      if (!measuring && t >= SKIP_MS && t < RUN_MS) startMeasuring();
      if (t >= RUN_MS) { stopMeasuring(1); driveAll(0); phase = 0; printReport(); }
      break;
  }

  while (!quiet && Serial.available()) {
    char c = Serial.read();
    if (c == 'x') stopAll("stopped by 'x' - no report");
    else if (phase != 0) continue;   // ignore other keys during a run
    else if (c == 'g' || c == 'q') {
      Serial.printf("running%s: forward %lu s, pause, reverse %lu s at PWM %d ...\n",
                    c == 'q' ? " (serial OFF, 'x' won't work)" : "", RUN_MS / 1000, RUN_MS / 1000, pwm);
      Serial.flush();
      if (c == 'q') { Serial.end(); quiet = true; }
      driveAll(1);
      phase = 1;
      phaseStartMs = millis();
    }
    else if (c == '+') { pwm = min(pwm + 10, MAX_DUTY); Serial.printf("PWM %d\n", pwm); }
    else if (c == '-') { pwm = max(pwm - 10, 80);       Serial.printf("PWM %d\n", pwm); }
  }
}
