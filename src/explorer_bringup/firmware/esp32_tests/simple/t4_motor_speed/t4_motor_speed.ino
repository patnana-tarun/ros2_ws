// T4 MOTOR SPEED: drive at a fixed PWM and read each wheel's speed from its encoder.
// Each run lasts 5 s, then the motors stop by themselves.
//   w both forward   s both reverse   1 left only   2 right only   x stop
//   + / -  PWM +10 / -10 (start 120, max 191)
// Prints every 1 s: counts in that second and speed (m/s) per wheel.
// Pass: running wheels show similar speeds; wheels on a stopped side show 0.
// Wheels lifted (or on the floor with space). Laptop charger unplugged.

const int L_PWM = 25, L_IN1 = 14, L_IN2 = 13;
const int R_PWM = 33, R_IN1 = 26, R_IN2 = 27;
const int MAX_DUTY = 191;
const unsigned long RUN_MS = 5000;

const int ENC_PIN[4] = {16, 17, 21, 22};      // LF, LR, RF, RR
const unsigned long STABLE_US = 300;
const float M_PER_COUNT = 3.14159f * 0.063f / 40.0f;   // 63 mm wheel, 40 counts/turn

int pwm = 120;
bool running = false;
unsigned long startMs = 0;

int candLevel[4], goodLevel[4];
unsigned long candSince[4];
long counts[4], lastCounts[4];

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

void side(int pwmPin, int ch, int in1, int in2, int dir) {
  digitalWrite(in1, dir > 0 ? HIGH : LOW);
  digitalWrite(in2, dir < 0 ? HIGH : LOW);
  pwmOut(pwmPin, ch, dir == 0 ? 0 : pwm);
}

void drive(int left, int right) {
  side(L_PWM, 0, L_IN1, L_IN2, left);
  side(R_PWM, 1, R_IN1, R_IN2, right);
  running = (left != 0 || right != 0);
  startMs = millis();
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
    candSince[i] = micros();
    counts[i] = lastCounts[i] = 0;
  }
  delay(500);
  Serial.println("T4 MOTOR SPEED ready: w s 1 2 x, + - PWM (each run 5 s)");
}

void loop() {
  // 1) encoder filter (same as T3)
  unsigned long now = micros();
  for (int i = 0; i < 4; i++) {
    int level = digitalRead(ENC_PIN[i]);
    if (level != candLevel[i]) { candLevel[i] = level; candSince[i] = now; }
    else if (level != goodLevel[i] && now - candSince[i] >= STABLE_US) {
      goodLevel[i] = level;
      counts[i]++;
    }
  }

  // 2) auto stop
  if (running && millis() - startMs > RUN_MS) { drive(0, 0); Serial.println("stopped"); }

  // 3) print once per second
  static unsigned long lastPrint = 0;
  if (millis() - lastPrint >= 1000) {
    lastPrint = millis();
    long d[4];
    for (int i = 0; i < 4; i++) { d[i] = counts[i] - lastCounts[i]; lastCounts[i] = counts[i]; }
    Serial.printf("PWM %3d | counts/s LF %3ld LR %3ld RF %3ld RR %3ld | m/s %.2f %.2f %.2f %.2f\n",
                  running ? pwm : 0, d[0], d[1], d[2], d[3],
                  d[0] * M_PER_COUNT, d[1] * M_PER_COUNT, d[2] * M_PER_COUNT, d[3] * M_PER_COUNT);
  }

  // 4) keys
  while (Serial.available()) {
    char c = Serial.read();
    switch (c) {
      case 'w': drive( 1,  1); Serial.printf("both forward, PWM %d\n", pwm); break;
      case 's': drive(-1, -1); Serial.printf("both reverse, PWM %d\n", pwm); break;
      case '1': drive( 1,  0); Serial.printf("left only, PWM %d\n", pwm); break;
      case '2': drive( 0,  1); Serial.printf("right only, PWM %d\n", pwm); break;
      case 'x': drive( 0,  0); Serial.println("stop"); break;
      case '+': pwm = min(pwm + 10, MAX_DUTY); Serial.printf("PWM %d\n", pwm); break;
      case '-': pwm = max(pwm - 10, 0);        Serial.printf("PWM %d\n", pwm); break;
    }
  }
}
