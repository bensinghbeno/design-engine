#include <Servo.h>
#include <ctype.h>

Servo servo;
Servo elbow;
Servo elbowPitch;
constexpr int pitchMin=101, pitchCenter=180, pitchMax=189;
constexpr float deltaStep = 100.0f * 2000 / (1.5f * PI) * .020f * .020f;
constexpr int rollMin=71, rollCenter=82, rollMax=139;
constexpr int yawMin=0, yawCenter=26, yawMax=79;
// Match the standalone calibration: default attach() and Servo.write(0..180).
int servoPulse(int deg) { return map(deg, 0, 180, MIN_PULSE_WIDTH, MAX_PULSE_WIDTH); }
const int rollParkUs = servoPulse(rollCenter);
float positionUs = rollParkUs, stepUs = 0;
int targetUs = rollParkUs;
unsigned long lastCommand, lastTick;
char line[16];
byte used;
bool discard;
bool commanded;
int elbowAdc=-1, elbowDegrees=yawCenter;
constexpr int elbowCenter=463;
bool elbowReady=false;

void updateElbow(unsigned long now, bool enabled) {
  static float pos=servoPulse(yawCenter), velocity=0, filtered=elbowCenter;
  static int history[5]={elbowCenter,elbowCenter,elbowCenter,elbowCenter,elbowCenter}, accepted=elbowCenter, target=servoPulse(yawCenter);
  static byte index=0;
  static unsigned long since;
  static bool timing=false;
  if (!enabled) { velocity=0; timing=false; return; }
  analogRead(A8);
  int raw=analogRead(A8);
  elbowAdc=raw;
  if (!elbowReady) {
    if (now<1000 || abs(raw-elbowCenter)>5) { timing=false; return; }
    if (!timing) { timing=true; since=now; }
    if (now-since>=500) elbowReady=true;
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
  if (abs(raw-accepted)>=4 || raw==6 || raw==elbowCenter || raw==760) {
    accepted=raw;
    constexpr int lowerSpan=elbowCenter-6, upperSpan=760-elbowCenter;
    elbowDegrees=raw<=elbowCenter ? yawCenter+((elbowCenter-raw)*long(yawMax-yawCenter)+lowerSpan/2)/lowerSpan
            : yawMin+((760L-raw)*(yawCenter-yawMin)+upperSpan/2)/upperSpan;
    target=servoPulse(elbowDegrees);
  }
  float error=target-pos;
  float n=fmaxf(1,ceilf((sqrtf(1+8*fabsf(error)/deltaStep)-1)/2));
  float desired=copysignf(fabsf(error)/n+deltaStep*(n-1)/2,error);
  velocity+=constrain(desired-velocity,-deltaStep,deltaStep);
  pos=constrain(pos+velocity,servoPulse(yawMin),servoPulse(yawMax));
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
    if (deg<rollMin || deg>rollMax) return;
    targetUs=servoPulse(deg); lastCommand=millis();
    commanded=true;
    analogRead(A4);
    Serial.print(F("A4 ")); Serial.write(line+1,8); Serial.print(' '); Serial.print(analogRead(A4));
    Serial.print(F(" A8 ")); Serial.print(elbowAdc); Serial.print(' '); Serial.print(int(elbowReady));
    Serial.print(' '); Serial.print(elbowDegrees); Serial.print(' '); Serial.println(elbow.readMicroseconds());
  }
}

void setup() {
  Serial.begin(115200);
  servo.writeMicroseconds(targetUs);
  servo.attach(35);
  elbow.attach(41);
  elbow.write(yawCenter);
  // Match the tested D39 setup: default Servo endpoints and angle units.
  elbowPitch.attach(39);
  elbowPitch.write(constrain(pitchCenter,pitchMin,pitchMax));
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
  updateElbow(now, commanded && now-lastCommand<=200);
  // Park on host shutdown or link loss while servo power remains available.
  if (!commanded || now-lastCommand>200) { commanded=false; targetUs=rollParkUs; }
  float error=targetUs-positionUs;
  float n=fmaxf(1,ceilf((sqrtf(1+8*fabsf(error)/deltaStep)-1)/2));
  float desired=copysignf(fabsf(error)/n+deltaStep*(n-1)/2,error);
  stepUs+=constrain(desired-stepUs,-deltaStep,deltaStep);
  positionUs=constrain(positionUs+stepUs,servoPulse(rollMin),servoPulse(rollMax));
  servo.writeMicroseconds(lroundf(positionUs));
}