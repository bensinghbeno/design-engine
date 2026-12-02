#include <Servo.h>

// Mega D35, externally powered positional servo: nominal 0..270 degrees.
constexpr byte servoPin = 35;
constexpr int minUs = 500, maxUs = 2500, centerUs = 1500;
constexpr int stepUs = 4;
constexpr unsigned long updateMs = 20, settleMs = 1000;
Servo servo;
int pulseUs = centerUs;

void sweepTo(int degrees) {
  // Use 32-bit arithmetic: even 260 * 2000 overflows an AVR int.
  const int targetUs = minUs + (degrees * long(maxUs - minUs) + 135) / 270;
  Serial.print(F("SWEEP target_deg="));
  Serial.print(degrees);
  Serial.print(F(" target_us="));
  Serial.println(targetUs);
  while (pulseUs != targetUs) {
    delay(updateMs);
    pulseUs += constrain(targetUs - pulseUs, -stepUs, stepUs);
    servo.writeMicroseconds(pulseUs);
  }
}

void setup() {
  Serial.begin(115200);
  servo.attach(servoPin, minUs, maxUs);
  servo.writeMicroseconds(centerUs);
  Serial.println(F("CENTER target_deg=135 target_us=1500"));
  delay(settleMs);
  sweepTo(260);
  delay(settleMs);
  sweepTo(10);
  Serial.println(F("DONE holding target_deg=10 until reset"));
}

void loop() {
  // One pass per boot. Remain attached to hold the final target.
}