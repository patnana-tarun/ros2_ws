// T2 MOTORS: do both sides drive in the right direction?
// Each key runs the motors for 2 s, then they stop by themselves.
//   w both forward   s both reverse   a spin left   d spin right
//   1 left forward only   2 right forward only   x stop
//   + / -  PWM +10 / -10 (start 120, max 191)
// Pass: w = all 6 wheels forward, s = all reverse, 1 = only left side, 2 = only right side.
// Wheels lifted. Laptop charger unplugged.

// Pins (see PIN_CONNECTIONS.txt)
const int L_PWM = 25, L_IN1 = 14, L_IN2 = 13;
const int R_PWM = 33, R_IN1 = 26, R_IN2 = 27;
const int MAX_DUTY = 191;
const unsigned long RUN_MS = 2000;

int pwm = 120;
unsigned long startMs = 0;
bool running = false;

// PWM setup that works on ESP32 core 2.x and 3.x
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

// dir: +1 forward, -1 reverse, 0 stop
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
  delay(500);
  Serial.println("T2 MOTORS ready: w s a d 1 2 x, + - PWM (each run 2 s)");
}

void loop() {
  if (running && millis() - startMs > RUN_MS) {
    drive(0, 0);
    Serial.println("stopped");
  }
  while (Serial.available()) {
    char c = Serial.read();
    switch (c) {
      case 'w': drive( 1,  1); Serial.printf("both forward, PWM %d\n", pwm); break;
      case 's': drive(-1, -1); Serial.printf("both reverse, PWM %d\n", pwm); break;
      case 'a': drive(-1,  1); Serial.printf("spin left, PWM %d\n", pwm); break;
      case 'd': drive( 1, -1); Serial.printf("spin right, PWM %d\n", pwm); break;
      case '1': drive( 1,  0); Serial.printf("left only, PWM %d\n", pwm); break;
      case '2': drive( 0,  1); Serial.printf("right only, PWM %d\n", pwm); break;
      case 'x': drive( 0,  0); Serial.println("stop"); break;
      case '+': pwm = min(pwm + 10, MAX_DUTY); Serial.printf("PWM %d\n", pwm); break;
      case '-': pwm = max(pwm - 10, 0);        Serial.printf("PWM %d\n", pwm); break;
    }
  }
}
