// T1 ALIVE: is the ESP32 running and does serial work both ways?
// LED (GPIO 2) blinks 1 Hz. Prints uptime every second. Echoes any key you send.
// Pass: LED blinks, uptime counts up, typed keys come back as "got: <key>".

const int LED_PIN = 2;

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  delay(500);
  Serial.println("T1 ALIVE ready - type any key");
}

void loop() {
  static unsigned long last = 0;
  if (millis() - last >= 500) {
    last = millis();
    digitalWrite(LED_PIN, !digitalRead(LED_PIN));
    if (digitalRead(LED_PIN)) Serial.printf("uptime %lu s\n", millis() / 1000);
  }
  while (Serial.available()) {
    char c = Serial.read();
    if (c != '\n' && c != '\r') Serial.printf("got: %c\n", c);
  }
}
