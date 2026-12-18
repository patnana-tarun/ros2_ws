// IMU MAGNETOMETER TEST: does the AK09916 magnetometer inside the ICM-20948 answer and read sensibly?
// Read-only. Motor power OFF (motors and their wires bend the magnetic field).
// Prints every 200 ms: mx my mz (micro-tesla), |B| (total field), rough heading = atan2(my, mx) (UNCALIBRATED).
// Pass:
//   - "mag WHO_AM_I: All is well."  (AK09916 found through the ICM-20948's internal I2C master)
//   - |B| about 25..65 uT at rest (Earth's field; India ~45 uT) and steady (+-1 uT)
//   - turning the rover a full circle by hand: mx/my swing up and down (a circle with an offset = normal before calibration)

#include <SPI.h>
#include "ICM_20948.h"

const int PIN_SCK = 18, PIN_MISO = 19, PIN_MOSI = 23, PIN_CS = 5;
ICM_20948_SPI imu;

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("# IMU MAGNETOMETER TEST (AK09916 in ICM-20948)");
  pinMode(PIN_CS, OUTPUT);
  digitalWrite(PIN_CS, HIGH);
  SPI.begin(PIN_SCK, PIN_MISO, PIN_MOSI, PIN_CS);
  for (int t = 0; t < 5; t++) {
    imu.begin(PIN_CS, SPI, 4000000);           // begin() also starts the magnetometer
    if (imu.status == ICM_20948_Stat_Ok) break;
    delay(300);
  }
  Serial.printf("# imu.begin: %s\n", imu.statusString());
  imu.magWhoIAm();
  Serial.printf("# mag WHO_AM_I: %s\n", imu.statusString());
  Serial.println("t_ms,mx_uT,my_uT,mz_uT,B_uT,heading_deg");
}

void loop() {
  static uint32_t last = 0;
  if (millis() - last < 200) return;
  last = millis();
  if (!imu.dataReady()) return;
  imu.getAGMT();
  float mx = imu.magX(), my = imu.magY(), mz = imu.magZ();
  float b = sqrt(mx * mx + my * my + mz * mz);
  float h = atan2(my, mx) * 180.0f / PI;
  Serial.printf("%lu,%.2f,%.2f,%.2f,%.2f,%.1f\n", (unsigned long)millis(), mx, my, mz, b, h);
}
