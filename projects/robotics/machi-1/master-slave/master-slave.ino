#include <Servo.h>
#include <ctype.h>

Servo servo;
Servo elbow;
constexpr float deltaStep = 100.0f * 2000 / (1.5f * PI) * .020f * .020f;
int pulse(int deg) { return 500 + (deg * 2000L + 135) / 270; }
const int rollParkUs = pulse(115);
float positionUs = rollParkUs, stepUs = 0;
int targetUs = rollParkUs;
unsigned long lastCommand, lastTick;
char line[16];
byte used;
bool discard;
bool commanded;

void updateElbow(unsigned long now, bool enabled) {
  static float pos=pulse(110), velocity=0, filtered=468;
  static int history[5]={468,468,468,468,468}, accepted=468, target=pulse(110);
  static byte index=0;
  static unsigned long since;
  static bool timing=false, ready=false;
  if (!enabled) { velocity=0; timing=false; return; }
  analogRead(A8);
  int raw=analogRead(A8);
  if (!ready) {
    if (now<1000 || raw<450 || raw>460) { timing=false; return; }
    if (!timing) { timing=true; since=now; }
    if (now-since>=500) ready=true;
    return;
  }
  history[index]=constrain(raw,6,760);
  index=(index+1)%5;
  int sorted[5];
  for (byte i=0;i<5;i++) {
    byte j=i;
    while (j && sorted[j-1]>history[i]) { sorted[j]=sorted[j-1]; --j; }
    sorted[j]=history[i];
  }
  filtered+=.25f*(sorted[2]-filtered);
  raw=lroundf(filtered);
  if (abs(raw-accepted)>=4 || raw==6 || raw==468 || raw==760) {
    accepted=raw;
    target=pulse(raw<=468 ? 110+((468L-raw)*140+231)/462 : 30+((760L-raw)*80+146)/292);
  }
  float error=target-pos;
  float n=fmaxf(1,ceilf((sqrtf(1+8*fabsf(error)/deltaStep)-1)/2));
  float desired=copysignf(fabsf(error)/n+deltaStep*(n-1)/2,error);
  velocity+=constrain(desired-velocity,-deltaStep,deltaStep);
  pos=constrain(pos+velocity,pulse(30),pulse(250));
  elbow.writeMicroseconds(lroundf(pos));
}

void request() {
  if (used < 9) return;
  for (byte i=1; i<=8; ++i) if (!isxdigit(line[i])) return;
  if (line[0]=='?' && used==9) {
    analogRead(A0); // shoulder pitch; discard first sample after switching channels
    unsigned total=0;
    for (byte i=0;i<8;i++) total+=analogRead(A0);
    Serial.print(F("POT ")); Serial.write(line+1,8); Serial.print(' '); Serial.println((total+4)/8);
  } else if (line[0]=='R' && (used==12 || used==13) && line[9]==' ') {
    int deg=0;
    for (byte i=10;i<used;i++) {
      if (!isdigit(line[i])) return;
      deg=10*deg+line[i]-'0';
    }
    if (deg<55 || deg>167) return;
    targetUs=pulse(deg); lastCommand=millis();
    commanded=true;
    analogRead(A4);
    Serial.print(F("A4 ")); Serial.write(line+1,8); Serial.print(' '); Serial.println(analogRead(A4));
  }
}

void setup() {
  Serial.begin(115200);
  servo.writeMicroseconds(targetUs);
  servo.attach(35,500,2500);
  // A8 isolation: leave D37 unattached, including during startup.
  // elbow.attach(37,500,2500);
  // elbow.writeMicroseconds(pulse(110));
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
  // updateElbow(now, commanded && now-lastCommand<=200);
  // Park on host shutdown or link loss while servo power remains available.
  if (!commanded || now-lastCommand>200) { commanded=false; targetUs=rollParkUs; }
  float error=targetUs-positionUs;
  float n=fmaxf(1,ceilf((sqrtf(1+8*fabsf(error)/deltaStep)-1)/2));
  float desired=copysignf(fabsf(error)/n+deltaStep*(n-1)/2,error);
  stepUs+=constrain(desired-stepUs,-deltaStep,deltaStep);
  positionUs=constrain(positionUs+stepUs,pulse(55),pulse(167));
  servo.writeMicroseconds(lroundf(positionUs));
}