#include <Servo.h>

Servo myServo;
const int servoPin = 41;
const int targetAngle = 26;

void setup() {
  myServo.attach(servoPin);
  myServo.write(targetAngle);
}

void loop() {
  // Nothing needed here for a static angle
}