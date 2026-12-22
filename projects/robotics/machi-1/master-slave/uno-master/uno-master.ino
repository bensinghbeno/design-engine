// Machi v1.5 standalone input-only bench test. No servo outputs or host commands.
void setup() {
  pinMode(2, INPUT_PULLUP);  // Gripper switch: D2 to GND when pressed.
  Serial.begin(115200);
}

void loop() {
  // Shoulder pitch, shoulder roll, elbow pitch, elbow yaw, elbow roll, wrist pitch.
  const byte pins[] = {A0, A1, A2, A3, A4, A5};
  // Labels follow the Uno wiring, not the legacy Mega analog pin numbers.
  for (byte i = 0; i < sizeof(pins); ++i) {
    analogRead(pins[i]);  // Discard the first conversion after switching inputs.
    int raw = analogRead(pins[i]);
    if (i) Serial.print(' ');
    Serial.print('A');
    Serial.print(i);
    Serial.print('=');
    Serial.print(raw);
  }
  Serial.print(F(" D2="));
  Serial.println(digitalRead(2));
  delay(100);  // Human-readable serial monitor rate.
}