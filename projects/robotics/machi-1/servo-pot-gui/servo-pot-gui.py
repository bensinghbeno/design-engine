"""Uno input calibration with optional, explicitly connected Mega servo preview."""
import serial
import argparse
from uno_udp import LocalReceiver, wifi_ipv4, HOST, DEFAULT_PORT
from time import monotonic
from collections import deque
import sys
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'master-slave'))
from pot_centers import AXES, load_config, save, stationary_centers
import math

# Calibration keys are legacy Mega pins; Uno telemetry is in joint order.
JOINTS = (('A0','Shoulder pitch'), ('A4','Shoulder roll'), ('A8','Elbow pitch'),
          ('A12','Elbow yaw'), ('A1','Elbow roll'), ('A5','Wrist pitch'))
PINS = tuple(pin for pin, _ in JOINTS)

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument('--uno-port', default='/dev/ttyACM0')
    inputs.add_argument('--udp-port', type=int, help='Receive Uno snapshots on localhost instead of opening USB')
    parser.add_argument('--mega-port', help='Optional Mega running preview firmware (no upload)')
    inputs.add_argument('--wifi', action='store_true', help='Listen on Wi-Fi for Uno telemetry (UDP 45715)')
    args = parser.parse_args()
    wifi = wifi_ipv4()
    if args.wifi:
        if not wifi: parser.error('No active Wi-Fi IPv4 address found')
        args.udp_port = DEFAULT_PORT
    if args.udp_port is not None and not 1 <= args.udp_port <= 65535:
        parser.error('Invalid UDP port')
    if not args.udp_port and args.mega_port and Path(args.mega_port).resolve() == Path(args.uno_port).resolve():
        parser.error('Uno and Mega must use different ports')
    root = tk.Tk()
    root.title('Pot and actuator neutral calibration')
    try:
        centers, saved = load_config()
    except (ValueError, OSError) as exc:
        messagebox.showerror('Cannot load calibration', str(exc)); root.destroy(); return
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
        dials[pin] = Gauge(card, centers[pin]); dials[pin].pack(fill='both',expand=True)
    values = {}
    entries = {}
    status = tk.StringVar(value='Waiting for Uno telemetry…')
    uno = None
    last_frame = monotonic()
    pending = bytearray()
    input_ready = False
    port = None
    ready = active = False
    udp_firmware = False
    latest_snapshot = None
    manual = False
    neutral_snapshot = ('U'+''.join(f'{centers[p]:04d}' for p in PINS)+'1\n').encode()
    def toggle_mode():
        nonlocal manual, input_ready, latest_snapshot, last_frame, uno
        release()
        manual = not manual
        input_ready = False
        latest_snapshot = None
        pending.clear()
        for pin in PINS:
            samples[pin].clear(); dials[pin].update_value()
        if uno: uno.close()
        if not manual:
            try: uno = LocalReceiver(args.udp_port, wifi if args.wifi else HOST)
            except OSError as exc: fail(str(exc)); return
        last_frame = monotonic()
        switch.set('D2 gripper: —')
        badge.configure(text='MANUAL' if manual else 'WAITING',bg='#91caff' if manual else '#facc15')
        mode_button.configure(text='Switch to Wi-Fi mode' if manual else 'Switch to manual mode')
        status.set('Manual preview · use Apply or +/−' if manual else 'Waiting for Uno telemetry…')
    mode_button = ttk.Button(header,text='Switch to manual mode',command=toggle_mode)
    if args.udp_port and args.mega_port: mode_button.grid(row=2,column=1)
    def release():
        nonlocal active
        active = False
        if port and port.is_open:
            try: port.write(b'X\n')
            except OSError: pass
    def fail(message):
        nonlocal ready, input_ready
        input_ready = False
        badge.configure(text='WAITING',bg='#facc15')
        ready = False
        for pin in PINS:
            samples[pin].clear(); dials[pin].update_value()
        switch.set('D2 gripper: —')
        if uno: uno.close()
        release()
        if port: port.close()
        status.set(message)
    def exchange(command, expected):
        if udp_firmware:
            if not manual and (latest_snapshot is None or monotonic()-last_frame > .35):
                raise RuntimeError('No fresh Uno input for Mega preview')
            port.write(neutral_snapshot if manual else latest_snapshot)
            if port.readline().strip() != b'U':
                raise RuntimeError('Mega did not acknowledge Uno inputs')
        port.write(command + b'\n')
        if port.readline().strip() != expected:
            raise RuntimeError('No valid Mega reply. Check port and install the live-preview firmware.')
    def probe():
        nonlocal ready, udp_firmware
        if not port.is_open: return
        if not manual and not input_ready:
            root.after(150, probe); return
        try:
            port.reset_input_buffer()
            try: exchange(b'V', b'PREVIEW1')
            except RuntimeError:
                if udp_firmware: raise
                udp_firmware = True
                root.after(175, probe); return
            ready = True
            status.set('Mega preview ready · Apply to move a servo')
        except (OSError, RuntimeError) as exc: fail(str(exc))
    def connect():
        nonlocal port, uno, last_frame
        try:
            if args.udp_port:
                uno = LocalReceiver(args.udp_port, wifi if args.wifi else HOST)
            else:
                uno = serial.Serial(args.uno_port, 115200, timeout=0, exclusive=True)
            last_frame = monotonic()
            if args.mega_port:
                port = serial.Serial(args.mega_port, 115200, timeout=.25, write_timeout=.2, exclusive=True)
                root.after(2500, lambda: probe() if port.is_open else None)
        except OSError as exc: fail(str(exc))
    def heartbeat():
        nonlocal input_ready, last_frame, latest_snapshot
        if manual:
            if ready and active:
                try: exchange(b'H', b'H')
                except (RuntimeError, OSError) as exc: fail(str(exc))
        elif uno and uno.is_open:
            try:
                pending.extend(uno.read(4096))
                while b'\n' in pending:
                    line, _, tail = pending.partition(b'\n'); pending[:] = tail
                    try: readings, state = parse_uno(bytes(line))
                    except ValueError:
                        if input_ready: raise
                        continue  # Port may open mid-frame.
                    if not input_ready:
                        badge.configure(text='CONNECTED',bg='#4ade80')
                        status.set('Uno inputs live')
                    input_ready = True; last_frame = monotonic()
                    latest_snapshot = ('U'+''.join(f'{readings[p]:04d}' for p in PINS)+str(state)+'\n').encode()
                    switch.set('D2 gripper: ' + ('Pressed (LOW)' if state==0 else 'Released (HIGH)'))
                    for pin,v in readings.items():
                        samples[pin].append(v); dials[pin].update_value(v)
                if len(pending)>512 or monotonic()-last_frame > (1 if input_ready else float('inf') if args.udp_port else 5):
                    if not args.udp_port: raise ValueError('No fresh Uno telemetry · check port and relaunch')
                    release(); pending.clear(); input_ready = False; latest_snapshot = None
                    for pin in PINS:
                        samples[pin].clear(); dials[pin].update_value()
                    badge.configure(text='WAITING',bg='#facc15'); switch.set('D2 gripper: —')
                    status.set('Waiting for Uno telemetry…')
                if ready and active:
                    if monotonic()-last_frame > .35: release()
                    else: exchange(b'H', b'H')
            except (ValueError, OSError, RuntimeError) as exc: fail(str(exc))
        root.after(150, heartbeat)
    def adjust(key, delta):
        nonlocal active
        _, default, low, high = AXES[key]
        if delta is None:
            try:
                angle = int(entries[key].get())
                if not low <= angle <= high: raise ValueError
            except ValueError:
                status.set(f'{key}: enter a whole number from {low} to {high}°'); return
        else:
            angle = default if delta == 0 else min(high, max(low, values[key].get() + delta))
        if key != 'RS00':
            if not ready or not (manual or input_ready):
                status.set('Live adjustment needs Uno input and --mega-port')
                return
            cmd = f'J{key[1:]}{angle:03d}'.encode()
            try: exchange(cmd, cmd)
            except (OSError, RuntimeError) as exc: fail(str(exc)); return
            active = True
        values[key].set(angle)
        entries[key].set(str(angle))
        status.set(f'{key}: {angle}° · ' + ('preset only (CAN motor)' if key=='RS00' else 'live · unsaved'))
    for row, (key, (name, default, low, high)) in enumerate(AXES.items(), 1):
        if key in ('D38', 'D40'):
            card = tk.Frame(panel,bg='#16283a',padx=5,pady=3)
            card.grid(row=6,column=0 if key=='D38' else 5,columnspan=4,sticky='ew')
            tk.Label(card,text=f'{name} · D2 switch',bg='#16283a',fg='white').pack()
        else:
            card = cards[JOINTS[row-1][0]]
        tk.Label(card,text=f'{key}   ·   {low}…{high}°' + ('   ·   preset only' if key=='RS00' else ''),bg='#16283a',fg='#c3d4de').pack()
        controls = tk.Frame(card,bg='#16283a'); controls.pack(pady=3)
        values[key] = tk.IntVar(value=saved[key])
        entries[key] = tk.StringVar(value=str(saved[key]))
        entry = ttk.Entry(controls, textvariable=entries[key], width=5, justify='center')
        entry.grid(row=row, column=1)
        ttk.Button(controls, width=5,text='Apply', command=lambda k=key: adjust(k, None)).grid(row=row, column=5)
        for col, (label, delta) in enumerate((('−', -1), ('0', 0), ('+', 1)), 2):
            ttk.Button(controls, text=label, width=2, command=lambda k=key,d=delta: adjust(k,d)).grid(row=row,column=col)
    staged = {}
    for i,(pin,_) in enumerate(JOINTS,1):
        staged[pin] = tk.IntVar(value=centers[pin])
        label = tk.Label(cards[pin],bg='#16283a',fg='#ffbc65',text=f'Neutral ADC  ·  {centers[pin]}'); label.pack()
        def refresh(*_, p=pin, widget=label):
            dials[p].center = staged[p].get(); dials[p].draw()
            widget.configure(text=f'Neutral ADC  ·  {staged[p].get()}')
        staged[pin].trace_add('write',refresh)
    def capture():
        if not input_ready: return
        try: measured = stationary_centers(samples)
        except ValueError as exc:
            status.set(str(exc)); return
        for pin,v in measured.items(): staged[pin].set(v)
        status.set('Pot neutrals captured · not yet saved')
    ttk.Button(panel,text='Capture pot neutrals',command=capture).grid(row=7,column=6,columnspan=3)
    def persist():
        if not manual and not input_ready:
            status.set('Not saved · connect the Uno to capture pot neutrals'); return
        if any(entries[k].get() != str(v.get()) for k,v in values.items()):
            messagebox.showwarning('Unapplied edit', 'Click Apply for each manually edited angle before saving.'); return
        try:
            measured = load_config()[0] if manual else stationary_centers(samples)
            save(measured, servos={k:v.get() for k,v in values.items()})
        except (ValueError, OSError) as exc:
            messagebox.showerror('Cannot save calibration', str(exc)); return
        for pin,v in measured.items(): staged[pin].set(v)
        status.set('Saved servo presets · pot calibration unchanged' if manual else 'Saved · captured pot neutrals and applied servo presets')
    ttk.Label(panel, text='−/+ : 1 degree     0 : restore factory neutral').grid(row=9,columnspan=5,pady=8)
    ttk.Button(panel, text='Release servos', command=lambda: (release(), status.set('Servos released'))).grid(row=7,column=0)
    ttk.Button(panel, text='Save pots + servos', command=persist).grid(row=7,column=1,columnspan=4)
    ttk.Label(panel, textvariable=status).grid(row=8,columnspan=5,pady=6)
    root.after_idle(connect)
    root.after(150, heartbeat)
    try: root.mainloop()
    finally:
        release()
        if uno: uno.close()
        if port: port.close()


if __name__ == '__main__':
    main()