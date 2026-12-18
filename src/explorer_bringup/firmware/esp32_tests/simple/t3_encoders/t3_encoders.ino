// T3 ENCODERS: does each encoder count correctly? (motors OFF)
// Turn one wheel by hand exactly one turn.
// Prints every 0.5 s: filtered counts (both edges) and raw edges per wheel.
//   r  reset counts
// Pass: one hand turn = 40 filtered counts on that wheel, other wheels stay 0.
//
// Filter: a new pin level is accepted only after it stays the same for 300 us.
// (Noise spikes last only microseconds; real slot edges last milliseconds.)

const int ENC_PIN[4] = {16, 17, 21, 22};
const char* NAME[4] = {"LF", "LR", "RF", "RR"};
const unsigned long STABLE_US = 300;

int candLevel[4], goodLevel[4];
unsigned long candSince[4];
long counts[4], rawEdges[4];

void resetCounts() {
  for (int i = 0; i < 4; i++) { counts[i] = 0; rawEdges[i] = 0; }
}

void setup() {
  Serial.begin(115200);
  for (int i = 0; i < 4; i++) {
    pinMode(ENC_PIN[i], INPUT_PULLUP);
    candLevel[i] = goodLevel[i] = digitalRead(ENC_PIN[i]);
    candSince[i] = micros();
  }
  resetCounts();
  delay(500);
  Serial.println("T3 ENCODERS ready (motors off). Turn one wheel 1 turn -> expect 40. r = reset");
}

void loop() {
  // Poll all 4 pins as fast as possible
  unsigned long now = micros();
  for (int i = 0; i < 4; i++) {
    int level = digitalRead(ENC_PIN[i]);
    if (level != candLevel[i]) {          // pin changed: start timing the new level
      candLevel[i] = level;
      candSince[i] = now;
      rawEdges[i]++;
    } else if (level != goodLevel[i] && now - candSince[i] >= STABLE_US) {
      goodLevel[i] = level;               // stable for 300 us -> real edge
      counts[i]++;
    }
  }

  static unsigned long lastPrint = 0;
  if (millis() - lastPrint >= 500) {
    lastPrint = millis();
    Serial.printf("count LF %4ld  LR %4ld  RF %4ld  RR %4ld   | raw edges %ld %ld %ld %ld\n",
                  counts[0], counts[1], counts[2], counts[3],
                  rawEdges[0], rawEdges[1], rawEdges[2], rawEdges[3]);
  }

  if (Serial.available()) {
    if (Serial.read() == 'r') { resetCounts(); Serial.println("reset"); }
  }
}
