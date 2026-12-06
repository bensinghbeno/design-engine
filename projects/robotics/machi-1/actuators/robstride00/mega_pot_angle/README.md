# Mega A1 → RS00 bench control

The Mega samples the potentiometer; a foreground Python process talks to the Mega over USB serial and to the existing Robstride CAN Adapter Module over a **second** USB port. No web server, Wi-Fi or CAN shield is needed. Do not connect A1 or the Mega serial pins to CANH/CANL or motor power.

With power disconnected, wire a linear 10 kΩ pot's outer pins to Mega **5V** and **GND** and its wiper to **A1**. Swap the outer pins to reverse knob direction. The Arduino uses its default 5 V ADC reference. A floating wiper can yield valid-looking samples; this is not a safety-rated control.

From the machi-1 root, identify the Mega with `arduino-cli board list`. Substitute the actual ports below; close Arduino Serial Monitor, MotorStudio and other serial clients. Install pyserial from the parent requirements if needed.

```bash
arduino-cli compile --fqbn arduino:avr:mega actuators/robstride00/mega_pot_angle
arduino-cli upload --fqbn arduino:avr:mega -p /dev/ttyACM0 actuators/robstride00/mega_pot_angle
python3 actuators/robstride00/mega_pot_angle/bridge.py --pot-port /dev/ttyACM0
```

Preview opens **only the Mega**. The calibrated knob center is A1 **560 ±15**: readings **545–575 inclusive** give 0° offset and qualify as centered for arming. Exit preview with Ctrl+C, leaving the knob centered. With the RS00 secured and unloaded, full travel clear, and hardware cutoff in reach:

```bash
python3 actuators/robstride00/mega_pot_angle/bridge.py --pot-port /dev/ttyACM0 --motor-port /dev/ttyUSB0 --motor-id 127 --confirm-unloaded-rs00
```

Default knob travel is **0–270°**, relative to the bench orientation at startup, not absolute encoder zero. A1 = 0 requests −135° from startup; the center band requests the startup position (135° on the knob scale); A1 = 1023 requests +135°. Ensure clearance on both sides before arming. `--span-deg 15` restores the previous 30° total sweep.

`--speed-rpm` sets the tracking speed cap from 0 to 20 RPM (default about 1.91 RPM). For example, use `--speed-rpm 4`. With live tracking selected, 0 requests a confirmed Stop and exits without enabling. Current limit remains 0.5 A and acceleration 0.5 rad/s². Actual speed may be below the cap on short moves as the controller slows near the target. Within 1° it requests zero speed but stays enabled to track further changes.

Ctrl+C, missing or invalid samples, loss of motor feedback, or a limit trip ends tracking and attempts Stop. Stop releases torque. If Stop isn't confirmed, use the hardware cutoff. Restart intentionally with the knob centered; there is no automatic re-arm.