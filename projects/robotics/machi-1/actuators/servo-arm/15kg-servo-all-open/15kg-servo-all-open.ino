#include <Servo.h>

// Mega D37, externally powered elbow servo: nominal 0..270 degrees.
constexpr byte servoPin = 37;
constexpr byte potPin = A8;
// A8 calibration: ADC minimum, servo-center reference, and ADC maximum.
constexpr int potMin = 6, potCenter = 468, potMax = 760;
constexpr int centerLow = 450, centerHigh = 460; // Startup pickup only.
constexpr unsigned long pickupHoldMs = 500;
constexpr int lowDegrees = 30, centerDegrees = 110, highDegrees = 250;
constexpr int minUs = 500, maxUs = 2500;
constexpr unsigned long updateMs = 20, settleMs = 1000;
constexpr float accelRadS2 = 100.0f;
// Convert rad/s² to change in pulse displacement per 20 ms update.
constexpr float deltaStepUs = accelRadS2 * (maxUs - minUs) / (1.5f * PI)
                              * (updateMs / 1000.0f) * (updateMs / 1000.0f);
Servo servo;

int pulseForDegrees(int degrees) {
  degrees = constrain(degrees, 0, 270);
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
  Serial.print(F("Holding 110 deg. Keep A8 at "));
  Serial.print(centerLow);
  Serial.print(F(".."));
  Serial.print(centerHigh);
  Serial.println(F(" for 500 ms to start tracking."));
}

int filterTrackingPot(int sample) {
  // Tracking starts at center. At 20 ms/sample the median rejects short spikes.
  static int history[5] = {potCenter, potCenter, potCenter, potCenter, potCenter};
  static byte next = 0;
  static float smoothed = potCenter;
  history[next] = constrain(sample, potMin, potMax);
  next = (next + 1) % 5;
  int sorted[5];
  for (int i = 0; i < 5; ++i) {
    int j = i;
    while (j > 0 && sorted[j - 1] > history[i]) {
      sorted[j] = sorted[j - 1];
      --j;
    }
    sorted[j] = history[i];
  }
  smoothed += 0.25f * (sorted[2] - smoothed);
  return (int)lroundf(smoothed);
}

void loop() {
  static int accepted = potCenter;
  static int targetUs = startupUs;
  static bool knobReady = false;
  delay(updateMs);
  const int adcReading = analogRead(potPin);
  int raw = adcReading;
  if (!knobReady) {
    static bool timingCenter = false;
    static unsigned long centerSince = 0;
    const unsigned long now = millis();
    if (raw < centerLow || raw > centerHigh) {
      timingCenter = false;
      static unsigned long lastReportMs = 0;
      if (now - lastReportMs >= 250) {
        lastReportMs = now;
        Serial.print(F("A8="));
        Serial.print(raw);
        Serial.print(F(" | calibrated "));
        Serial.print(potMin);
        Serial.print(F(".."));
        Serial.print(potMax);
        Serial.print(F(" | pickup="));
        Serial.print(centerLow);
        Serial.print(F(".."));
        Serial.print(centerHigh);
        Serial.print(F(" | move toward "));
        Serial.println(raw < centerLow ? F("higher readings") : F("lower readings"));
      }
      return;
    }
    if (!timingCenter) {
      timingCenter = true;
      centerSince = now;
    }
    if (now - centerSince < pickupHoldMs) return;
    knobReady = true;
    Serial.println(F("A8 stable. Tracking started at 110 deg."));
    return;
  }
  raw = filterTrackingPot(adcReading);
  if (abs(raw - accepted) >= 4 || (raw != accepted && (raw == potMin || raw == potCenter || raw == potMax))) {
    accepted = raw;
    const int degrees = raw <= potCenter
      ? centerDegrees + (long(potCenter - raw) * (highDegrees - centerDegrees) + (potCenter - potMin) / 2) / (potCenter - potMin)
      : lowDegrees + (long(potMax - raw) * (centerDegrees - lowDegrees) + (potMax - potCenter) / 2) / (potMax - potCenter);
    targetUs = pulseForDegrees(degrees);
    Serial.print(F("POT target_deg="));
    Serial.print(degrees);
    Serial.print(F(" A8="));
    Serial.print(adcReading);
    Serial.print(F(" filtered="));
    Serial.println(raw);
  }
  stepToward(targetUs);
}