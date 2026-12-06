#include <Servo.h>

// Mega D35, externally powered positional servo: nominal 0..270 degrees.
constexpr byte servoPin = 35;
constexpr byte potPin = A1;
constexpr int lowDegrees = 10, highDegrees = 260;
constexpr int minUs = 500, maxUs = 2500, centerUs = 1500;
constexpr int stepUs = 4;
constexpr unsigned long updateMs = 20, settleMs = 1000;
Servo servo;
int pulseUs = centerUs;

int pulseForDegrees(int degrees) {
  // Use 32-bit arithmetic: even 260 * 2000 overflows an AVR int.
  return minUs + (degrees * long(maxUs - minUs) + 135) / 270;
}

void stepToward(int targetUs) {
  pulseUs += constrain(targetUs - pulseUs, -stepUs, stepUs);
  servo.writeMicroseconds(pulseUs);
}

void sweepTo(int degrees) {
  const int targetUs = pulseForDegrees(degrees);
  Serial.print(F("SWEEP target_deg="));
  Serial.print(degrees);
  Serial.print(F(" target_us="));
  Serial.println(targetUs);
  while (pulseUs != targetUs) {
    delay(updateMs);
    stepToward(targetUs);
  }
}

void setup() {
  Serial.begin(115200);
  servo.attach(servoPin, minUs, maxUs);
  servo.writeMicroseconds(centerUs);
  Serial.println(F("CENTER target_deg=135 target_us=1500"));
  delay(settleMs);
  sweepTo(highDegrees);
  delay(settleMs);
  sweepTo(lowDegrees);
  delay(settleMs);
  Serial.println(F("Startup test complete. A1 now controls 10..260 deg."));
}

void loop() {
  static int accepted = -4;  // Accept the first ADC reading at any knob position.
  static int targetUs = pulseForDegrees(lowDegrees);
  delay(updateMs);
  int raw = analogRead(potPin);
  // Snap the endpoints and ignore small ADC changes to avoid jitter.
  if (raw <= 3) raw = 0;
  if (raw >= 1020) raw = 1023;
  if (abs(raw - accepted) >= 4 || (raw != accepted && (raw == 0 || raw == 1023))) {
    accepted = raw;
    const int degrees = lowDegrees + (long(raw) * (highDegrees - lowDegrees) + 511) / 1023;
    targetUs = pulseForDegrees(degrees);
    Serial.print(F("POT target_deg="));
    Serial.println(degrees);
  }
  if (pulseUs != targetUs) stepToward(targetUs);
}