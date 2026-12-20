#include <Servo.h>
#include <ctype.h>

// Shoulder pitch (A0) uses the host-controlled RobStride, not a PWM servo.
Servo shoulderRoll; // D35
Servo elbowPitch;   // D39
Servo elbowYaw;     // D41
Servo elbowRoll;    // D36, 270-degree scale
constexpr int elbowRollNeutral=135;
constexpr int elbowRollTravel=125; // D36: 135 degrees +/- 125 = 10..260 degrees.
Servo gripper;      // D43, positional SG90
constexpr byte gripperPin=43;
constexpr int shoulderRollMin=50, shoulderRollMax=100; // D35
constexpr int elbowPitchMin=59, elbowPitchMax=161; // D39, 270-degree scale
constexpr int elbowYawMin=0, elbowYawMax=60; // D41
constexpr int neutralBuffer=20; // Inclusive ADC counts either side of each pot center.
constexpr int yawSweepMin=248, yawSweepMax=616, yawBuffer=neutralBuffer;
constexpr int gripperPressedDegrees=135;
constexpr byte gripperButtonPin=34; // Normally open switch to GND.
constexpr unsigned long gripperStepMs=7; // One degree per step in either direction.
// Servo neutral positions (degrees). Potentiometer ADC centers are in pot-centers.json.
constexpr int shoulderRollCenter=80;  // D35; keep master.py ROLL_NEUTRAL_DEG in sync.
constexpr int elbowPitchCenter=120;   // D39, 270-degree scale
constexpr int elbowYawCenter=26;      // D41
constexpr int gripperStartDegrees=60; // D43, button released

void updateGripper(unsigned long now) {
  static int angle=gripperStartDegrees;
  static unsigned long lastStep=0;
  int target=digitalRead(gripperButtonPin)==LOW ? gripperPressedDegrees : gripperStartDegrees;
  if (angle==target || now-lastStep<gripperStepMs) return;
  lastStep=now;
  angle+=(angle<target ? 1 : -1);
  gripper.write(angle);
}

int pitchPulse(int deg) { return 500 + (deg * 2000L + 135) / 270; }
constexpr float deltaStep = 100.0f * 2000 / (1.5f * PI) * .020f * .020f;
// Match the standalone calibration: default attach() and Servo.write(0..180).
int servoPulse(int deg) { return map(deg, 0, 180, MIN_PULSE_WIDTH, MAX_PULSE_WIDTH); }
const int rollParkUs = servoPulse(shoulderRollCenter);
float positionUs = rollParkUs, stepUs = 0;
int targetUs = rollParkUs;
unsigned long lastCommand, lastTick;
char line[16];
byte used;
bool discard;
bool commanded;
int elbowAdc=-1, elbowDegrees=elbowPitchCenter;
int elbowCenter, yawPotCenter, elbowRollPotCenter=-1; // Loaded by host from pot-centers.json.
constexpr int elbowBuffer=neutralBuffer;
constexpr int pickupBuffer=neutralBuffer;
bool calibrated=false;
byte servoMask=0;
bool limited=false;
void attachSelected(byte mask) {
  servoMask=mask;
  if (mask&1) { shoulderRoll.writeMicroseconds(targetUs); shoulderRoll.attach(35); }
  if (mask&2) { elbowPitch.writeMicroseconds(pitchPulse(elbowPitchCenter)); elbowPitch.attach(39,500,2500); }
  if (mask&4) { elbowYaw.write(elbowYawCenter); elbowYaw.attach(41); }
  if (mask&8) { elbowRoll.writeMicroseconds(pitchPulse(elbowRollNeutral)); elbowRoll.attach(36,500,2500); }
  if (!limited || (mask&16)) { gripper.writeMicroseconds(map(gripperStartDegrees,0,180,1000,2000)); gripper.attach(gripperPin,1000,2000); gripper.write(gripperStartDegrees); }
}
bool elbowReady=false;

int yawAdc=-1, yawDegrees=elbowYawCenter;
bool yawReady=false;
void updateElbowRoll(unsigned long now, bool enabled) {
  static int angle=elbowRollNeutral, samples[3];
  static byte index=0;
  static unsigned long since=0;
  static bool ready=false, timing=false;
  int target=elbowRollNeutral;
  if (!enabled) { ready=false; timing=false; }
  else {
    analogRead(A1); // Discard the first conversion after switching channels.
    int raw=analogRead(A1);
    samples[index]=raw; index=(index+1)%3;
    if (!ready) {
      if (abs(raw-elbowRollPotCenter)>pickupBuffer || angle!=elbowRollNeutral) timing=false;
      else if (!timing) { since=now; timing=true; }
      else if (now-since>=500) ready=true;
    }
    if (ready) {
      // Median of three rejects isolated A1 spikes; deadband keeps neutral steady.
      raw=max(min(samples[0],samples[1]),min(max(samples[0],samples[1]),samples[2]));
      const int low=elbowRollPotCenter-neutralBuffer, high=elbowRollPotCenter+neutralBuffer;
      if (raw<low) target=map(raw,0,low,elbowRollNeutral+elbowRollTravel,elbowRollNeutral);
      if (raw>high) target=map(raw,high,1023,elbowRollNeutral,elbowRollNeutral-elbowRollTravel);
    }
  }
  angle+=constrain(target-angle,-1,1);
  elbowRoll.writeMicroseconds(pitchPulse(angle));
}

void updateYaw(unsigned long now, bool enabled) {
  const int low=yawPotCenter-yawBuffer, high=yawPotCenter+yawBuffer;
  static unsigned long since;
  static bool timing=false;
  static int commandedDeg=elbowYawCenter;
  if (!enabled) { timing=false; yawReady=false; return; }
  analogRead(A12); // Discard first conversion after switching channels.
  yawAdc=analogRead(A12);
  if (!yawReady) {
    if (now<1000 || abs(yawAdc-yawPotCenter)>pickupBuffer) { timing=false; return; }
    if (!timing) { timing=true; since=now; }
    if (now-since<500) return;
    yawReady=true;
  }
  int raw=constrain(yawAdc,yawSweepMin,yawSweepMax);
  yawDegrees=raw<low ? map(raw,yawSweepMin,low,elbowYawMax,elbowYawCenter)
           : raw>high ? map(raw,high,yawSweepMax,elbowYawCenter,elbowYawMin) : elbowYawCenter;
  commandedDeg+=constrain(yawDegrees-commandedDeg,-1,1); // At most one degree per tick.
  elbowYaw.write(commandedDeg);
}

void updateElbow(unsigned long now, bool enabled) {
  if (!calibrated) return;
  static float pos=pitchPulse(elbowPitchCenter), velocity=0, filtered=elbowCenter;
  static int history[5]={elbowCenter,elbowCenter,elbowCenter,elbowCenter,elbowCenter}, accepted=elbowCenter, target=pitchPulse(elbowPitchCenter);
  static byte index=0;
  static unsigned long since;
  static bool timing=false;
  if (!enabled) { velocity=0; timing=false; return; }
  analogRead(A8);
  int raw=analogRead(A8);
  elbowAdc=raw;
  if (!elbowReady) {
    if (now<1000 || abs(raw-elbowCenter)>pickupBuffer) { timing=false; return; }
    if (!timing) { timing=true; since=now; }
    if (now-since>=500) elbowReady=true;
    return;
  }
  constexpr int sweepMin=459, sweepMax=991; // Measured A8 travel.
  history[index]=constrain(raw,sweepMin,sweepMax);
  index=(index+1)%5;
  int sorted[5];
  for (byte i=0;i<5;i++) {
    byte j=i;
    while (j && sorted[j-1]>history[i]) { sorted[j]=sorted[j-1]; --j; }
    sorted[j]=history[i];
  }
  filtered+=.25f*(sorted[2]-filtered);
  raw=lroundf(filtered);
  if (abs(raw-elbowCenter)<=elbowBuffer) raw=elbowCenter;
  if (abs(raw-accepted)>=4 || raw==sweepMin || raw==elbowCenter || raw==sweepMax) {
    accepted=raw;
    const int low=elbowCenter-elbowBuffer, high=elbowCenter+elbowBuffer;
        elbowDegrees=raw<low ? map(raw,sweepMin,low,elbowPitchMax,elbowPitchCenter)
          : raw>high ? map(raw,high,sweepMax,elbowPitchCenter,elbowPitchMin) : elbowPitchCenter;
    target=pitchPulse(elbowDegrees);
  }
  float error=target-pos;
  float n=fmaxf(1,ceilf((sqrtf(1+8*fabsf(error)/deltaStep)-1)/2));
  float desired=copysignf(fabsf(error)/n+deltaStep*(n-1)/2,error);
  velocity+=constrain(desired-velocity,-deltaStep,deltaStep);
  pos=constrain(pos+velocity,pitchPulse(elbowPitchMin),pitchPulse(elbowPitchMax));
  elbowPitch.writeMicroseconds(lroundf(pos));
}

void request() {
  if (line[0]=='K' && used==5 && !calibrated) {
    int center=0;
    for (byte i=1;i<5;i++) {
      if (!isdigit(line[i])) return;
      center=center*10+line[i]-'0';
    }
    if (center<=neutralBuffer || center>=1023-neutralBuffer) return;
    elbowRollPotCenter=center;
    Serial.write(line,used); Serial.println(); return;
  }
  if (used < 9) return;
  if (line[0]=='N' && used==9 && !calibrated) {
    Serial.write(line,9);
    const byte pins[]={A4,A8,A12,A1,A0};
    for (byte pin:pins) { analogRead(pin); Serial.print(' '); Serial.print(analogRead(pin)); }
    Serial.print(' '); Serial.print(elbowRollPotCenter);
    Serial.print(' '); Serial.println(digitalRead(gripperButtonPin)==HIGH ? 1 : 0); return;
  }
  if (line[0]=='C' && (used==9 || ((used==10 || (used==11 && line[10]=='G')) && isxdigit(line[9]))) && !calibrated && elbowRollPotCenter>=0) {
    int pitch=0, yaw=0;
    for (byte i=1;i<=8;i++) {
      if (!isdigit(line[i])) return;
      int &value=i<=4 ? pitch : yaw;
      value=value*10+line[i]-'0';
    }
    if (pitch<=459+elbowBuffer || pitch>=991-elbowBuffer || yaw<=yawSweepMin+yawBuffer || yaw>=yawSweepMax-yawBuffer) return;
    elbowCenter=pitch; yawPotCenter=yaw; calibrated=true;
    limited=used!=9;
    byte mask=limited ? (isdigit(line[9]) ? line[9]-'0' : tolower(line[9])-'a'+10) : 15;
    if (used==11 && digitalRead(gripperButtonPin)==HIGH) mask|=16;
    attachSelected(mask); lastCommand=millis();
    Serial.write(line,used); Serial.println(); return;
  }
  for (byte i=1; i<=8; ++i) if (!isxdigit(line[i])) return;
  if (line[0]=='S' && used==9) {
    Serial.write(line,9);
    const byte pins[]={A0,A1,A4,A8,A12};
    for (byte pin : pins) {
      analogRead(pin);
      Serial.print(' '); Serial.print(analogRead(pin));
    }
    Serial.print(' '); Serial.print(shoulderRoll.read());
    Serial.print(' '); Serial.print(((elbowPitch.readMicroseconds()-500)*270L+1000)/2000);
    Serial.print(' '); Serial.println(elbowYaw.read());
    return;
  }
  if (line[0]=='?' && used==9) {
    analogRead(A0); // shoulder pitch; discard first sample after switching channels
    unsigned total=0;
    for (byte i=0;i<8;i++) total+=analogRead(A0);
    Serial.print(F("POT ")); Serial.write(line+1,8); Serial.print(' '); Serial.println((total+4)/8);
  } else if (calibrated && line[0]=='R' && (used==12 || used==13) && line[9]==' ') {
    int deg=0;
    for (byte i=10;i<used;i++) {
      if (!isdigit(line[i])) return;
      deg=10*deg+line[i]-'0';
    }
    if (deg<shoulderRollMin || deg>shoulderRollMax) return;
    targetUs=servoPulse(deg); lastCommand=millis();
    commanded=true;
    analogRead(A4);
    Serial.print(F("A4 ")); Serial.write(line+1,8); Serial.print(' '); Serial.print(analogRead(A4));
    Serial.print(F(" A8 ")); Serial.print(elbowAdc); Serial.print(' '); Serial.print(int(elbowReady));
    Serial.print(' '); Serial.print(elbowDegrees); Serial.print(' '); Serial.print(elbowPitch.readMicroseconds());
    Serial.print(F(" A12 ")); Serial.print(yawAdc); Serial.print(' '); Serial.print(int(yawReady));
    Serial.print(' '); Serial.println(yawDegrees);
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(gripperButtonPin,INPUT_PULLUP);
  // No PWM until the host explicitly selects the session's actuators.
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
  if (!calibrated) return;
  if (limited && now-lastCommand>200) {
    if (shoulderRoll.attached()) shoulderRoll.detach();
    if (elbowPitch.attached()) elbowPitch.detach();
    if (elbowYaw.attached()) elbowYaw.detach();
    if (elbowRoll.attached()) elbowRoll.detach();
    if (gripper.attached()) gripper.detach();
    servoMask=0; // Latched off until board reset.
  }
  if (!limited || (servoMask&16)) updateGripper(now);
  if (servoMask&2) updateElbow(now, commanded && now-lastCommand<=200);
  if (servoMask&4) updateYaw(now, commanded && now-lastCommand<=200);
  if (servoMask&8) updateElbowRoll(now, commanded && now-lastCommand<=200);
  if (!(servoMask&1)) return;
  // Park on host shutdown or link loss while servo power remains available.
  if (!commanded || now-lastCommand>200) { commanded=false; targetUs=rollParkUs; }
  float error=targetUs-positionUs;
  float n=fmaxf(1,ceilf((sqrtf(1+8*fabsf(error)/deltaStep)-1)/2));
  float desired=copysignf(fabsf(error)/n+deltaStep*(n-1)/2,error);
  stepUs+=constrain(desired-stepUs,-deltaStep,deltaStep);
  positionUs=constrain(positionUs+stepUs,servoPulse(shoulderRollMin),servoPulse(shoulderRollMax));
  shoulderRoll.writeMicroseconds(lroundf(positionUs));
}