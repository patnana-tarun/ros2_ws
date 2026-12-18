// IMU GYRO TEST (step 4): ICM-20948 on SPI, gyro bias calibration + heading.
// Motor power OFF. Keep the rover still for the first 2 s (calibration).
//
// Prints every 100 ms:  t_ms, gz_dps (bias removed), heading_deg, accZ_g
// Keys:  c = re-calibrate (keep still 2 s)   z = heading back to 0
//
// Pass:
//   - at rest: gz within +-0.1 deg/s, heading drifts < 1 deg per minute
//   - turn the rover by hand exactly 90 deg: heading reads 90 +- 3
//     (CCW / left turn = positive, ROS convention; if the sign is wrong the IMU is
//      mounted upside down -> we flip it in software later)
//   - accZ ~ +1.00 g with the rover flat (or -1.00 g if the board is upside down)

#include <SPI.h>
#include "ICM_20948.h"

const int PIN_SCK = 18, PIN_MISO = 19, PIN_MOSI = 23, PIN_CS = 5;
const uint32_t SPI_HZ = 4000000;          // 4 MHz (chip max 7 MHz)
const uint32_t READ_US = 10000;           // read gyro at 100 Hz
const uint32_t PRINT_MS = 100;            // print at 10 Hz
const uint32_t CAL_MS = 2000;             // calibration time
const float STILL_SD_DPS = 0.5f;          // calibration rejected if gyro noise is bigger (rover moved)

ICM_20948_SPI imu;

float biasX = 0, biasY = 0, biasZ = 0;    // deg/s
float heading = 0;                        // deg, sum of gz * dt
float gzNow = 0, azNow = 0;
uint32_t lastReadUs = 0;

// Read one fresh sample (waits up to 20 ms). Returns false on timeout.
bool readSample() {
  uint32_t t0 = millis();
  while (!imu.dataReady()) {
    if (millis() - t0 > 20) return false;
  }
  imu.getAGMT();
  return true;
}

// Keep still: average the gyro for CAL_MS. Retries if the rover moved.
void calibrate() {
  for (int attempt = 1; attempt <= 3; attempt++) {
    Serial.printf("# calibrating gyro bias - keep the rover STILL for %lu ms (try %d)\n",
                  (unsigned long)CAL_MS, attempt);
    double sx = 0, sy = 0, sz = 0, sz2 = 0;
    int n = 0;
    uint32_t t0 = millis();
    while (millis() - t0 < CAL_MS) {
      if (readSample()) {
        float gx = imu.gyrX(), gy = imu.gyrY(), gz = imu.gyrZ();
        sx += gx; sy += gy; sz += gz; sz2 += (double)gz * gz;
        n++;
      }
      delay(5);
    }
    if (n < 50) { Serial.println("# calibration FAILED: too few samples"); continue; }
    float mz = sz / n;
    float sdz = sqrt(sz2 / n - (double)mz * mz);
    if (sdz > STILL_SD_DPS) {
      Serial.printf("# rover moved during calibration (gz sd %.2f deg/s) - retrying\n", sdz);
      continue;
    }
    biasX = sx / n; biasY = sy / n; biasZ = mz;
    heading = 0;
    Serial.printf("# bias X %.3f  Y %.3f  Z %.3f deg/s  (%d samples, gz sd %.3f)\n",
                  biasX, biasY, biasZ, n, sdz);
    return;
  }
  Serial.println("# calibration gave up - bias stays at the old value");
}

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("# IMU GYRO TEST (ICM-20948, SPI)");

  pinMode(PIN_CS, OUTPUT);
  digitalWrite(PIN_CS, HIGH);
  SPI.begin(PIN_SCK, PIN_MISO, PIN_MOSI, PIN_CS);

  for (int tries = 0; tries < 5; tries++) {
    imu.begin(PIN_CS, SPI, SPI_HZ);
    Serial.printf("# imu.begin: %s\n", imu.statusString());
    if (imu.status == ICM_20948_Stat_Ok) break;
    delay(500);
  }
  if (imu.status != ICM_20948_Stat_Ok) {
    Serial.println("# IMU NOT FOUND - check wiring/power. Stopping.");
    while (true) delay(1000);
  }

  // Gyro +-250 dps (finest resolution), accel +-2 g
  ICM_20948_fss_t fss;
  fss.a = gpm2;
  fss.g = dps250;
  imu.setFullScale(ICM_20948_Internal_Acc | ICM_20948_Internal_Gyr, fss);

  // Low-pass filters: gyro ~51 Hz, accel ~50 Hz (cuts motor vibration later)
  ICM_20948_dlpcfg_t dl;
  dl.a = acc_d50bw4_n68bw8;
  dl.g = gyr_d51bw2_n73bw3;
  imu.setDLPFcfg(ICM_20948_Internal_Acc | ICM_20948_Internal_Gyr, dl);
  imu.enableDLPF(ICM_20948_Internal_Acc, true);
  imu.enableDLPF(ICM_20948_Internal_Gyr, true);
  Serial.printf("# config: %s\n", imu.statusString());

  calibrate();
  Serial.println("t_ms,gz_dps,heading_deg,accZ_g");
  lastReadUs = micros();
}

void loop() {
  // 1) read + integrate at 100 Hz
  uint32_t nowUs = micros();
  if (nowUs - lastReadUs >= READ_US) {
    float dt = (nowUs - lastReadUs) / 1000000.0f;
    lastReadUs = nowUs;
    if (readSample()) {
      gzNow = imu.gyrZ() - biasZ;
      azNow = imu.accZ() / 1000.0f;       // mg -> g
      heading += gzNow * dt;
    }
  }

  // 2) print at 10 Hz
  static uint32_t lastPrint = 0;
  if (millis() - lastPrint >= PRINT_MS) {
    lastPrint = millis();
    Serial.printf("%lu,%.3f,%.2f,%.3f\n", (unsigned long)millis(), gzNow, heading, azNow);
  }

  // 3) keys
  if (Serial.available()) {
    char c = Serial.read();
    if (c == 'c') { calibrate(); lastReadUs = micros(); }
    else if (c == 'z') { heading = 0; Serial.println("# heading = 0"); }
  }
}
