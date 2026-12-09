#include <Servo.h>

// Mega D35, externally powered positional servo: nominal 0..270 degrees.
constexpr byte servoPin = 35;
constexpr byte potPin = A0;
constexpr int potCenter = 260, potMax = 385;
constexpr int centerLow = potCenter - 8, centerHigh = potCenter + 8;
constexpr int lowDegrees = 30, highDegrees = 250;
constexpr int minUs = 500, maxUs = 2500, centerUs = 1500;
constexpr unsigned long updateMs = 20, settleMs = 1000;
constexpr float accelRadS2 = 100.0f;
// Convert rad/s² to change in pulse displacement per 20 ms update.
constexpr float deltaStepUs = accelRadS2 * (maxUs - minUs) / (1.5f * PI)
                              * (updateMs / 1000.0f) * (updateMs / 1000.0f);
Servo servo;
float pulseUs = centerUs, stepUs = 0;

int pulseForDegrees(int degrees) {
  degrees = constrain(degrees, lowDegrees, highDegrees);
  // Use 32-bit arithmetic: even 260 * 2000 overflows an AVR int.
  return minUs + (degrees * long(maxUs - minUs) + 135) / 270;
}

void stepToward(int targetUs) {
  const float error = targetUs - pulseUs;
  if (error == 0 && stepUs == 0) return;
  // Choose the fastest step that leaves enough updates to brake to rest.
  // n braking steps cover at most deltaStepUs * n * (n + 1) / 2.
  const float n = max(1.0f, ceilf((sqrtf(1 + 8 * fabsf(error) / deltaStepUs) - 1) / 2));
  const float speed = fabsf(error) / n + deltaStepUs * (n - 1) / 2;
  const float desired = error < 0 ? -speed : speed;
  stepUs += constrain(desired - stepUs, -deltaStepUs, deltaStepUs);
  pulseUs += stepUs;
  servo.writeMicroseconds(constrain((int)lroundf(pulseUs), pulseForDegrees(lowDegrees), pulseForDegrees(highDegrees)));
}

void setup() {
  Serial.begin(115200);
  servo.attach(servoPin, minUs, maxUs);
  servo.writeMicroseconds(centerUs);
  Serial.println(F("CENTER target_deg=135 target_us=1500"));
  delay(settleMs);
  Serial.println(F("Move the A0 potentiometer to center to start tracking."));
}

void loop() {
  static int accepted = -4;
  static int targetUs = centerUs;
  static bool knobReady = false;
  delay(updateMs);
  int raw = analogRead(potPin);
  if (!knobReady) {
    if (raw < centerLow || raw > centerHigh) {
      static unsigned long lastReportMs = 0;
      const unsigned long now = millis();
      if (now - lastReportMs >= 250) {
        lastReportMs = now;
        Serial.print(F("A0="));
        Serial.print(raw);
        Serial.print(F(" | calibrated 0..385 | center=260 (252..268) | move toward "));
        Serial.println(raw < centerLow ? F("higher readings") : F("lower readings"));
      }
      return;
    }
    knobReady = true;
    accepted = raw;
    Serial.println(F("Pot centered. Tracking started (30..250 deg)."));
    return;  // Hold 135 degrees until the knob moves away from center.
  }
  // Snap the endpoints and ignore small ADC changes to avoid jitter.
  if (raw <= 3) raw = 0;
  if (raw >= potMax - 3) raw = potMax;
  if (abs(raw - accepted) >= 4 || (raw != accepted && (raw == 0 || raw == potCenter || raw == potMax))) {
    accepted = raw;
    const int degrees = raw <= potCenter
      ? map(raw, 0, potCenter, lowDegrees, 135)
      : map(raw, potCenter, potMax, 135, highDegrees);
    targetUs = pulseForDegrees(degrees);
    Serial.print(F("POT target_deg="));
    Serial.println(degrees);
  }
  stepToward(targetUs);
}