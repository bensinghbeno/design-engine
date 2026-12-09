#include <Servo.h>
#include <ctype.h>

Servo servo;
constexpr float deltaStep = 100.0f * 2000 / (1.5f * PI) * .020f * .020f;
int pulse(int deg) { return 500 + (deg * 2000L + 135) / 270; }
float positionUs = pulse(120), stepUs = 0;
int targetUs = pulse(120);
unsigned long lastCommand, lastTick;
char line[16];
byte used;
bool discard;

void request() {
  if (used < 9) return;
  for (byte i=1; i<=8; ++i) if (!isxdigit(line[i])) return;
  if (line[0]=='?' && used==9) {
    analogRead(A1); // discard first sample after changing the ADC multiplexer
    unsigned total=0;
    for (byte i=0;i<8;i++) total+=analogRead(A1);
    Serial.print(F("POT ")); Serial.write(line+1,8); Serial.print(' '); Serial.println((total+4)/8);
  } else if (line[0]=='S' && (used==12 || used==13) && line[9]==' ') {
    int deg=0;
    for (byte i=10;i<used;i++) {
      if (!isdigit(line[i])) return;
      deg=10*deg+line[i]-'0';
    }
    if (deg<55 || deg>167) return;
    targetUs=pulse(deg); lastCommand=millis();
    analogRead(A0);
    Serial.print(F("A0 ")); Serial.write(line+1,8); Serial.print(' '); Serial.println(analogRead(A0));
  }
}

void setup() {
  Serial.begin(115200);
  servo.attach(35,500,2500);
  servo.writeMicroseconds(targetUs);
}

void loop() {
  for (byte budget=32; budget && Serial.available(); --budget) {
    char c=Serial.read();
    if (c=='\n') { if (!discard) request(); used=0; discard=false; }
    else if (used<sizeof(line)) line[used++]=c;
    else discard=true;
  }
  unsigned long now=millis();
  if (now-lastTick<20) return;
  lastTick=now;
  if (now-lastCommand>200) { stepUs=0; targetUs=lroundf(positionUs); return; }
  float error=targetUs-positionUs;
  float n=fmaxf(1,ceilf((sqrtf(1+8*fabsf(error)/deltaStep)-1)/2));
  float desired=copysignf(fabsf(error)/n+deltaStep*(n-1)/2,error);
  stepUs+=constrain(desired-stepUs,-deltaStep,deltaStep);
  positionUs=constrain(positionUs+stepUs,pulse(55),pulse(167));
  servo.writeMicroseconds(lroundf(positionUs));
}