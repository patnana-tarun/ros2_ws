// T7 DRIVE CHECK: forward, backward, left side only, right side only + one report
//   g = all 4 runs in a row (forward, backward, left only, right only)
//   f = forward only   b = backward only   l = left side only   r = right side only
//   x = stop now       + / - = PWM +10 / -10 (start 130, max 191)
// Each run: 5 s at a fixed PWM (open loop), then 1 s stop. Nothing is printed while the
// motors run. After the run(s) one report: counts, m/s, longest gap and a verdict per wheel.
// Needs: wheels LIFTED, motor power ON only AFTER the ESP32 has booted, laptop charger UNPLUGGED.
// Pass:
//   forward / backward : all 4 wheels OK, within ~15 % of each other
//   left only          : LF + LR turn, RF + RR stay still (< 10 counts)
//   right only         : RF + RR turn, LF + LR stay still
// SAFETY: task watchdog 1 s - if loop() freezes, the ESP32 resets itself and setup() stops the motors.
// Encoders cannot sense direction: watch the wheels to confirm forward / backward really is.

#include <esp_task_wdt.h>
#include <esp_system.h>
const uint32_t WDT_MS = 1000;

const int L_PWM = 25, L_IN1 = 14, L_IN2 = 13;
const int R_PWM = 33, R_IN1 = 26, R_IN2 = 27;
const int MAX_DUTY = 191;

const unsigned long RUN_MS   = 5000;   // each run
const unsigned long PAUSE_MS = 1000;   // stop after each run
const unsigned long SKIP_MS  = 1000;   // ignore the first 1 s of each run (spin-up)

const int ENC_PIN[4] = {16, 17, 21, 22};             // LF, LR, RF, RR
const char *NAME[4]  = {"LF", "LR", "RF", "RR"};
const int  SIDE[4]   = {0, 0, 1, 1};                  // 0 = left, 1 = right
const unsigned long STABLE_US = 300;                  // noise filter
const float M_PER_COUNT = 3.14159f * 0.0657f / 40.0f; // 65.7 mm effective wheel, 40 counts/turn

struct Run { const char *name; int dirL; int dirR; };
const Run RUNS[4] = {
  {"FORWARD",          1,  1},
  {"BACKWARD",        -1, -1},
  {"LEFT SIDE ONLY",   1,  0},
  {"RIGHT SIDE ONLY",  0,  1},
};

int pwm = 130;

// encoder filter state
int candLevel[4], goodLevel[4];
unsigned long candSince[4], lastEdgeUs[4];
long counts[4];

// results per run
long resCounts[4][4];
unsigned long resMaxGapUs[4][4];
bool resDone[4];

// sequence state
int queue[4], queueLen = 0, queuePos = 0;
int step = 0;                 // 0 idle, 1 running, 2 pause
unsigned long stepStartMs = 0;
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

// Soft start: ramp 0 -> pwm in ~260 ms (smaller current spike = less noise).
void drive(int dirL, int dirR) {
  sideDir(L_IN1, L_IN2, dirL);
  sideDir(R_IN1, R_IN2, dirR);
  if (dirL == 0 && dirR == 0) { pwmOut(L_PWM, 0, 0); pwmOut(R_PWM, 1, 0); return; }
  for (int d = 0; d <= pwm; d += 10) {
    pwmOut(L_PWM, 0, dirL ? d : 0); pwmOut(R_PWM, 1, dirR ? d : 0);
    unsigned long t = millis();
    while (millis() - t < 20) pollEncoders();
    esp_task_wdt_reset();
  }
  pwmOut(L_PWM, 0, dirL ? pwm : 0); pwmOut(R_PWM, 1, dirR ? pwm : 0);
}

void startMeasuring() {
  unsigned long now = micros();
  for (int i = 0; i < 4; i++) { startCounts[i] = counts[i]; maxGapUs[i] = 0; lastEdgeUs[i] = now; }
  measuring = true;
}

void stopMeasuring(int r) {
  unsigned long now = micros();
  for (int i = 0; i < 4; i++) {
    resCounts[r][i] = counts[i] - startCounts[i];
    unsigned long tail = now - lastEdgeUs[i];        // a wheel that stopped counting
    if (tail > maxGapUs[i]) maxGapUs[i] = tail;
    resMaxGapUs[r][i] = maxGapUs[i];
  }
  resDone[r] = true;
  measuring = false;
}

void printReport() {
  const float secs = (RUN_MS - SKIP_MS) / 1000.0f;
  int fails = 0;
  Serial.println();
  Serial.println("================== T7 DRIVE CHECK REPORT ==================");
  Serial.printf("PWM %d (open loop), measured %.1f s per run (first %lu ms skipped)\n", pwm, secs, SKIP_MS);
  for (int r = 0; r < 4; r++) {
    if (!resDone[r]) continue;
    long best = 1;
    for (int i = 0; i < 4; i++) {
      bool driven = SIDE[i] == 0 ? RUNS[r].dirL != 0 : RUNS[r].dirR != 0;
      if (driven && resCounts[r][i] > best) best = resCounts[r][i];
    }
    Serial.printf("\n%s\n", RUNS[r].name);
    Serial.println("wheel | should | counts |  m/s  | vs fastest | longest gap | verdict");
    for (int i = 0; i < 4; i++) {
      bool driven = SIDE[i] == 0 ? RUNS[r].dirL != 0 : RUNS[r].dirR != 0;
      long c = resCounts[r][i];
      float gapMs = resMaxGapUs[r][i] / 1000.0f;
      const char *v;
      if (driven) {
        float pct = 100.0f * c / best;
        v = (c < 10) ? "DEAD" : (pct < 85.0f) ? "LOW" : (gapMs > 60.0f) ? "GAPS" : "OK";
        Serial.printf("  %s  |  turn  | %6ld | %5.3f |   %5.1f %%  | %8.1f ms | %s\n",
                      NAME[i], c, c * M_PER_COUNT / secs, pct, gapMs, v);
      } else {
        v = (c < 10) ? "OK (still)" : "MOVED - should be still";
        Serial.printf("  %s  | still  | %6ld | %5.3f |      -     |        -    | %s\n",
                      NAME[i], c, c * M_PER_COUNT / secs, v);
      }
      if (v[0] != 'O') fails++;
    }
  }
  Serial.println("\nCSV,run,wheel,should,counts,mps,max_gap_ms");
  for (int r = 0; r < 4; r++) {
    if (!resDone[r]) continue;
    for (int i = 0; i < 4; i++) {
      bool driven = SIDE[i] == 0 ? RUNS[r].dirL != 0 : RUNS[r].dirR != 0;
      Serial.printf("CSV,%s,%s,%s,%ld,%.3f,%.1f\n", RUNS[r].name, NAME[i], driven ? "turn" : "still",
                    resCounts[r][i], resCounts[r][i] * M_PER_COUNT / secs, resMaxGapUs[r][i] / 1000.0f);
    }
  }
  Serial.printf("\nRESULT: %s (%d wheel check(s) not OK)\n", fails == 0 ? "PASS" : "FAIL", fails);
  Serial.println("===========================================================");
  Serial.println("Keys: g all, f forward, b backward, l left, r right, x stop, + - PWM");
}

void startQueue(const int *runs, int n) {
  for (int r = 0; r < 4; r++) resDone[r] = false;
  for (int i = 0; i < n; i++) queue[i] = runs[i];
  queueLen = n; queuePos = 0;
  Serial.printf("running %d test(s) at PWM %d, 5 s each - report at the end ...\n", n, pwm);
  Serial.flush();
  const Run &R = RUNS[queue[0]];
  drive(R.dirL, R.dirR);
  step = 1; stepStartMs = millis();
}

void stopAll(const char *why) {
  drive(0, 0);
  measuring = false;
  step = 0;
  Serial.println(why);
}

void setup() {
  Serial.begin(115200);
  pinMode(L_IN1, OUTPUT); pinMode(L_IN2, OUTPUT);
  pinMode(R_IN1, OUTPUT); pinMode(R_IN2, OUTPUT);
  pwmInit(L_PWM, 0);
  pwmInit(R_PWM, 1);
  drive(0, 0);
  for (int i = 0; i < 4; i++) {
    pinMode(ENC_PIN[i], INPUT_PULLUP);
    candLevel[i] = goodLevel[i] = digitalRead(ENC_PIN[i]);
    candSince[i] = lastEdgeUs[i] = micros();
    counts[i] = 0;
  }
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
  Serial.println("T7 DRIVE CHECK ready. Wheels LIFTED, switch motor power ON now.");
  Serial.println("Keys: g all, f forward, b backward, l left, r right, x stop, + - PWM");
}

void loop() {
  esp_task_wdt_reset();
  pollEncoders();

  unsigned long t = millis() - stepStartMs;
  if (step == 1) {                                   // running
    if (!measuring && t >= SKIP_MS && t < RUN_MS) startMeasuring();
    if (t >= RUN_MS) {
      stopMeasuring(queue[queuePos]);
      drive(0, 0);
      step = 2; stepStartMs = millis();
    }
  } else if (step == 2 && t >= PAUSE_MS) {           // pause done -> next run or report
    queuePos++;
    if (queuePos < queueLen) {
      const Run &R = RUNS[queue[queuePos]];
      drive(R.dirL, R.dirR);
      step = 1; stepStartMs = millis();
    } else {
      step = 0;
      printReport();
    }
  }

  while (Serial.available()) {
    char c = Serial.read();
    if (c == 'x') { stopAll("stopped by 'x' - no report"); continue; }
    if (step != 0) continue;                         // ignore other keys during a run
    static const int ALL[4] = {0, 1, 2, 3}, F[1] = {0}, B[1] = {1}, L[1] = {2}, R[1] = {3};
    if (c == 'g') startQueue(ALL, 4);
    else if (c == 'f') startQueue(F, 1);
    else if (c == 'b') startQueue(B, 1);
    else if (c == 'l') startQueue(L, 1);
    else if (c == 'r') startQueue(R, 1);
    else if (c == '+') { pwm = min(pwm + 10, MAX_DUTY); Serial.printf("PWM %d\n", pwm); }
    else if (c == '-') { pwm = max(pwm - 10, 80);       Serial.printf("PWM %d\n", pwm); }
  }
}
