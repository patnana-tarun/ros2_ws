// T5 IMU ID: which IMU chip is on the SPI pins, and does it answer?
// Reads the "WHO_AM_I" ID register of the two candidate chip families every 2 s.
// Read-only: writes nothing to the IMU.
//   ICM-20948 (SparkFun board) : register 0x00 should read 0xEA
//   MPU6500 / MPU9250 family   : register 0x75 reads 0x70 (MPU6500), 0x71 (MPU9250),
//                                0x73 (MPU9255), 0x68 (MPU6000)
//   0x00 or 0xFF on both       : no answer -> check wiring / power / CS
// Pass: one of the known IDs above appears, the same every time.

#include <SPI.h>

const int PIN_SCK = 18, PIN_MISO = 19, PIN_MOSI = 23, PIN_CS = 5;

uint8_t readReg(uint8_t reg) {
  SPI.beginTransaction(SPISettings(1000000, MSBFIRST, SPI_MODE0));  // 1 MHz
  digitalWrite(PIN_CS, LOW);
  SPI.transfer(reg | 0x80);          // bit 7 = 1 means "read"
  uint8_t value = SPI.transfer(0x00);
  digitalWrite(PIN_CS, HIGH);
  SPI.endTransaction();
  return value;
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_CS, OUTPUT);
  digitalWrite(PIN_CS, HIGH);
  SPI.begin(PIN_SCK, PIN_MISO, PIN_MOSI, PIN_CS);
  delay(500);
  Serial.println("T5 IMU ID ready");
}

void loop() {
  uint8_t idIcm = readReg(0x00);
  uint8_t idMpu = readReg(0x75);

  const char* guess = "no known ID - check wiring";
  if (idIcm == 0xEA) guess = "ICM-20948";
  else if (idMpu == 0x70) guess = "MPU6500";
  else if (idMpu == 0x71) guess = "MPU9250";
  else if (idMpu == 0x73) guess = "MPU9255";
  else if (idMpu == 0x68) guess = "MPU6000";

  Serial.printf("reg 0x00 = 0x%02X   reg 0x75 = 0x%02X   -> %s\n", idIcm, idMpu, guess);
  delay(2000);
}
