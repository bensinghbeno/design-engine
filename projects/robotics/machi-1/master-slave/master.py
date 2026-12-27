"""Mega / RS00 master: A0 shoulder pitch, A4 shoulder roll, A8 elbow pitch, A12 elbow yaw."""
import argparse
import os
import sys

if __name__ == '__main__' and sys.argv[1:2] == ['--control']:
    from control_session import local_main
    sys.exit(local_main(sys.argv[2:]))
import socket
from udp_inputs import FRAME, UdpInputs
import subprocess
import csv
from contextlib import ExitStack, redirect_stdout, redirect_stderr
import traceback
from datetime import datetime, timezone
from pot_centers import CONFIG, band_flags, load_bands, load_config, stationary_centers, save
import math
from pathlib import Path
import secrets
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'actuators/robstride00/mega_pot_angle'))
import bridge
import serial

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'servo-pot-gui'))
from uno_udp import wifi_ipv4


PICKUP_BUFFER = bridge.POT_DEADBAND  # Startup only, not a shoulder-roll tracking deadband.
PREFLIGHT_BUFFERS = {'A0': bridge.POT_DEADBAND, 'A5': 40}
ROLL_MIN_DEG, ROLL_NEUTRAL_DEG, ROLL_MAX_DEG = 50, 80, 100
ROLL_HALF_SPAN_ADC = 276


def roll_angle(adc, center, neutral=ROLL_NEUTRAL_DEG):
    sweep_low, sweep_high = center - ROLL_HALF_SPAN_ADC, center + ROLL_HALF_SPAN_ADC
    adc = max(sweep_low, min(sweep_high, adc))
    span = ROLL_MAX_DEG-neutral if adc < center else neutral-ROLL_MIN_DEG
    return round(neutral + (center-adc)*span/ROLL_HALF_SPAN_ADC)


def servo_loop(port, stop, errors, centers, selected=None, neutral=ROLL_NEUTRAL_DEG):
    def waiting(pin):
        return f'waiting (hold {centers[pin]-PICKUP_BUFFER}..{centers[pin]+PICKUP_BUFFER} for 500 ms)'
    ready = False
    knob = bridge.PotFilter(centers['A4'], extra_smooth=True, min_change=1)
    target = neutral
    next_report = 0.0
    last_elbow_state = None
    last_wrist = None
    try:
        while not stop.is_set():
            start = time.monotonic()
            tag = secrets.token_hex(4).encode()
            port.write(b'R' + tag + b' ' + str(target).encode() + b'\n')
            line = port.read_until(b'\n', 144)
            fields = line.split()
            if (not line.endswith(b'\n') or len(fields) not in (12,17,21) or fields[:2] != [b'A4', tag]
                    or (len(fields)==21 and fields[17]!=b'A5')
                    or (len(fields)>=17 and (fields[12]!=b'A1' or fields[14] not in (b'0',b'1')))
                    or fields[8] != b'A12' or fields[10] not in (b'0', b'1')
                    or fields[3] != b'A8' or fields[5] not in (b'0', b'1')
                    or not fields[2].isdigit() or int(fields[2]) > 1023):
                raise RuntimeError(f'Invalid or missing A4 roll reply: {line!r}')
            adc = int(fields[2])
            elbow_adc, elbow_ready, elbow_deg, elbow_us = map(int, fields[4:8])
            yaw_adc, yaw_ready, yaw_deg = map(int, fields[9:12])
            elbow_state = 'tracking' if elbow_ready else waiting('A8')
            if len(fields)==21 and (selected is None or 'A5' in selected):
                wrist = tuple(map(int, fields[18:21]))
                if wrist != last_wrist or start >= next_report:
                    print(f'WRIST PITCH D43 t={start:.3f} A5={wrist[0]} target_deg={wrist[1]} commanded_us={wrist[2]}', flush=True)
                    last_wrist = wrist
            center = centers['A4']
            was_ready = ready
            sent_target = target
            ready |= abs(adc - center) <= PICKUP_BUFFER
            if ready:
                target = roll_angle(knob.update(adc), center, neutral)
            if start >= next_report or ready != was_ready or elbow_state != last_elbow_state:
                state = ('tracking' if ready else
                         f"waiting (move A4 to {centers['A4']-PICKUP_BUFFER}..{centers['A4']+PICKUP_BUFFER})")
                if selected is None or 'A4' in selected:
                    print(f'\nROLL A4={adc} pickup={state} sent_deg={sent_target} next_deg={target}', flush=True)
                if selected is None or 'A8' in selected:
                    print(f'ELBOW PITCH D39 A8={elbow_adc if elbow_adc != -1 else "pending"} pickup={elbow_state} '
                          f'target_deg={elbow_deg} commanded_us={elbow_us}', flush=True)
                last_elbow_state = elbow_state
                yaw_state = 'tracking' if yaw_ready else waiting('A12')
                if selected is None or 'A12' in selected:
                    print(f'ELBOW YAW D41 A12={yaw_adc} pickup={yaw_state} target_deg={yaw_deg}', flush=True)
                next_report = start + .5
                if selected is None or 'A1' in selected:
                    if len(fields)>=17:
                        raw, picked, goal, cmd = map(int, fields[13:17])
                        print(f'ELBOW ROLL D36 A1={raw} pickup={"tracking" if picked else waiting("A1")} target_deg={goal} commanded_deg={cmd}', flush=True)
                    else:
                        print('ELBOW ROLL D36: runtime telemetry unavailable on installed firmware', flush=True)
            stop.wait(max(0, .020 - (time.monotonic() - start)))
    except Exception as exc:
        errors.append(exc)
        stop.set()


class PortView:
    """Lock a whole tagged request/reply, not each individual serial call."""
    def __init__(self, port, lock, stop):
        self.port, self.lock, self.stop = port, lock, stop

    def write(self, data):
        if self.stop.is_set():
            raise RuntimeError('Controller stopped')
        self.lock.acquire()
        try:
            self.port.write(data)
        except BaseException:
            self.lock.release()
            raise

    def read_until(self, *args):
        try:
            return self.port.read_until(*args)
        finally:
            self.lock.release()


def snapshot(mega):
    tag = b'S' + secrets.token_hex(4).encode()
    mega.write(tag + b'\n')
    reply = mega.read_until(b'\n', 80)
    fields = reply.split()
    if (not reply.endswith(b'\n') or len(fields) != 10 or fields[0] != tag
            or not all(v.isdigit() for v in fields[1:])):
        raise RuntimeError('Invalid snapshot; check port and flash updated master-slave firmware')
    values = list(map(int, fields[1:]))
    if any(v > limit for v, limit in zip(values, [1023]*6 + [180, 260, 180])):
        raise RuntimeError('Out-of-range Mega snapshot')
    return values


def calibrate(a):
    pots = a.calibrate == 'pots'
    pins = ['A0', 'A1', 'A4', 'A8', 'A12', 'A5']
    columns = pins if pots else ['D35_cmd_deg','D39_cmd_deg','D41_cmd_deg','RS00_encoder_deg']
    samples = {pin: [] for pin in pins}
    folder = CONFIG.parent / 'logs'
    folder.mkdir(exist_ok=True)
    path = folder / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S.%fZ}-{a.calibrate}.csv"
    with ExitStack() as stack:
        log = stack.enter_context(path.open('x', newline='', buffering=1))
        writer = csv.writer(log)
        writer.writerow(['utc'] + columns)
        print(f'Logging to {path}', flush=True)
        mega = stack.enter_context(serial.Serial(a.pot_port, 115200, timeout=.3, exclusive=True, write_timeout=.2))
        time.sleep(2)
        mega.reset_input_buffer()
        if not pots:
            can = stack.enter_context(serial.Serial(a.motor_port, 921600, timeout=.02, exclusive=True, write_timeout=.2))
            link = bridge.Link(can, a.motor_id, 253)
        while True:
            values = snapshot(mega)
            if pots:
                row = values[:len(pins)]
                for pin, value in zip(pins, row):
                    samples[pin].append(value)
            else:
                row = values[len(pins):] + [round(math.degrees(bridge.position(link)), 3)]
            writer.writerow([datetime.now(timezone.utc).isoformat()] + row)
            print(' '.join(f'{k}={v}' for k,v in zip(columns,row)), flush=True)
            if pots and len(samples['A0']) == 25:
                centers = stationary_centers(samples)
                save(centers)
                print(f'Saved {centers} to {CONFIG}')
                return
            time.sleep(.2)


LIMITED_PINS = ('A4', 'A8', 'A12', 'A1', 'A0')  # First four match Mega mask bits.


def neutral_selection(mega, centers):
    ranges = {}
    eligible = set(LIMITED_PINS) | {'A5'}
    start = time.monotonic()
    while True:
        tag = b'N' + secrets.token_hex(4).encode()
        mega.write(tag + b'\n')
        reply = mega.read_until(b'\n', 80)
        fields = reply.split()
        if (not reply.endswith(b'\n') or len(fields) != 8 or fields[0] != tag
                or not all(v.isdigit() and int(v) <= 1023 for v in fields[1:])):
            raise RuntimeError('Invalid passive preflight reply; reset Mega and flash updated firmware')
        if int(fields[6]) != centers['A1']:
            raise RuntimeError('Mega A1 center does not match configured center')
        for pin, value in zip((*LIMITED_PINS,'A5'), (*fields[1:6],fields[7])):
            raw = int(value)
            low, high, first_bad = ranges.get(pin, (raw, raw, None))
            buffer = PREFLIGHT_BUFFERS.get(pin, PICKUP_BUFFER)
            if abs(raw-centers[pin]) > buffer:
                eligible.discard(pin)
                if first_bad is None:
                    first_bad = raw
            ranges[pin] = min(low, raw), max(high, raw), first_bad
        if time.monotonic()-start >= .5:
            for pin,(low,high,bad) in ranges.items():
                margin = PREFLIGHT_BUFFERS.get(pin, PICKUP_BUFFER)
                print(f'PREFLIGHT {pin}: observed={low}..{high} allowed={centers[pin]-margin}..{centers[pin]+margin} '
                      + ('neutral' if bad is None else f'skipped: first outside={bad}'), flush=True)
            return eligible
        time.sleep(.02)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pot-port', '--mega-port', help='Mega serial device (required explicitly with UDP)')
    p.add_argument('--udp-bind', help='Enable UDP mode on this local IPv4 address')
    p.add_argument('--udp-peer', help='Expected Uno sender IPv4 address')
    p.add_argument('--discover-master', action='store_true', help='Discover the Uno sender and automatically start limited neutral checks')
    p.add_argument('--udp-port', type=int, default=45715)
    p.add_argument('--motor-port', default='/dev/ttyUSB0')
    p.add_argument('--motor-id', type=bridge.identifier, default=127)
    p.add_argument('--current', type=float, help='RS00 amps (default: 1 A, or 3 A with secured-load confirmation)')
    p.add_argument('--accel-rad-s2', type=float, default=100.)
    p.add_argument('--smooth-pitch', action='store_true', help='Gentler RS00 pot response without knob velocity feedforward')
    p.add_argument('--limited', action='store_true', help='consider every pot-controlled motor, including RS00; skip non-neutral axes')
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--confirm-secured-load-rs00', action='store_true')
    mode.add_argument('--calibrate', choices=('pots', 'positions'), help='capture neutral pots or monitor actuator positions')
    a = p.parse_args()
    if a.udp_bind or a.udp_peer or a.discover_master:
        if not (a.udp_bind and (bool(a.udp_peer) != a.discover_master) and a.pot_port and a.limited and not a.calibrate and 0<a.udp_port<65536):
            p.error('UDP requires --udp-bind, either --udp-peer or --discover-master, --mega-port and --limited, without --calibrate')
    a.pot_port = a.pot_port or '/dev/ttyACM0'
    if not (a.limited or a.confirm_secured_load_rs00 or a.calibrate) or (a.limited and a.calibrate):
        p.error('Choose --limited, --confirm-secured-load-rs00, or --calibrate')
    if a.calibrate:
        if a.calibrate == 'positions' and (a.motor_id == 253 or Path(a.pot_port).resolve() == Path(a.motor_port).resolve()):
            p.error('Use separate ports and a motor ID different from host 253')
        try:
            calibrate(a)
        except (ValueError, OSError, RuntimeError) as exc:
            p.exit(1, f'Calibration stopped: {exc}\n')
        return
    try:
        centers, servos = load_config()
        bands = load_bands()
    except (ValueError, OSError) as exc:
        p.error(f'{CONFIG}: {exc}')
    if a.current is None:
        a.current = 3. if a.confirm_secured_load_rs00 else 1.
    bridge.check_current(a.current, a.confirm_secured_load_rs00)
    bridge.acceleration_limit(angular=a.accel_rad_s2)
    if a.motor_id == 253 or Path(a.pot_port).resolve() == Path(a.motor_port).resolve():
        p.error('Use separate ports and a motor ID different from host 253')
    stop, errors = threading.Event(), []
    flags = [f'-DNEUTRAL_{pin}={deg}' for pin, deg in servos.items() if pin != 'RS00']
    flags.extend(band_flags(bands))
    if a.udp_bind: flags.append('-DUDP_INPUT')
    print('Flashing and verifying configured Mega firmware before bridge startup…', flush=True)
    subprocess.run(['arduino-cli', 'compile', '--fqbn', 'arduino:avr:mega', '--build-property',
                    'compiler.cpp.extra_flags=' + ' '.join(flags), '--upload', '--verify', '--port', a.pot_port,
                    str(CONFIG.parent)], check=True)
    with ExitStack() as session:
        mega = session.enter_context(serial.Serial(a.pot_port, 115200, timeout=.15, write_timeout=.1, exclusive=True))
        time.sleep(2)
        mega.reset_input_buffer()
        if a.udp_bind:
            sock = session.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            sock.bind((a.udp_bind, a.udp_port)); sock.setblocking(False)
            if 'MACHI_READY_FD' in os.environ:
                with os.fdopen(int(os.environ.pop('MACHI_READY_FD')), 'wb') as ready:
                    ready.write(b'MACHI/1 READY\n')
            address = wifi_ipv4() if a.udp_bind == '0.0.0.0' else a.udp_bind
            endpoint = f'{address}:{a.udp_port}' if address else f'all interfaces, UDP {a.udp_port} (Wi-Fi IPv4 unavailable)'
            if a.discover_master:
                print(f'Mega flashed. Listening on {endpoint}; eligible actuators will arm automatically after neutral checks.', flush=True)
                sock.setblocking(True)
                while True:
                    packet, source = sock.recvfrom(257)
                    match = FRAME.fullmatch(packet)
                    if match and all(int(v)<=1023 for v in match.groups()[1:7]): break
                print(f'Uno sender connected: {source[0]}. Starting neutral checks.', flush=True)
                sock.setblocking(False)
                a.udp_peer = source[0]
            mega = UdpInputs(sock, a.udp_peer, mega)
            if a.discover_master: mega.source = source
            print(f'Waiting for Uno {a.udp_peer} on {endpoint} · release gripper switch', flush=True)
            while not mega.refresh(): time.sleep(.02)
        for prefix, pin in [('K','A1'), ('W','A5')]:
            config = f'{prefix}{centers[pin]:04d}'.encode()
            mega.write(config + b'\n')
            if mega.read_until(b'\n', 16).strip() != config:
                raise RuntimeError(f'{pin} calibration not acknowledged; flash updated firmware')
        command = f"C{centers['A8']:04d}{centers['A12']:04d}".encode()
        selected = None
        if a.limited:
            selected = neutral_selection(mega, centers)
            for pin, actuator in zip((*LIMITED_PINS, 'A5'), ('D35','D39','D41','D36','RS00','D43 wrist pitch')):
                print(f'{pin} → {actuator}: {"selected" if pin in selected else "skipped"}', flush=True)
            if not selected:
                print('No eligible actuators; exiting without enabling outputs.')
                return
            command += format(sum(1 << i for i,pin in enumerate(LIMITED_PINS[:4]) if pin in selected), 'x').encode()
            if 'A5' in selected:
                command += b'G'
        mega.write(command + b'\n')
        reply = mega.read_until(b'\n', 32)
        if reply.rstrip(b'\r\n') != command:
            switch = 'unknown'
            if isinstance(mega, UdpInputs) and mega.frame:
                switch = 'LOW (pressed; startup blocked)' if mega.frame[-2:-1] == b'0' else 'HIGH (released)'
            raise RuntimeError(f'Calibration not acknowledged: sent={command!r}, reply={reply!r}, '
                               f'last Uno D2={switch}')
        view = PortView(mega, threading.Lock(), stop)
        worker = threading.Thread(target=servo_loop, args=(view, stop, errors, centers, selected, servos['D35']))
        worker.start()
        try:
            if selected is not None and 'A0' not in selected:
                while not stop.wait(.2):
                    pass
                return
            if selected is None:
                bridge.wait_for_center(view, pin='A0', center=centers['A0'], buffer=bridge.POT_DEADBAND)
            with ExitStack() as devices:
                try:
                    can = devices.enter_context(serial.Serial(a.motor_port, 921600, timeout=.02, write_timeout=.2, exclusive=True))
                    link = bridge.Link(can, a.motor_id, 253)
                    if selected is not None:
                        bridge.position(link)  # Read-only presence check before attempting to arm.
                except (serial.SerialException, TimeoutError) as exc:
                    if selected is None:
                        raise
                    devices.close()
                    print(f'A0 → RS00: skipped (adapter or motor unavailable: {exc})', flush=True)
                    if selected - {'A0'}:
                        stop.wait()  # Mega worker continues until interrupted or it reports an error.
                    return
                bridge.follow(view, link, 135, current=a.current,
                              accel=a.accel_rad_s2, secured=a.confirm_secured_load_rs00, reverse=True,
                              center=centers['A0'], neutral_trim=servos['RS00'], extra_smooth=a.smooth_pitch, bands=bands)
        except bridge.PotNotNeutral:
            if selected is None:
                raise
            print('A0 → RS00: skipped at final neutral check', flush=True)
            if selected - {'A0'}:
                stop.wait()
        finally:
            stop.set()
            worker.join()
            if errors:
                raise errors[0]


class Tee:
    def __init__(self, console, log):
        self.console, self.log = console, log

    def write(self, text):
        self.log.write(text)
        return self.console.write(text)

    def flush(self):
        self.log.flush()
        self.console.flush()


if __name__ == '__main__':
    folder = CONFIG.parent / 'logs'
    folder.mkdir(exist_ok=True)
    path = folder / f'{datetime.now(timezone.utc):%Y%m%dT%H%M%S.%fZ}-master.log'
    with path.open('x', buffering=1) as log, redirect_stdout(Tee(sys.stdout, log)), redirect_stderr(Tee(sys.stderr, log)):
        print(f'Run log: {path}', flush=True)
        try:
            main()
        except KeyboardInterrupt:
            print('Stopped by operator.', flush=True)
        except Exception:
            traceback.print_exc()
            sys.exit(1)