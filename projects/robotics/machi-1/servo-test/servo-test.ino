#include <Servo.h>

// Standalone positional servo test: disconnect the wrist linkage for full travel.
constexpr byte servoPin = 43;
constexpr int middle = 90, rightEnd = 180, leftEnd = 0;
Servo testServo;
int angle = middle;

void sweepTo(int target) {
  while (angle != target) {
    angle += (angle < target) ? 1 : -1;
    testServo.write(angle);
    delay(20);
  }
  delay(500);
}

void setup() {
  testServo.attach(servoPin, 1000, 2000);
  testServo.write(180);
  delay(1000);
}

void loop() {
      //testServo.write(10);

  // sweepTo(rightEnd);
  // sweepTo(leftEnd);
  // sweepTo(middle);
}