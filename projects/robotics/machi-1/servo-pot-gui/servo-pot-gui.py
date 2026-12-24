"""Uno input calibration with optional, explicitly connected Mega servo preview."""
import serial
from serial.tools.list_ports import comports
import argparse
import errno
import os
import socket
import signal
import struct
import json
import subprocess
import shlex
from concurrent.futures import ThreadPoolExecutor
from time import sleep
from uno_udp import LocalReceiver, wifi_ipv4, HOST, DEFAULT_PORT
from time import monotonic
from collections import deque
import sys
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'master-slave'))
from pot_centers import AXES, load_config, save, stationary_centers, validate, validate_servos
from pot_centers import blocked, load_bands, validate_bands
from pot_centers import load_gui_config, save_gui
from rs00_preview import Preview, read_idle_encoder
import math

# Calibration keys are legacy Mega pins; Uno telemetry is in joint order.
JOINTS = (('A0','Shoulder pitch'), ('A4','Shoulder roll'), ('A8','Elbow pitch'),
          ('A12','Elbow yaw'), ('A1','Elbow roll'), ('A5','Wrist pitch'))
PINS = tuple(pin for pin, _ in JOINTS)

def calibration_error(exc):
    pin, _, detail = str(exc).partition(': ')
    if detail and pin in PINS:
        index = PINS.index(pin)
        return f'{JOINTS[index][1]} (Uno A{index}): {detail}'
    return str(exc)

def parse_uno(line):
    fields = line.split()
    names = [b'A0', b'A1', b'A2', b'A3', b'A4', b'A5', b'D2']
    if len(fields) != len(names): raise ValueError('Incomplete Uno frame')
    values = []
    for field, name in zip(fields, names):
        key, _, raw = field.partition(b'=')
        if key != name or not raw.isdigit() or int(raw) > (1 if key == b'D2' else 1023):
            raise ValueError('Invalid Uno frame')
        values.append(int(raw))
    return dict(zip(PINS, values[:6])), values[-1]


class Gauge(tk.Canvas):
    def __init__(self, parent, center):
        super().__init__(parent, width=220, height=126, bg='#16283a', highlightthickness=0)
        self.center, self.raw = center, None
        self.bind('<Configure>', lambda _: self.draw())

    def update_value(self, value=None):
        if self.raw != value:
            self.raw = value
            self.draw()

    def draw(self):
        self.delete('all')
        w, h = self.winfo_width(), self.winfo_height()
        r = min(w * .43, h * .63)
        x, y = w/2, h*.69
        def point(v, radius):
            a = math.radians(200 - 220*v/1023)
            return x + radius*math.cos(a), y - radius*math.sin(a)
        self.create_arc(x-r,y-r,x+r,y+r,start=-20,extent=220,style='arc',width=4,outline='#7590a6')
        for i in range(11):
            self.create_line(*point(i*102.3,r*.89),*point(i*102.3,r),fill='#aec4d3')
        self.create_line(*point(self.center,r*.86),*point(self.center,r*1.07),width=4,fill='#ffbc65')
        if self.raw is not None:
            self.create_line(x,y,*point(self.raw,r*.85),width=4,fill='#46ddc4')
        self.create_oval(x-4,y-4,x+4,y+4,fill='#46ddc4',outline='')
        self.create_text(x,h*.88,text='—' if self.raw is None else str(self.raw),fill='white',font=('TkDefaultFont',-20,'bold'))


def claim_gui():
    address = f'\0machi-servo-pot-gui-{os.getuid()}'
    control = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    control.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    control.setblocking(False)
    deadline = monotonic() + 6
    while True:
        try:
            control.bind(address)
            return control
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE: raise
        if monotonic() >= deadline:
            control.close()
            raise SystemExit('Previous GUI did not finish shutting down; replacement not started.')
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
                notify.setblocking(False)
                notify.sendto(b'relaunch', address)
        except (ConnectionRefusedError, BlockingIOError): pass
        sleep(.1)


def slave_config(host, data=None):
    # Use the slave's own validator and atomic save; never pass data as shell code.
    script = ('import json,sys; from pot_centers import load_gui_config as load_config,load_bands,save_gui as save; '
                  + ('print(json.dumps([*load_config(),load_bands()]))' if data is None else
                      'pots,servos,bands=json.load(sys.stdin); save(pots,servos=servos,bands=bands)'))
    command = ('cd ~/dev/design-engine/projects/robotics/machi-1/master-slave && python3 -c '
               + shlex.quote(script))
    try:
        result = subprocess.run(['ssh','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
                                 '-o','ConnectTimeout=4','--',host,command],
                                input=json.dumps(data), capture_output=True, text=True, timeout=8)
    except subprocess.TimeoutExpired as exc:
        raise OSError('SSH timed out; reopen the GUI to check the slave calibration.') from exc
    if result.returncode: raise OSError(result.stderr.strip() or 'Slave SSH request failed')
    if data is None:
        pots, servos, bands = json.loads(result.stdout)
        return validate(pots), validate_servos(servos), validate_bands(bands)


def mega_candidates():
    return [p.device for p in comports() if p.vid in (0x2341, 0x2a03) and p.pid in (0x0042, 0x0010)]


def flash_preview(args):
    ports = mega_candidates()
    if args.mega_port:
        ports = [p for p in ports if Path(p).resolve() == Path(args.mega_port).resolve()]
    if len(ports) != 1:
        raise ValueError('Expected one verified Arduino Mega. Check USB or select it with --mega-port.')
    port = ports[0]
    if not args.udp_port and Path(port).resolve() == Path(args.uno_port).resolve():
        raise ValueError('Uno and Mega must use different ports')
    if subprocess.run(['fuser', port]).returncode != 1:
        raise ValueError('Mega port is busy or unavailable. Stop the motion slave before launching the GUI.')
    _, servos = load_config()
    flags = [f'-DNEUTRAL_{pin}={deg}' for pin, deg in servos.items() if pin != 'RS00']
    if args.udp_port: flags.append('-DUDP_INPUT')
    print(f'Flashing and verifying Mega on {port} before opening GUI…', flush=True)
    subprocess.run(['arduino-cli', 'compile', '--fqbn', 'arduino:avr:mega', '--build-property',
                    'compiler.cpp.extra_flags=' + ' '.join(flags), '--upload', '--verify', '--port', port,
                    str(Path(__file__).resolve().parents[1] / 'master-slave')], check=True)
    args.mega_port = port


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument('--uno-port', default='/dev/ttyACM0')
    inputs.add_argument('--udp-port', type=int, help='Receive Uno snapshots on localhost instead of opening USB')
    parser.add_argument('--mega-port', help='Verified Mega to flash before opening preview')
    inputs.add_argument('--wifi', action='store_true', help='Listen on Wi-Fi for Uno telemetry (UDP 45715)')
    parser.add_argument('--slave', metavar='USER@HOST', help='Load/save calibration on the robot via SSH; preset editing only')
    parser.add_argument('--restore-rs00', action='store_true', help='Restore all saved actuator targets once on live Wi-Fi readiness')
    parser.add_argument('--start-manual', action='store_true', help='Open the live Wi-Fi GUI in manual mode')
    args = parser.parse_args()
    if args.restore_rs00 and not args.wifi: parser.error('--restore-rs00 requires --wifi')
    if args.slave and (args.mega_port or args.wifi):
        parser.error('--slave uses direct Uno USB or localhost telemetry without a Mega preview')
    wifi = wifi_ipv4()
    if args.wifi:
        if not wifi: parser.error('No active Wi-Fi IPv4 address found')
        args.udp_port = DEFAULT_PORT
    if args.udp_port is not None and not 1 <= args.udp_port <= 65535:
        parser.error('Invalid UDP port')
    if not args.udp_port and args.mega_port and Path(args.mega_port).resolve() == Path(args.uno_port).resolve():
        parser.error('Uno and Mega must use different ports')
    signal.signal(signal.SIGTSTP, signal.SIG_IGN)  # Keep Tk responsive to relaunch after Ctrl+Z.
    def terminate(*_):
        raise SystemExit(1)  # unwind mainloop through its release/finally
    for sig in (signal.SIGHUP, signal.SIGTERM): signal.signal(sig, terminate)
    with claim_gui() as control:
        if args.wifi or args.mega_port:
            try: flash_preview(args)
            except (ValueError, OSError, subprocess.CalledProcessError) as exc:
                parser.exit(1, f'Mega startup failed; GUI not opened: {exc}\n')
        run_gui(args, wifi, control)


def run_gui(args, wifi, control):
    root = tk.Tk()
    def check_relaunch():
        try:
            msg, credentials, _, _ = control.recvmsg(16, socket.CMSG_SPACE(12))
            if msg == b'relaunch' and any(level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS and
                    struct.unpack('3i', data)[1] == os.getuid() for level, kind, data in credentials):
                root.destroy(); return
        except BlockingIOError: pass
        root.after(100, check_relaunch)
    root.after(100, check_relaunch)
    root.title('Pot and actuator neutral calibration')
    def read_config():
        return slave_config(args.slave) if args.slave else (*load_gui_config(), load_bands())
    try:
        centers, saved, saved_bands = read_config()
    except (ValueError, OSError) as exc:
        messagebox.showerror('Cannot load calibration', calibration_error(exc)); root.destroy(); return
    root.configure(bg='#101e2d')
    header = tk.Frame(root,bg='#101e2d',padx=14,pady=8)
    header.pack(fill='x')
    endpoint = f'Listening: {wifi}:{args.udp_port}/UDP' if args.wifi else f'Wi-Fi IP: {wifi or "unavailable"}'
    for col in (0, 2): header.columnconfigure(col, weight=1, uniform='side')
    tk.Label(header,text='Joint calibration',bg='#101e2d',fg='white',font=('TkDefaultFont',-23,'bold')).grid(row=0,column=0,sticky='w')
    tk.Label(header,text=endpoint,bg='#101e2d',fg='white').grid(row=1,column=0,sticky='w')
    badge = tk.Label(header,text='WAITING',bg='#facc15',fg='#102018',width=12,
                     padx=10,pady=6,font=('TkDefaultFont',-18,'bold'))
    badge.grid(row=0,column=1,rowspan=2)
    switch = tk.StringVar(value='D2 gripper: —')
    tk.Label(header,textvariable=switch,bg='#101e2d',fg='#46ddc4').grid(row=0,column=2,rowspan=2,sticky='e')
    panel = ttk.Frame(root,padding=6)
    panel.pack(side='bottom',fill='x')
    monitor = tk.Frame(root,bg='#101e2d')
    monitor.pack(expand=True,fill='both')
    cards = {}
    for col in range(3): monitor.columnconfigure(col,weight=1,uniform='joint')
    for row in range(2): monitor.rowconfigure(row,weight=1)
    dials = {}
    samples = {pin: deque(maxlen=8) for pin in PINS}
    for i, (pin, name) in enumerate(JOINTS):
        card = cards[pin] = tk.Frame(monitor,bg='#16283a',padx=5,pady=5)
        card.grid(row=i//3,column=i%3,padx=4,pady=4,sticky='nsew')
        tk.Label(card,text=f'{name}  ·  Uno A{i}',bg='#16283a',fg='white',font=('TkDefaultFont',-17,'bold')).pack()
        dials[pin] = Gauge(card, centers[pin])
    values = {}
    entries = {}
    band_entries = {}
    status = tk.StringVar(value='Waiting for Uno telemetry…')
    status.trace_add('write', lambda *_: print(status.get(), flush=True))
    uno = None
    last_frame = monotonic()
    pending = bytearray()
    input_ready = False
    port = None
    ready = active = False
    preview = job = None
    acknowledged = None
    current = tk.StringVar(value='—')
    motion = tk.StringVar(value='')
    ttk.Label(header,textvariable=motion).grid(row=4,column=0,columnspan=4,sticky='w')
    ramp_mask = 0
    failed = False
    pool = ThreadPoolExecutor(max_workers=1)
    mega_status = tk.StringVar(value='Mega: not connected')
    ttk.Label(header,textvariable=mega_status).grid(row=2,column=2,sticky='e')
    udp_firmware = False
    latest_snapshot = None
    manual = bool((args.wifi and getattr(args, 'start_manual', False)) or (args.slave and not args.udp_port))
    restore_pending = args.wifi and not manual and not args.slave and args.restore_rs00
    restore_deadline = None
    probe_finished = None
    exact_confirmed = False
    restore_queue = None  # Non-None from preflight through the final PWM ACK.
    manual_pending = manual and args.wifi and args.restore_rs00
    if manual_pending:
        badge.configure(text='MANUAL', bg='#91caff')
        status.set('Manual: waiting for Mega before applying saved targets')
    def cancel_restore(*_):
        nonlocal restore_pending, manual_pending
        manual_pending = False
        restore_pending = False
        if restore_queue is not None: release()
    neutral_snapshot = ('U'+''.join(f'{centers[p]:04d}' for p in PINS)+'1\n').encode()
    def toggle_mode():
        nonlocal manual, manual_pending, input_ready, latest_snapshot, last_frame, uno, port
        if restore_pending or restore_queue is not None:
            status.set('Restoring saved positions first · Release servos to cancel, then switch mode')
            return
        cancel_restore()
        if failed: return
        if not manual and port is None and not args.slave:
            candidates = mega_candidates()
            if len(candidates) != 1:
                messagebox.showwarning('Select Mega port', 'No unique Arduino Mega detected. Relaunch with --mega-port and its device path.'); return
            try: port = serial.Serial(candidates[0], 115200, timeout=.25, write_timeout=.2, exclusive=True)
            except OSError as exc:
                messagebox.showerror('Cannot open Mega', str(exc)); return
            root.after(2500, probe)
        if not release(): return
        manual = not manual
        input_ready = False
        latest_snapshot = None
        pending.clear()
        for pin in PINS:
            samples[pin].clear(); dials[pin].update_value()
        last_frame = monotonic()
        switch.set('D2 gripper: —')
        badge.configure(text='MANUAL' if manual else 'WAITING',bg='#91caff' if manual else '#facc15')
        mode_button.configure(text='Switch to monitor mode' if manual else 'Switch to manual mode')
        manual_pending = manual and not args.slave
        status.set('Manual: applying displayed targets when Mega is ready' if manual_pending else
               'Manual presets only' if manual else 'Waiting for Uno telemetry…')
    mode_button = ttk.Button(header,text='Switch to manual mode',command=toggle_mode)
    if args.udp_port or args.slave: mode_button.grid(row=2,column=1)
    if manual: mode_button.configure(text='Switch to monitor mode')
    if args.slave and args.udp_port:
        ttk.Label(header,text='Mirror only: stop the motion slave before calibration.').grid(row=3,columnspan=3)
    if args.slave: mega_status.set(f'Calibration: {args.slave} · presets only')
    def release():
        nonlocal ramp_mask
        ramp_mask = 0
        motion.set('')
        nonlocal active, preview, job, failed, acknowledged, restore_queue
        restore_queue = None
        cancel_restore()
        active = False
        acknowledged = None
        current.set('—')
        if job is not None: job.cancel()
        job = None
        if port and port.is_open:
            try: port.write(b'X\n')
            except OSError: pass
        if preview is not None:
            try: preview.release(close=True)
            except Exception as exc:
                failed = True
                status.set(f'RS00: {exc} · relaunch required')
                return False
            finally: preview = None
        return not failed
    def fail(message):
        nonlocal ready, input_ready, failed
        print(f'Preview fault: {message}', flush=True)
        failed = True
        input_ready = False
        badge.configure(text='WAITING',bg='#facc15')
        ready = False
        mega_status.set('Mega: preview unavailable')
        for pin in PINS:
            samples[pin].clear(); dials[pin].update_value()
        switch.set('D2 gripper: —')
        if uno: uno.close()
        release()
        if status.get().startswith('RS00:'):
            message += ' · ' + status.get()
        if port: port.close()
        status.set(message)
    def exchange(command, expected):
        nonlocal ramp_mask
        if udp_firmware:
            if not manual and (latest_snapshot is None or monotonic()-last_frame > .35):
                raise RuntimeError('No fresh Uno input for Mega preview')
            port.write(neutral_snapshot if manual else latest_snapshot)
            if port.readline().strip() != b'U':
                raise RuntimeError('Mega did not acknowledge Uno inputs')
        port.write(command + b'\n')
        reply = port.readline().strip()
        if command == b'H':
            if reply == b'H': ramp_mask = 0
            elif reply.startswith(b'H ') and reply[2:].isdigit() and 0 < int(reply[2:]) < 128:
                ramp_mask = int(reply[2:]); return
        if reply != expected:
            raise RuntimeError('No valid Mega reply. Check port and install the live-preview firmware.')
    def probe():
        nonlocal ready, udp_firmware, probe_finished
        if not port.is_open: return
        if not manual and (not input_ready or (udp_firmware and monotonic()-last_frame > .35)):
            root.after(150, probe); return
        try:
            port.reset_input_buffer()
            try: exchange(b'V', b'PREVIEW1')
            except RuntimeError:
                if udp_firmware: raise
                udp_firmware = True
                root.after(175, probe); return
            ready = True
            probe_finished = monotonic()
            mega_status.set(f'Mega: preview ready · {port.port}')
            status.set('Mega preview ready · Apply to move a servo')
            if restore_pending: status.set('Startup restore waiting for fresh Uno telemetry')
        except (OSError, RuntimeError) as exc: fail(str(exc))

    def try_restore():
        nonlocal exact_confirmed, restore_queue
        if restore_pending and monotonic() >= restore_deadline:
            cancel_restore()
            status.set('Startup restore skipped: preflight deadline expired')
        if not (restore_pending and ready and not failed and not manual and input_ready
                and latest_snapshot is not None and last_frame > probe_finished
                and monotonic()-last_frame <= .35 and job is None and preview is None):
            return
        try:
            validate(centers)
            angles = validate_servos(saved)
            bands = validate_bands(saved_bands)
            for key, angle in angles.items(): check_target(key, angle, bands)
        except ValueError as exc:
            fail(f'Startup restore skipped: {exc}'); return
        # Older firmware echoes J even when the gripper switch overrides it.
        if not exact_confirmed:
            exchange(b'Q', b'EXACTJ1')
            exact_confirmed = True
        if monotonic() >= restore_deadline or monotonic()-last_frame > .35: return
        cancel_restore()
        restore_queue = [f'J{k[1:]}{angles[k]:03d}'.encode() for k in AXES if k != 'RS00']
        request_rs(angles['RS00'], lambda: status.set('Restoring saved PWM targets…'))
        if job is None: fail(f'Startup restore skipped: {status.get()}')
    def connect():
        nonlocal port, uno, last_frame, restore_deadline
        restore_deadline = monotonic() + 5  # Includes the 2.5 s Mega boot wait.
        try:
            if args.udp_port:
                uno = LocalReceiver(args.udp_port, wifi if args.wifi else HOST)
            else:
                uno = serial.Serial(args.uno_port, 115200, timeout=0, exclusive=True)
            last_frame = monotonic()
            candidates = [args.mega_port] if args.mega_port else mega_candidates() if args.wifi else []
            if len(candidates) == 1:
                try: port = serial.Serial(candidates[0], 115200, timeout=.25, write_timeout=.2, exclusive=True)
                except OSError as exc:
                    mega_status.set(f'Mega unavailable: {exc}'); return
                mega_status.set(f'Mega: checking preview · {port.port}')
                root.after(2500, lambda: probe() if port.is_open else None)
        except OSError as exc: fail(str(exc))
    def heartbeat():
        nonlocal input_ready, last_frame, latest_snapshot, active, restore_queue, manual_pending
        if not manual and restore_queue is not None and monotonic()-last_frame > .35: cancel_restore()
        if failed: return
        sample = None
        if preview is not None:
            try:
                sample = preview.heartbeat()
                if sample is not None: current.set(f'{round(sample)}')
            except RuntimeError as exc:
                fail(str(exc)); return
        if manual:
            try:
                if manual_pending and ready:
                    manual_pending = False
                    angles = validate_servos({k:int(entry.get()) for k, entry in entries.items()})
                    bands = validate_bands({k:entry.get() for k, entry in band_entries.items()})
                    for k, angle in angles.items(): check_target(k, angle, bands)
                    exchange(b'Q', b'EXACTJ1')
                    restore_queue = [(k, angles[k]) for k in AXES if k != 'RS00']
                    request_rs(angles['RS00'], lambda: values['RS00'].set(angles['RS00']))
                    if job is None: raise RuntimeError(status.get())
                elif restore_queue and ready and job is None:
                    k, angle = restore_queue.pop(0)
                    cmd = f'J{k[1:]}{angle:03d}'.encode()
                    exchange(cmd, cmd)
                    values[k].set(angle)
                    active = True
                    if not restore_queue:
                        restore_queue = None
                        status.set('Manual: all actuator targets acknowledged · presets unchanged')
                elif ready and active: exchange(b'H', b'H')
            except ValueError as exc: status.set(f'Manual: targets not applied · {exc}')
            except (RuntimeError, OSError) as exc: fail(str(exc)); return
        if uno and uno.is_open:
            try:
                pending.extend(uno.read(4096))
                while b'\n' in pending:
                    line, _, tail = pending.partition(b'\n'); pending[:] = tail
                    try: readings, state = parse_uno(bytes(line))
                    except ValueError:
                        if input_ready and not manual: raise
                        continue  # Port may open mid-frame.
                    if not input_ready:
                        badge.configure(text='MANUAL' if manual else 'CONNECTED',bg='#4ade80')
                        if not manual: status.set('Uno inputs live')
                    input_ready = True; last_frame = uno.received_at if args.udp_port else monotonic()
                    if not manual: latest_snapshot = ('U'+''.join(f'{readings[p]:04d}' for p in PINS)+str(state)+'\n').encode()
                    switch.set('D2 gripper: ' + ('Pressed (LOW)' if state==0 else 'Released (HIGH)'))
                    for pin,v in readings.items():
                        samples[pin].append(v); dials[pin].update_value(v)
                if manual and len(pending)>512: pending.clear()
                if not manual and preview is not None and monotonic()-last_frame > .35:
                    fail('RS00 released: stale Uno input'); return
                if not manual and (len(pending)>512 or monotonic()-last_frame > (1 if input_ready else float('inf') if args.udp_port else 5)):
                    if not args.udp_port: raise ValueError('No fresh Uno telemetry · check port and relaunch')
                    if not restore_pending: release()
                    pending.clear(); input_ready = False; latest_snapshot = None
                    for pin in PINS:
                        samples[pin].clear(); dials[pin].update_value()
                    badge.configure(text='WAITING',bg='#facc15'); switch.set('D2 gripper: —')
                    status.set('Waiting for Uno telemetry…')
                try_restore()
                if restore_queue and job is None and not manual and ready:
                    # A J ACK renews the same firmware lease as H. Yield to Tk
                    # between joints; never drain the batch in one callback.
                    cmd = restore_queue.pop(0)
                    exchange(cmd, cmd)
                    active = True
                    if not restore_queue:
                        restore_queue = None
                        status.set('All saved actuator targets acknowledged')
                elif not manual and ready and active:
                    if monotonic()-last_frame > .35: release()
                    else: exchange(b'H', b'H')
            except (ValueError, OSError, RuntimeError) as exc: fail(str(exc))
        if not failed:
            moving = [k for i,k in enumerate(('D35','D39','D41','D36','D43','D38','D40')) if ramp_mask & (1<<i)]
            if isinstance(sample, (float, int)) and acknowledged is not None and abs(sample-acknowledged)>1:
                moving.insert(0, f'RS00 {sample:.1f}° → {acknowledged}°')
            parts = []
            if restore_queue is not None: parts.append(f'Applying servo targets · {len(restore_queue)} PWM pending')
            if moving: parts.append('Ramping: ' + ', '.join(moving))
            motion.set('   |   '.join(parts) or ('Holding commanded targets' if active or acknowledged is not None else ''))
        root.after(150, heartbeat)
    def read_current(delta=None):
        nonlocal job
        cancel_restore()
        if args.slave or failed or job is not None or preview is not None: return
        before = entries['RS00'].get()
        future = job = pool.submit(read_idle_encoder)
        def poll_read():
            nonlocal job
            if future is not job: return  # Released or replaced while reading.
            if not future.done(): root.after(20, poll_read); return
            job = None
            try: sample = future.result()
            except Exception as exc:
                current.set('—'); status.set(f'Encoder read failed: {exc}'); return
            current.set(str(round(sample)))
            if delta is not None and before == entries['RS00'].get():
                adjust('RS00', delta, sample)
        root.after(20, poll_read)

    def adjust(key, delta, sample=None):
        nonlocal active
        cancel_restore()
        if failed or job is not None: return
        _, default, low, high = AXES[key]
        if not args.slave and key in ('D38', 'D40'):
            low, high = 0, 180  # Live row preview only; saved motion presets retain their bounds.
        if delta is None:
            try:
                angle = int(entries[key].get())
                if not low <= angle <= high: raise ValueError
            except ValueError:
                status.set(f'{key}: enter a whole number from {low} to {high}°'); return
        elif key == 'RS00' and delta and not args.slave:
            if sample is None and acknowledged is None:
                read_current(delta); return
            base = acknowledged if sample is None else sample
            angle = round(base) + delta
            if not low <= base <= high or not low <= angle <= high:
                status.set(f'RS00: jog outside {low}…{high}°; nothing applied'); return
        else:
            angle = default if delta == 0 else min(high, max(low, values[key].get() + delta))
        try:
            bands = validate_bands({**saved_bands, key: band_entries[key].get()})
            check_target(key, angle, bands)
        except ValueError as exc:
            status.set(f'Nothing applied · {exc}'); return
        if key == 'RS00' and not args.slave:
            def accepted():
                values[key].set(angle)
                if entries[key].get() == before: entries[key].set(str(angle))
                status.set(f'RS00: {angle}° command acknowledged · unsaved')
            before = entries[key].get()
            request_rs(angle, accepted)
            return
        if not args.slave:
            if not ready or not (manual or input_ready):
                status.set('Live adjustment needs Uno input and --mega-port')
                return
            cmd = f'J{key[1:]}{angle:03d}'.encode()
            try: exchange(cmd, cmd)
            except (OSError, RuntimeError) as exc: fail(str(exc)); return
            active = True
        values[key].set(angle)
        entries[key].set(str(angle))
        status.set(f'{key}: {angle}° · ' + ('preset only · unsaved' if args.slave or key=='RS00' else 'live · unsaved'))
    def check_target(key, angle, bands):
        if blocked(key, angle, bands):
            raise ValueError(f'{key}: {angle}° is in a blocked range')

    def request_rs(angle, accepted):
        nonlocal preview, job
        if args.slave or failed or job is not None: return
        if not manual and (not input_ready or monotonic()-last_frame > .35):
            status.set('RS00 needs fresh Uno input or manual mode'); return
        try:
            if preview is None: preview = Preview()
        except ValueError as exc:
            status.set(str(exc)); return
        future = job = pool.submit(preview.set_target, angle, band_entries['RS00'].get())
        status.set(f'RS00: awaiting command acknowledgement for {angle}°')
        def poll():
            nonlocal job, acknowledged
            if future is not job: return
            if not future.done(): root.after(20, poll); return
            job = None
            if not manual and monotonic()-last_frame > .35:
                fail('RS00 interrupted: stale Uno input'); return
            try: future.result(); preview.heartbeat()
            except Exception as exc: fail(f'RS00 not saved: {exc}'); return
            acknowledged = angle
            accepted()
        root.after(20, poll)

    for row, (key, (name, default, low, high)) in enumerate(AXES.items(), 1):
        if key in ('D38', 'D40'):
            card = tk.Frame(panel,bg='#16283a',padx=5,pady=3)
            card.grid(row=6,column=0 if key=='D38' else 5,columnspan=4,sticky='ew')
            tk.Label(card,text=f'{name} · D2 switch',bg='#16283a',fg='white').pack()
        else:
            card = cards[JOINTS[row-1][0]]
        controls = tk.Frame(card,bg='#16283a'); controls.pack(side='top' if key=='RS00' else 'bottom',pady=3)
        limits = f'preview 0…180° · save {low}…{high}°' if key in ('D38','D40') and not args.slave else f'{low}…{high}°'
        tk.Label(card,text=f'{key}   ·   {limits}' + (' · presets only' if args.slave else ' · absolute CAN' if key=='RS00' else ''),bg='#16283a',fg='#c3d4de').pack(side='bottom')
        values[key] = tk.IntVar(value=saved[key])
        entries[key] = tk.StringVar(value=str(saved[key]))
        band_entries[key] = tk.StringVar(value=saved_bands[key])
        ttk.Label(controls, text='Blocked ranges (CSV)').grid(row=row+1, column=0, columnspan=3)
        ttk.Entry(controls, textvariable=band_entries[key], width=16).grid(row=row+1, column=3, columnspan=3)
        entry = ttk.Entry(controls, textvariable=entries[key], width=5, justify='center')
        entry.grid(row=row, column=1)
        entry.bind('<Return>', lambda _, k=key: adjust(k, None))
        if key == 'RS00':
            ttk.Label(controls,text='Target (°)').grid(row=row,column=0,sticky='e')
            ttk.Label(controls,text='Current (encoder °)').grid(row=0,column=0,columnspan=3)
            ttk.Entry(controls,textvariable=current,state='readonly',width=5,justify='center').grid(row=0,column=3)
            if not args.slave:
                ttk.Button(controls,text='Read current',command=read_current).grid(row=0,column=4,columnspan=2)
        ttk.Button(controls, width=5,text='Apply', command=lambda k=key: adjust(k, None)).grid(row=row, column=5)
        for col, (label, delta) in enumerate((('−', -1), ('0', 0), ('+', 1)), 2):
            ttk.Button(controls, text=label, width=2, command=lambda k=key,d=delta: adjust(k,d)).grid(row=row,column=col)
    staged = {}
    for i,(pin,_) in enumerate(JOINTS,1):
        staged[pin] = tk.IntVar(value=centers[pin])
        label = tk.Label(cards[pin],bg='#16283a',fg='#ffbc65',text=f'Neutral ADC  ·  {centers[pin]}'); label.pack(side='bottom')
        dials[pin].pack(fill='both',expand=True)
        def refresh(*_, p=pin, widget=label):
            dials[p].center = staged[p].get(); dials[p].draw()
            widget.configure(text=f'Neutral ADC  ·  {staged[p].get()}')
        staged[pin].trace_add('write',refresh)
    def persist():
        nonlocal active
        cancel_restore()
        if failed or job is not None: return
        print(f'Save requested: wrist D43={entries["D43"].get()!r}, '
              f'mode={"manual" if manual else "monitor"}, Uno ready={input_ready}, '
              f'Mega ready={ready}, input age={monotonic()-last_frame:.2f}s', flush=True)
        if not manual and (not input_ready or monotonic()-last_frame > .35):
            status.set('Not saved · connect the Uno to capture pot neutrals'); return
        try:
            pot_result = 'captured'
            try:
                if not input_ready or monotonic()-last_frame > .35:
                    raise ValueError('no fresh Uno telemetry')
                measured = stationary_centers(samples)
            except ValueError as exc:
                # A rejected neutral must not erase the last good calibration
                # or prevent an independently validated servo preset save.
                measured = read_config()[0]
                pot_result = 'unchanged: ' + calibration_error(exc)
            angles = validate_servos({k:int(entry.get()) for k,entry in entries.items()})
            bands = validate_bands({k:entry.get() for k,entry in band_entries.items()})
            for k, angle in angles.items():
                check_target(k, angle, bands)
        except (ValueError, OSError) as exc:
            status.set(f'Nothing applied or saved · {calibration_error(exc)}'); return
        pending_moves = [k for k in angles if k != 'RS00' and angles[k] != values[k].get()]
        if not args.slave and pending_moves and not ready:
            status.set('Nothing applied or saved · Mega preview is not ready'); return
        if not args.slave and angles['RS00'] != values['RS00'].get():
            snapshot = [v.get() for v in (*entries.values(), *band_entries.values())]
            def resume():
                values['RS00'].set(angles['RS00'])
                if snapshot != [v.get() for v in (*entries.values(), *band_entries.values())]:
                    status.set('RS00 command acknowledged; edits changed · not saved'); return
                persist()
            request_rs(angles['RS00'], resume)
            return
        if pending_moves and not args.slave:
            if not ready:
                status.set('Nothing applied or saved · Mega preview is not ready'); return
            try:
                for k in pending_moves:
                    cmd = f'J{k[1:]}{angles[k]:03d}'.encode()
                    exchange(cmd, cmd)
                    active = True
                    values[k].set(angles[k])
            except (OSError, RuntimeError) as exc:
                fail(f'Not saved · batch interrupted; some joints may have moved: {exc}'); return
        try:
            if args.slave: slave_config(args.slave, [measured, angles, bands])
            else: save_gui(measured, servos=angles, bands=bands)
            if read_config() != (measured, angles, bands):
                raise ValueError('Calibration read-back does not match the requested settings')
        except (ValueError, OSError) as exc:
            fail(f'Cannot save calibration: {calibration_error(exc)}')
            messagebox.showerror('Cannot save calibration', calibration_error(exc)); return
        for pin,v in measured.items(): staged[pin].set(v)
        saved_bands.update(bands)
        for k,v in bands.items(): band_entries[k].set(v)
        for k,v in angles.items(): values[k].set(v); entries[k].set(str(v))
        status.set(f'Wrist D43: {angles["D43"]}° saved and verified · pot neutrals {pot_result}')
    ttk.Label(panel, text='−/+ : 1 degree     0 : restore factory neutral').grid(row=9,columnspan=5,pady=8)
    if not args.slave: ttk.Button(header, text='Release servos', command=lambda: release() and status.set('Release requested')).grid(row=2,column=0,sticky='w')
    ttk.Button(panel, text='Save presets and pot neutrals' if args.slave else 'Apply edits, capture pot neutrals and save', command=persist).grid(row=7,column=0,columnspan=9,pady=4)
    ttk.Label(panel, textvariable=status).grid(row=8,columnspan=5,pady=6)
    for var in (*entries.values(), *band_entries.values()):
        var.trace_add('write', cancel_restore)
    root.after_idle(connect)
    root.after(150, heartbeat)
    try: root.mainloop()
    finally:
        release()
        pool.shutdown(wait=True)
        if uno: uno.close()
        if port: port.close()


if __name__ == '__main__':
    main()