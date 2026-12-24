# Machi-1 Robotics

## Uno master → robot PC: operator commands

**Supervised motion (Ben’s PC, from the machi-1 directory):**

```bash
python3 master-slave/master.py --control
```

Install the matching checkout on the robot first. This foreground Linux mode needs a verified SSH host key and noninteractive access to anafi@192.168.0.113. Verify both boards and secure the load before starting. Keep the terminal open. The robot runs the existing limited, smooth-pitch slave with its normal current and neutral checks; the Uno sender waits for verified Mega upload, exclusive Mega open and UDP bind. READY is not an actuator-enable acknowledgment. No higher-current override is provided.

Ctrl+C or terminal EOF ends the session. The heartbeat is not a hardware watchdog. Even normal exit cannot certify a whole-arm safe stop, so every managed flashing attempt leaves a restart marker. Clean startup without a marker needs no recovery prompt.

**Restart from the master terminal:** support the load and isolate actuator power before launching; keep the PCs and USB online. Run the same control command. The robot immediately checks for controllers, uploaders, serial holders and UDP conflicts under its lock. When prompted, restore actuator power, clear the area, and authorize arming. The robot repeats its checks before replacing the restart marker. Do not remove lock or marker files or pipe answers. A live or frozen owner requires on-site attention.

The probe needs full host process/fd visibility. On a normally permission-restricted robot, an administrator must install a reviewed copy of `master-slave/recovery_probe.py` as `/usr/local/libexec/machi-recovery-probe.py` (root-owned, not writable by the control account, including parent directories) and allow **only** `/usr/bin/python3 -I /usr/local/libexec/machi-recovery-probe.py` via passwordless sudo. Never grant general Python sudo access. Without sufficient visibility or the installed probe, recovery refuses to arm. Do not run in a PID namespace or with a filtered procfs view.

Role locks serialize supervised launches. Legacy discovery is conservative: only recognized same-user commands can be interrupted, with Linux pidfd support; otherwise stop them manually. Do not launch independent manual tools during preflight. Device-holder visibility depends on Linux procfs permissions. UDP discovery is unchanged; use a trusted network with only the intended Uno sender.

**Manual alternatives (do not combine with supervised control):**

Start the sender on Ben’s PC, then choose **one** receiver on the robot PC: the GUI to inspect/calibrate inputs, or the slave for motion. Both use UDP port `45715`; close the GUI before starting the slave. The two `/dev/ttyACM0` paths refer to different boards on different PCs. Verify each device before use.

**1. Remote PC (Ben, USB Uno) — send fresh pot and switch readings:**

```bash
cd ~/dev/machi-master/servo-pot-gui && python3 -u uno_udp.py --uno-port /dev/ttyACM0 --host 192.168.0.113 --udp-port 45715
```

`--host` is the **robot PC’s** address; update it if the address changes. The sender defaults to localhost and port `45715` if these options are omitted.

**Optional: GUI on Ben’s master PC while sending to the robot.** Use this sender **instead of** the one above, then run the second command in another terminal on Ben’s desktop:

```bash
cd ~/dev/machi-master/servo-pot-gui && python3 -u uno_udp.py --uno-port /dev/ttyACM0 --host 192.168.0.113 --local-gui
```

```bash
cd ~/dev/machi-master/servo-pot-gui && python3 servo-pot-gui.py --udp-port 45715
```

Only the sender opens the Uno. The GUI shows local copies, not robot acknowledgments. Closing it does not stop the sender or robot. Calibration saves are local to Ben’s PC; manual Mega preview does not operate the remote Mega. Keep the sibling `master-slave/` directory with `pot_centers.py` and `calibration.json` when installing the GUI.

To **save on the robot instead**, keep the same sender, and launch the GUI on Ben’s desktop with `python3 servo-pot-gui.py --udp-port 45715 --slave anafi@192.168.0.113`. This needs verified SSH host keys and noninteractive SSH access from Ben to the robot. The GUI reads the robot’s current calibration. Apply stages each edited angle without moving a servo; hold the pots stationary and choose **Save pots + servos** to write the robot’s calibration. The running slave keeps its current configuration until its next startup. Angles are presets, not measured actuator positions.

**2a. Robot PC — Wi-Fi GUI:**

```bash
cd /home/anafi/dev/design-engine/projects/robotics/machi-1/servo-pot-gui && python3 -u servo-pot-gui.py --wifi
```

Wait for **CONNECTED** and check that the displayed readings follow the pots. Wi-Fi mode can also open an attached Mega for manual preview. For telemetry-only checks keep actuator power disconnected; manual preview commands can move servos.

**2b. Robot PC — motion slave (instead of GUI):**

```bash
cd /home/anafi/dev/design-engine/projects/robotics/machi-1/master-slave && python3 -u slave.py --mega-port /dev/ttyACM0 --smooth-pitch
```

The slave flashes the Mega, discovers the sender and can **arm automatically** after neutral checks. Secure the arm, clear the workspace and resolve any motor fault first. If the log says **STOP NOT CONFIRMED**, use the hardware power disconnect. Other slave options: `--bind` (default `0.0.0.0`), `--udp-port` (`45715`), `--motor-port` (`/dev/ttyUSB0`). `--smooth-pitch` is optional.

**Other GUI input modes** (run from `servo-pot-gui/`):

| Mode | Command |
| --- | --- |
| Direct USB, no sender | `python3 servo-pot-gui.py --uno-port /dev/ttyACM0` |
| Same-PC loopback sender | `python3 uno_udp.py --uno-port /dev/ttyACM0` |
| Same-PC loopback GUI (second terminal) | `python3 servo-pot-gui.py --udp-port 45715` |

Choose only one GUI input option: `--uno-port`, `--udp-port` (localhost only), or `--wifi`. Add `--mega-port DEVICE` to select a verified Mega running preview firmware.

**Advanced robot-side commands:** From `master-slave/`, `python3 master.py --help` lists the underlying bridge options: `--mega-port` (alias `--pot-port`), `--udp-bind`, `--udp-peer`, `--discover-master`, `--udp-port`, `--motor-port`, `--motor-id`, `--current`, `--accel-rad-s2`, `--smooth-pitch`, `--limited`, and the mutually exclusive `--calibrate {pots,positions}` or `--confirm-secured-load-rs00`. Despite its name, this script runs on the **robot PC**, not Ben’s Uno PC. Each launcher above also accepts `--help` without starting a control run.

## Layout

| Folder | Contents |
| --- | --- |
| `gazebo/humanoid-arm/` | ROS/Gazebo package, numbered launch scripts, arm GUI, URDF/Xacro models and tests |
| `gazebo/humanoid-arm/workspace-viewer/` | Browser kinematics and workspace viewer |
| `gazebo/humanoid-arm/motion-visualizer/` | Phone motion recording and visualization |
| `gazebo/humanoid-arm/sensor-visualizer/` | Sensor visualization |
| `gazebo/humanoid-arm/sensors/` | Sensor recordings, including local captures |
| `actuators/robstride00/` | Motor CLI, tests, wiring YAML/SVG, datasheets, drilling templates and MotorStudio launcher/tools |
| `blender/base-joint/` | Base-joint Blender model and local backup |
| `servo-arm/` | Existing servo firmware, wiring, CAD and conversion tools; unchanged |

Open `machi-1.code-workspace` in VS Code to access the simulation, actuator, Blender and servo folders together.

## Simulation and Viewers

Rig 2 launchers are available directly in this directory:

| Command | Tool |
| --- | --- |
| `bash 1-rig2-gazebo.sh` | Gazebo, initially paused |
| `bash 2-rig2-arm-gui.sh` | Four-joint GUI; run in another terminal after Gazebo spawns Rig 2 |
| `bash 3-rig2-workspace-viewer.sh` | Workspace viewer on port 8785 |
| `bash 4-rig2-motion-visualizer.sh` | Motion viewer on port 8786 |
| `bash 5-rig2-sensor-visualizer.sh` | Sensor viewer on port 8790 |
| `bash 6-rig2-screen-to-camera.sh --help` | Desktop camera utility |

These forward arguments to the [Rig 2 launchers](gazebo/humanoid-arm/rig2/README.md)
and locate their files independently of the current working directory.

From this directory:

```bash
cd gazebo/humanoid-arm
bash 3-workspace-viewer.sh
```

Other launchers in that directory: `1-launch-rig.sh` (Gazebo rig), `2-arm-gui.sh` (ROS GUI), `4-motion-visualizer.sh`, `5-sensor-visualizer.sh`, `6-base-joint.sh`, and `7-launch-rig2.sh`. Gazebo launchers require the existing ROS Noetic/Gazebo installation. Keep URDF, launch, sensor and viewer folders together: their relative references are intentional.

## RobStride

See [motor setup and CLI documentation](actuators/robstride00/README.md). Its existing commands can still be run from `gazebo/humanoid-arm`, where `robstride00` links to `../../actuators/robstride00` and the existing `.venv` is retained. The Python controller and MotorStudio must not share the serial device concurrently.

From this directory, launch MotorStudio with:

```bash
bash actuators/robstride00/launch-motorstudio.sh
```

MotorStudio downloads, local dependencies and motor logs were moved intact, not reinstalled. These local files are not necessarily tracked in Git.

## Migration Compatibility

The former `projects/3d/gazebo/URDF-Humanoid-Arm` directory is now a relative symbolic link to `projects/robotics/machi-1/gazebo/humanoid-arm`. The simulation directory also links its former Blender filenames to `../../blender/base-joint/`.

These links preserve existing terminals, saved commands and virtual-environment entry points. Python virtual environments contain absolute paths; recreate the environment at its new location before removing the old-path compatibility link. Blender files were moved byte-for-byte, without resaving or repacking any externally referenced assets. Other projects, including planetary gearboxes, were not moved.

## Offline Checks

From `gazebo/humanoid-arm`:

```bash
.venv/bin/python -m unittest discover -s robstride00 -p 'test_control.py' -v
npm --prefix workspace-viewer test
npm --prefix motion-visualizer test
/usr/bin/python3 -m unittest discover -s tests -v
```

Migration validation: all original file checksums matched; 20 motor tests, 54 workspace-viewer tests and 5 motion tests passed. The system-Python arm GUI suite passed 19 of 20 tests; its unchanged elbow-axis assertion expects Y while the URDF specifies Z. The motor-control virtual environment lacks Tkinter, so use system Python for the GUI suite. Interactive Blender/Gazebo sessions and hardware motion were not launched during migration.