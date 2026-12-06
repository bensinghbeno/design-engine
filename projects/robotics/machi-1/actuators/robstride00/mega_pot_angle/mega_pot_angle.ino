// Mega 2560: reply to each tagged USB request with a fresh 10-bit A1 sample.
// No motor commands are generated on this board.
char request[10];  // '?' plus eight hex digits, followed by newline on the wire
uint8_t used = 0;
bool discard = false;

void setup() {
  pinMode(A1, INPUT);
  Serial.begin(115200);
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      if (!discard && used == 9 && request[0] == '?') {
        request[9] = '\0';
        unsigned int total = 0;
        for (byte i = 0; i < 8; ++i) total += analogRead(A1);
        Serial.print(F("POT "));
        Serial.print(request + 1);
        Serial.print(' ');
        Serial.println((total + 4) / 8);
      }
      used = 0;
      discard = false;
    } else if (used < 9 && !discard) {
      request[used++] = c;
    } else {
      discard = true;
    }
  }
}