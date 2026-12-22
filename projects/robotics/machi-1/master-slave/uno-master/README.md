# Uno master: standalone pot test

Use a classic Arduino Uno (ATmega328P). No Mega, motor power, GUI, or CAN adapter is needed. With power off, connect each pot's outer terminals to Uno 5 V and GND and its wiper to the input below. Disconnect the pot harness from the Mega first.

| Uno input | Joint | Previous Mega input |
|---|---|---|
| A0 | Shoulder pitch | A0 |
| A1 | Shoulder roll | A4 |
| A2 | Elbow pitch | A8 |
| A3 | Elbow yaw | A12 |
| A4 | Elbow roll | A1 |
| A5 | Wrist pitch | A5 |
| D2 | Gripper switch | D8 |

Move the gripper switch from Mega D8 to Uno **digital D2** (not analog A2), with its other contact on Uno GND. Each monitor line should end in `D2=1` when released and `D2=0` when pressed; the sketch enables the internal pull-up.

From the repository root, identify the Uno with `arduino-cli board list` before and after plugging it in. Do not select the Mega or CAN adapter. Substitute the verified Uno port for `UNO_PORT` below.

```sh
arduino-cli compile --fqbn arduino:avr:uno master-slave/uno-master
arduino-cli upload --fqbn arduino:avr:uno --port UNO_PORT master-slave/uno-master
arduino-cli monitor --port UNO_PORT --config baudrate=115200
```

The monitor should show a fresh line about ten times per second, with A0 through A5 labeled in order. With all pots connected, turn each individually: only the corresponding reading should change substantially, and it should settle when released. Values are raw 10-bit counts (0–1023); installed pots need not reach either endpoint or center at 512. Unconnected inputs float, so ignore those readings when testing one pot at a time.