// Passive Mega ADC test. Change these pins to match the potentiometer wipers.
const byte pins[] = {A0, A1, A4, A8, A12, A5};
// Rounded raw means from the uninterrupted four-pin capture (after CSV header).
const int centers[] = {539, -1, 549, 666, 686, 535}; // A1 has no measured test center.
const int centerBuffer = 20;
struct Stats {
  int raw, low, high, windowLow, windowHigh, maxStep;
  void resetWindow() { windowLow = 1023; windowHigh = maxStep = 0; }
  void reset() { raw = -1; low = 1023; high = 0; resetWindow(); }
  void sample(int v) {
    if (raw >= 0) { int step = abs(v - raw); maxStep = max(maxStep, step); }
    raw = v; low = min(low, v); high = max(high, v);
    windowLow = min(windowLow, v); windowHigh = max(windowHigh, v);
  }
} stats[sizeof(pins)];

unsigned long lastSample, lastReport;
void setup() {
  pinMode(8, INPUT_PULLUP);  // Gripper switch shorts D8 to GND when pressed.
  Serial.begin(115200);
  for (Stats &s : stats) s.reset();
  Serial.println(F("Send r to reset ranges. pp and max_step cover each 250 ms window (ADC counts)."));
  Serial.println(F("ms,pin,raw,min,max,span,pp,max_step,in_center_band"));
}

void loop() {
  while (Serial.available()) {
    if (Serial.read() == 'r') for (Stats &s : stats) s.reset();
  }
  unsigned long now = millis();
  if (now - lastSample < 5) return;
  lastSample = now;
  bool report = now - lastReport >= 250;
  for (byte i = 0; i < sizeof(pins); ++i) {
    analogRead(pins[i]); // Discard first conversion after switching channels.
    Stats &s = stats[i];
    s.sample(analogRead(pins[i]));
    if (!report) continue;
    Serial.print(now); Serial.print(F(",A")); Serial.print(pins[i] - A0);
    int fields[] = {s.raw, s.low, s.high, s.high - s.low,
                    s.windowHigh - s.windowLow, s.maxStep};
    for (int value : fields) { Serial.print(','); Serial.print(value); }
    Serial.print(',');
    if (centers[i] < 0) Serial.println(F("NA"));
    else Serial.println(abs(s.raw - centers[i]) <= centerBuffer ? 1 : 0);
    s.resetWindow();
  }
  if (report) {
    Serial.print(F("D8,")); Serial.println(digitalRead(8));
    lastReport = now;
  }
}