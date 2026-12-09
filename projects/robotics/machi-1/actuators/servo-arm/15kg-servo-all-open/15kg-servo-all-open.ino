#include <Servo.h>

// Mega D35, externally powered positional servo: nominal 0..270 degrees.
constexpr byte servoPin = 35;
constexpr byte potPin = A0;
constexpr int potCenter = 240, potMax = 390;
constexpr int centerLow = potCenter - 8, centerHigh = potCenter + 8;
constexpr int lowDegrees = 55, centerDegrees = 120, highDegrees = 167;
constexpr int minUs = 500, maxUs = 2500;
constexpr unsigned long updateMs = 20, settleMs = 1000;
constexpr float accelRadS2 = 100.0f;
// Convert rad/s² to change in pulse displacement per 20 ms update.
constexpr float deltaStepUs = accelRadS2 * (maxUs - minUs) / (1.5f * PI)
                              * (updateMs / 1000.0f) * (updateMs / 1000.0f);
Servo servo;

int pulseForDegrees(int degrees) {
  degrees = constrain(degrees, lowDegrees, highDegrees);
  // Use 32-bit arithmetic: even 260 * 2000 overflows an AVR int.
  return minUs + (degrees * long(maxUs - minUs) + 135) / 270;
}

constexpr int startupDegrees = centerDegrees;
const int startupUs = pulseForDegrees(startupDegrees);
float pulseUs = startupUs, stepUs = 0;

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
  servo.writeMicroseconds(startupUs);
  Serial.print(F("STARTUP target_deg="));
  Serial.print(startupDegrees);
  Serial.print(F(" target_us="));
  Serial.println(startupUs);
  delay(settleMs);
  Serial.println(F("Move the A0 potentiometer to center to start tracking."));
}

void loop() {
  static int accepted = -4;
  static int targetUs = startupUs;
  static bool knobReady = false;
  delay(updateMs);
  const int adcReading = analogRead(potPin);
  int raw = adcReading;
  if (!knobReady) {
    if (raw < centerLow || raw > centerHigh) {
      static unsigned long lastReportMs = 0;
      const unsigned long now = millis();
      if (now - lastReportMs >= 250) {
        lastReportMs = now;
        Serial.print(F("A0="));
        Serial.print(raw);
        Serial.print(F(" | calibrated 0..390 | pickup=240 (232..248) | move toward "));
        Serial.println(raw < centerLow ? F("higher readings") : F("lower readings"));
      }
      return;
    }
    knobReady = true;
    Serial.println(F("Pot centered. Tracking started (55..167 deg)."));
    // Process this reading immediately, starting the ramp from the startup pose.
  }
  raw = constrain(raw, 0, potMax);
  if (abs(raw - accepted) >= 4 || (raw != accepted && (raw == 0 || raw == potCenter || raw == potMax))) {
    accepted = raw;
    const int degrees = raw <= potCenter
      ? centerDegrees + (long(potCenter - raw) * (highDegrees - centerDegrees) + potCenter / 2) / potCenter
      : lowDegrees + (long(potMax - raw) * (centerDegrees - lowDegrees) + (potMax - potCenter) / 2) / (potMax - potCenter);
    targetUs = pulseForDegrees(degrees);
    Serial.print(F("POT target_deg="));
    Serial.print(degrees);
    Serial.print(F(" A0="));
    Serial.println(adcReading);
  }
  stepToward(targetUs);
}