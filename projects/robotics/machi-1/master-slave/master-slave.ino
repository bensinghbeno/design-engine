#include <Servo.h>
#include <ctype.h>

// Override each predicate with one compiler argument, e.g.
// '-DBLOCK_D35(x)=((x>=60&&x<=65)||(x>=90&&x<=92))'. Units: target degrees.
#ifndef BLOCK_D35
#define BLOCK_D35(x) false
#endif
#ifndef BLOCK_D36
#define BLOCK_D36(x) false
#endif
#ifndef BLOCK_D38
#define BLOCK_D38(x) false
#endif
#ifndef BLOCK_D39
#define BLOCK_D39(x) false
#endif
#ifndef BLOCK_D40
#define BLOCK_D40(x) false
#endif
#ifndef BLOCK_D41
#define BLOCK_D41(x) false
#endif
#ifndef BLOCK_D43
#define BLOCK_D43(x) false
#endif
bool blocked(int pin,int x) {
  switch(pin) {
    case 35: return BLOCK_D35(x); case 36: return BLOCK_D36(x);
    case 38: return BLOCK_D38(x); case 39: return BLOCK_D39(x);
    case 40: return BLOCK_D40(x); case 41: return BLOCK_D41(x);
    case 43: return BLOCK_D43(x); default: return true;
  }
}
void suppress(Servo &s,byte pin) {
  if (s.attached()) { s.detach(); digitalWrite(pin,LOW); }
}
void outputPWM(Servo &s,byte pin,int target,int pulse) {
  if (blocked(pin,target)) return; // Hold the last pulse, or stay detached if not armed.
  if (!s.attached()) {
    s.writeMicroseconds(pulse);
    if (pin==36 || pin==39) s.attach(pin,500,2500); else s.attach(pin);
  }
  s.writeMicroseconds(pulse);
}

#ifdef UDP_INPUT
const byte inputPins[]={A0,A4,A8,A12,A1,A5}; // Uno A0..A5 in joint order
int netAdc[6]; byte netSwitch=HIGH;
unsigned long netTime; bool netValid=false, netFault=false;
constexpr unsigned long inputTimeoutMs=3000;
int mappedAdc(byte pin) {
  for (byte i=0;i<6;i++) if (pin==inputPins[i]) return netAdc[i];
  return -1;
}
#define analogRead(pin) mappedAdc(pin)
#define digitalRead(pin) netSwitch
#endif

// Shoulder pitch (A0) uses the host-controlled RobStride, not a PWM servo.
Servo shoulderRoll; // D35
Servo elbowPitch;   // D39
Servo elbowYaw;     // D41
Servo elbowRoll;    // D36, 270-degree scale
#ifndef NEUTRAL_D35
#define NEUTRAL_D35 80
#define NEUTRAL_D39 120
#define NEUTRAL_D41 26
#define NEUTRAL_D36 135
#define NEUTRAL_D43 90
#endif
constexpr int elbowRollNeutral=NEUTRAL_D36;
#ifndef NEUTRAL_D38
#define NEUTRAL_D38 140
#endif
constexpr byte gripperPin=38;
#ifndef NEUTRAL_D40
#define NEUTRAL_D40 40
#endif
constexpr byte rightGripperPin=40;
Servo rightGripper;
int rightGripperNeutral=NEUTRAL_D40;
Servo gripper;
constexpr byte gripperSwitchPin=8;
int gripperNeutral=NEUTRAL_D38;
int gripperTarget() { return digitalRead(gripperSwitchPin)==LOW ? 114 : gripperNeutral; }
int rightGripperTarget() { return digitalRead(gripperSwitchPin)==LOW ? 68 : rightGripperNeutral; }
Servo wristPitch;   // D43, positional servo
constexpr byte wristPitchPin=43;
constexpr int shoulderRollMin=50, shoulderRollMax=100; // D35
constexpr int elbowPitchMin=0, elbowPitchMax=270; // D39, 270-degree scale
constexpr int elbowYawMin=0, elbowYawMax=180; // D41 standard servo command range
constexpr int neutralBuffer=20; // Inclusive ADC counts either side of each pot center.
constexpr int yawSweepMin=248, yawSweepMax=616, yawBuffer=neutralBuffer;
constexpr int wristAdcMin=180, wristAdcMax=780;
int wristPotCenter=-1;
// Servo and pot centers are configured together in calibration.json.
constexpr int shoulderRollCenter=NEUTRAL_D35;
constexpr int elbowPitchCenter=NEUTRAL_D39;
constexpr int elbowYawCenter=NEUTRAL_D41;
constexpr int wristStartDegrees=NEUTRAL_D43;
int wristSample=-1, wristGoal=-1;

void updateWristPitch(unsigned long now, bool enabled) {
  static int angle=wristStartDegrees;
  static bool ready=false, timing=false;
  static unsigned long since=0;
  if (!enabled) { ready=timing=false; return; }
  analogRead(A5);
  constexpr int wristPickupBuffer=40;
  int raw=analogRead(A5), low=wristPotCenter-wristPickupBuffer, high=wristPotCenter+wristPickupBuffer;
  wristSample=raw;
  if (!ready) {
    if (raw<low || raw>high) { timing=false; return; }
    if (!timing) { timing=true; since=now; }
    if (now-since<500) return;
    ready=true;
  }
  raw=constrain(raw,wristAdcMin,wristAdcMax);
  // Keep the GUI pose throughout the accepted pickup window, not just at boot.
  int target=raw<low ? map(raw,wristAdcMin,low,0,wristStartDegrees)
           : raw>high ? map(raw,high,wristAdcMax,wristStartDegrees,180)
                      : wristStartDegrees;
  angle+=constrain(target-angle,-1,1);
  wristGoal=target;
  outputPWM(wristPitch,wristPitchPin,target,servoPulse(angle));
}

int pitchPulse(int deg) { return 500 + (deg * 2000L + 135) / 270; }
constexpr float deltaStep = 100.0f * 2000 / (1.5f * PI) * .020f * .020f;
// Match the standalone calibration: default attach() and Servo.write(0..180).
int servoPulse(int deg) { return map(deg, 0, 180, MIN_PULSE_WIDTH, MAX_PULSE_WIDTH); }
const int rollParkUs = servoPulse(shoulderRollCenter);
float positionUs = rollParkUs, stepUs = 0;
int targetUs = rollParkUs;
int shoulderTarget=shoulderRollCenter;
bool leftSelected=false,rightSelected=false;
unsigned long lastCommand, lastTick;
char line[32];
byte used;
bool discard;
bool commanded;
int elbowAdc=-1, elbowDegrees=elbowPitchCenter;
int elbowCenter, yawPotCenter, elbowRollPotCenter=-1; // Loaded by host from calibration.json.
constexpr int elbowBuffer=neutralBuffer;
constexpr int pickupBuffer=neutralBuffer;
bool calibrated=false;
byte servoMask=0;
bool limited=false;
void attachSelected(byte mask) {
  leftSelected=rightSelected=true;
  int left=gripperTarget(), right=rightGripperTarget();
  outputPWM(gripper,gripperPin,left,servoPulse(left));
  outputPWM(rightGripper,rightGripperPin,right,servoPulse(right));
  servoMask=mask;
  if (mask&1) outputPWM(shoulderRoll,35,shoulderTarget,targetUs);
  if (mask&2) outputPWM(elbowPitch,39,elbowPitchCenter,pitchPulse(elbowPitchCenter));
  if (mask&4) outputPWM(elbowYaw,41,elbowYawCenter,servoPulse(elbowYawCenter));
  if (mask&8) outputPWM(elbowRoll,36,elbowRollNeutral,pitchPulse(elbowRollNeutral));
  if (!limited || (mask&16)) outputPWM(wristPitch,wristPitchPin,wristStartDegrees,servoPulse(wristStartDegrees));
}
bool elbowReady=false;

int yawAdc=-1, yawDegrees=elbowYawCenter;
bool yawReady=false;
int rollAdc=-1, rollTarget=elbowRollNeutral, rollCommand=elbowRollNeutral;
bool rollPicked=false;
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
    rollAdc=raw;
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
      if (raw<low) target=map(raw,0,low,260,elbowRollNeutral);
      if (raw>high) target=map(raw,high,1023,elbowRollNeutral,10);
    }
  }
  angle+=constrain(target-angle,-1,1);
  rollPicked=ready; rollTarget=target; rollCommand=angle;
  outputPWM(elbowRoll,36,target,pitchPulse(angle));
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
  int direct=raw<low ? map(raw,yawSweepMin,low,elbowYawMax,elbowYawCenter)
           : raw>high ? map(raw,high,yawSweepMax,elbowYawCenter,elbowYawMin) : elbowYawCenter;
  // Pot control only: reduce both travel and the original 1 degree/20 ms slew.
  constexpr int yawReduction=2;
  yawDegrees=elbowYawCenter+(direct-elbowYawCenter)/yawReduction;
  if (blocked(41,yawDegrees)) return;
  static unsigned long lastStep=0;
  if (commandedDeg!=yawDegrees && now-lastStep>=20UL*yawReduction) {
    commandedDeg+=constrain(yawDegrees-commandedDeg,-1,1);
    lastStep=now;
  }
  outputPWM(elbowYaw,41,yawDegrees,servoPulse(commandedDeg));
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
  constexpr int sweepMin=600, sweepMax=1000;
  static int reachMin=elbowPitchMin, reachMax=elbowPitchMax;
  static bool reachChecked=false;
  if (!reachChecked) {
    while (reachMin<=reachMax && blocked(39,reachMin)) ++reachMin;
    while (reachMax>=reachMin && blocked(39,reachMax)) --reachMax;
    reachChecked=true;
  }
  if (reachMin>reachMax) return;
  history[index]=constrain(raw,sweepMin,sweepMax);
  index=(index+1)%5;
  int sorted[5];
  for (byte i=0;i<5;i++) {
    byte j=i;
    while (j && sorted[j-1]>history[i]) { sorted[j]=sorted[j-1]; --j; }
    sorted[j]=history[i];
  }
  filtered+=.25f*(sorted[2]-filtered);
  raw=constrain(lroundf(filtered),sweepMin,sweepMax);
  if (abs(raw-accepted)>=4 || raw==sweepMin || raw==elbowCenter || raw==sweepMax) {
    accepted=raw;
    int goal=map(raw,sweepMin,sweepMax,reachMax,reachMin);
    if (!blocked(39,goal)) { elbowDegrees=goal; target=pitchPulse(goal); }
  }
  float error=target-pos;
  float n=fmaxf(1,ceilf((sqrtf(1+8*fabsf(error)/deltaStep)-1)/2));
  float desired=copysignf(fabsf(error)/n+deltaStep*(n-1)/2,error);
  velocity+=constrain(desired-velocity,-deltaStep,deltaStep);
  velocity=constrain(velocity,-6.f,6.f); // D39: <=300 us/sec (~40 deg/sec) at 20 ms/tick.
  pos=constrain(pos+velocity,pitchPulse(elbowPitchMin),pitchPulse(elbowPitchMax));
  outputPWM(elbowPitch,39,elbowDegrees,lroundf(pos));
}

bool previewActive=false;
unsigned long previewTime;
Servo *const previewAxes[]={&shoulderRoll,&elbowPitch,&elbowYaw,&elbowRoll,&wristPitch,&gripper,&rightGripper};
int previewGoal[7]={};
byte previewRamp(bool advance) {
  byte mask=0;
  for (byte i=0;i<7;++i) {
    Servo &axis=*previewAxes[i];
    if (!previewGoal[i] || !axis.attached()) continue;
    int pulse=axis.readMicroseconds(), delta=previewGoal[i]-pulse;
    if (!delta) continue;
    mask |= 1<<i;
    if (advance) axis.writeMicroseconds(pulse+constrain(delta,-3,3));
  }
  return mask;
}
void releasePreview() {
  if (!previewActive) return;
  Servo *axes[]={&shoulderRoll,&elbowPitch,&elbowYaw,&elbowRoll,&wristPitch,&gripper,&rightGripper};
  const byte pins[]={35,39,41,36,43,38,40};
  for (byte i=0;i<sizeof(pins);++i) { previewGoal[i]=0; suppress(*axes[i],pins[i]); }
  leftSelected=rightSelected=false;
  previewActive=false;
}

void request() {
#ifdef UDP_INPUT
  if (netFault) return;
  if (calibrated && millis()-netTime>=inputTimeoutMs) { netFault=true; return; }
  if (used==26 && line[0]=='U') {
    int values[6]={};
    for (byte i=0;i<24;i++) {
      char c=line[i+1]; if (!isdigit(c)) return;
      values[i/4]=values[i/4]*10+c-'0';
    }
    for (int v:values) if (v>1023) return;
    if (line[25]!='0' && line[25]!='1') return;
    memcpy(netAdc,values,sizeof(values)); netSwitch=line[25]-'0';
    netTime=millis(); netValid=true; Serial.println('U'); return;
  }
  if (!netValid || millis()-netTime>=inputTimeoutMs) return;
  if (line[0]=='C' && (used<10 || netSwitch==LOW)) return;
#endif
  if (!calibrated && used==1 && line[0]=='P' && !previewActive) {
    if (blocked(35,shoulderRollCenter)||blocked(39,elbowPitchCenter)||blocked(41,elbowYawCenter)||
      blocked(36,elbowRollNeutral)||blocked(43,wristStartDegrees)||blocked(38,gripperTarget())||
      blocked(40,rightGripperTarget())) return;
    attachSelected(31); previewActive=true;
    previewTime=millis(); Serial.println('P'); return;
  }
  if (!calibrated && used==1 && line[0]=='V') { Serial.println(F("PREVIEW1")); return; }
  if (!calibrated && used==1 && line[0]=='Q') { Serial.println(F("EXACTJ1")); return; }
  if (!calibrated && used==1 && line[0]=='X') { releasePreview(); return; }
  if (!calibrated && used==1 && line[0]=='H' && previewActive) {
    previewTime=millis(); Serial.print('H');
    byte moving=previewRamp(false);
    if (moving) { Serial.print(' '); Serial.print(moving); }
    Serial.println(); return;
  }
  if (!calibrated && used==6 && line[0]=='J') {
    for (byte i=1;i<6;i++) if (!isdigit(line[i])) return;
    int pin=(line[1]-'0')*10+line[2]-'0';
    int deg=(line[3]-'0')*100+(line[4]-'0')*10+line[5]-'0';
    Servo *s=nullptr; int lo=MIN_PULSE_WIDTH, hi=MAX_PULSE_WIDTH, scale=180;
    if (pin==35 && deg>=shoulderRollMin && deg<=shoulderRollMax) s=&shoulderRoll;
    if (pin==41 && deg>=elbowYawMin && deg<=elbowYawMax) s=&elbowYaw;
    if (pin==39 && deg>=elbowPitchMin && deg<=elbowPitchMax) s=&elbowPitch;
    if (pin==36 && deg>=10 && deg<=260) s=&elbowRoll;
    if (pin==wristPitchPin && deg<=180) s=&wristPitch;
    if (pin==gripperPin && deg<=180) s=&gripper;
    if (pin==rightGripperPin && deg<=180) s=&rightGripper;
    if (!s) return;
    if (blocked(pin,deg)) return;
    if (pin==39 || pin==36) { lo=500; hi=2500; scale=270; }
    // J holds this pulse until release/watchdog; the switch must not rewrite it.
    if (s==&gripper) leftSelected=false;
    if (s==&rightGripper) rightSelected=false;
    int goal=map(deg,0,scale,lo,hi);
    if (!s->attached()) outputPWM(*s,pin,deg,goal); // No measured starting pose after release.
    for (byte i=0;i<7;++i) if (previewAxes[i]==s) previewGoal[i]=goal;
    previewActive=true; // Keep earlier joints holding when another joint is adjusted.
    previewTime=millis(); Serial.write(line,used); Serial.println(); return;
  }
  if (previewActive && line[0]!='S' && line[0]!='G') return; // Allow read-only dashboard telemetry.
  if ((line[0]=='K' || line[0]=='W') && used==5 && !calibrated) {
    int center=0;
    for (byte i=1;i<5;i++) {
      if (!isdigit(line[i])) return;
      center=center*10+line[i]-'0';
    }
    if (center<=neutralBuffer || center>=1023-neutralBuffer) return;
    if (line[0]=='W' && (center<=wristAdcMin || center>=wristAdcMax)) return;
    if (line[0]=='K') elbowRollPotCenter=center; else wristPotCenter=center;
    Serial.write(line,used); Serial.println(); return;
  }
  if (used < 9) return;
  if (line[0]=='N' && used==9 && !calibrated) {
    Serial.write(line,9);
    const byte pins[]={A4,A8,A12,A1,A0};
    for (byte pin:pins) { analogRead(pin); Serial.print(' '); Serial.print(analogRead(pin)); }
    Serial.print(' '); Serial.print(elbowRollPotCenter);
    analogRead(A5); Serial.print(' '); Serial.println(analogRead(A5)); return;
  }
  if (line[0]=='C' && (used==9 || ((used==10 || (used==11 && line[10]=='G')) && isxdigit(line[9]))) && !calibrated && elbowRollPotCenter>=0 && wristPotCenter>=0) {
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
    if (used==11) mask|=16;
    attachSelected(mask); lastCommand=millis();
    Serial.write(line,used); Serial.println(); return;
  }
  for (byte i=1; i<=8; ++i) if (!isxdigit(line[i])) return;
  if (line[0]=='S' && used==9) {
    Serial.write(line,9);
    const byte pins[]={A0,A1,A4,A8,A12,A5};
    for (byte pin : pins) {
      analogRead(pin);
      Serial.print(' '); Serial.print(analogRead(pin));
    }
    Serial.print(' '); Serial.print(shoulderRoll.read());
    Serial.print(' '); Serial.print(((elbowPitch.readMicroseconds()-500)*270L+1000)/2000);
    Serial.print(' '); Serial.println(elbowYaw.read());
    return;
  }
  if (line[0]=='G' && used==9) {
    Serial.print(F("D8,")); Serial.println(digitalRead(8));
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
    shoulderTarget=deg; targetUs=servoPulse(deg); lastCommand=millis();
    commanded=true;
    analogRead(A4);
    Serial.print(F("A4 ")); Serial.write(line+1,8); Serial.print(' '); Serial.print(analogRead(A4));
    Serial.print(F(" A8 ")); Serial.print(elbowAdc); Serial.print(' '); Serial.print(int(elbowReady));
    Serial.print(' '); Serial.print(elbowDegrees); Serial.print(' '); Serial.print(elbowPitch.readMicroseconds());
    Serial.print(F(" A12 ")); Serial.print(yawAdc); Serial.print(' '); Serial.print(int(yawReady));
    Serial.print(' '); Serial.print(yawDegrees);
    Serial.print(F(" A1 ")); Serial.print(rollAdc); Serial.print(' '); Serial.print(int(rollPicked));
    Serial.print(' '); Serial.print(rollTarget); Serial.print(' '); Serial.print(rollCommand);
    Serial.print(F(" A5 ")); Serial.print(wristSample); Serial.print(' '); Serial.print(wristGoal);
    Serial.print(' '); Serial.println(wristPitch.attached() ? wristPitch.readMicroseconds() : -1);
  }
}

void setup() {
  pinMode(gripperSwitchPin, INPUT_PULLUP);  // Switch shorts D8 to GND when pressed.
  Serial.begin(115200);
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
#ifdef UDP_INPUT
  if (calibrated && now-netTime>=inputTimeoutMs) netFault=true;
  if (netFault) return; // Hold last PWM outputs until reset; never resume automatically.
#endif
  if (previewActive && now-previewTime>750) releasePreview();
  if (now-lastTick<20) return;
  lastTick=now;
  if (!calibrated && previewActive) previewRamp(true);
  if (leftSelected) { int d=gripperTarget(); outputPWM(gripper,38,d,servoPulse(d)); }
  if (rightSelected) { int d=rightGripperTarget(); outputPWM(rightGripper,40,d,servoPulse(d)); }
  if (!calibrated) return;
  if (limited && now-lastCommand>200) {
#ifdef UDP_INPUT
    netFault=true; return; // Hold PWM; require reset rather than detaching a loaded arm.
#else
    if (shoulderRoll.attached()) shoulderRoll.detach();
    if (elbowPitch.attached()) elbowPitch.detach();
    if (elbowYaw.attached()) elbowYaw.detach();
    if (elbowRoll.attached()) elbowRoll.detach();
    if (wristPitch.attached()) wristPitch.detach();
    if (gripper.attached()) gripper.detach();
    if (rightGripper.attached()) rightGripper.detach();
    servoMask=0; // Latched off until board reset.
    leftSelected=rightSelected=false;
  #endif
  }
  if (!limited || (servoMask&16)) updateWristPitch(now, commanded && now-lastCommand<=200);
  if (servoMask&2) updateElbow(now, commanded && now-lastCommand<=200);
  if (servoMask&4) updateYaw(now, commanded && now-lastCommand<=200);
  if (servoMask&8) updateElbowRoll(now, commanded && now-lastCommand<=200);
  if (!(servoMask&1)) return;
  // Park on host shutdown or link loss while servo power remains available.
  if (!commanded || now-lastCommand>200) { commanded=false; shoulderTarget=shoulderRollCenter; targetUs=rollParkUs; }
  float error=targetUs-positionUs;
  float n=fmaxf(1,ceilf((sqrtf(1+8*fabsf(error)/deltaStep)-1)/2));
  float desired=copysignf(fabsf(error)/n+deltaStep*(n-1)/2,error);
  stepUs+=constrain(desired-stepUs,-deltaStep,deltaStep);
  positionUs=constrain(positionUs+stepUs,servoPulse(shoulderRollMin),servoPulse(shoulderRollMax));
  outputPWM(shoulderRoll,35,shoulderTarget,lroundf(positionUs));
}