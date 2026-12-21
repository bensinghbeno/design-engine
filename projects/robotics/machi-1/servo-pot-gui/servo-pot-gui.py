"""Live Mega PWM servo calibration; Save persists the displayed presets."""
import serial
import subprocess
from collections import deque
import sys
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'master-slave'))
from pot_centers import AXES, CONFIG, load_config, save, stationary_centers
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pot-test'))
from pot_gui import JOINTS, PINS
import math

PORT = '/dev/ttyACM0'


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
    root = tk.Tk()
    root.title('Pot and actuator neutral calibration')
    try:
        centers, saved = load_config()
    except (ValueError, OSError) as exc:
        messagebox.showerror('Cannot load calibration', str(exc)); root.destroy(); return
    root.configure(bg='#101e2d')
    header = tk.Frame(root,bg='#101e2d',padx=14,pady=8)
    header.pack(fill='x')
    tk.Label(header,text='Joint calibration',bg='#101e2d',fg='white',font=('TkDefaultFont',-23,'bold')).pack(side='left')
    switch = tk.StringVar(value='D8 gripper: —')
    tk.Label(header,textvariable=switch,bg='#101e2d',fg='#46ddc4').pack(side='right')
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
        tk.Label(card,text=f'{name}  ·  {pin}',bg='#16283a',fg='white',font=('TkDefaultFont',-17,'bold')).pack()
        dials[pin] = Gauge(card, centers[pin]); dials[pin].pack(fill='both',expand=True)
    values = {}
    entries = {}
    status = tk.StringVar(value='Compiling and flashing Mega firmware…')
    port = None
    ready = active = False
    def release():
        nonlocal active
        active = False
        if port and port.is_open:
            try: port.write(b'X\n')
            except OSError: pass
    def fail(message):
        nonlocal ready
        ready = False
        for pin in PINS:
            samples[pin].clear(); dials[pin].update_value()
        switch.set('D8 gripper: —')
        release()
        if port: port.close()
        status.set(message)
    def exchange(command, expected):
        port.write(command + b'\n')
        if port.readline().strip() != expected:
            raise RuntimeError('No valid Mega reply. Check port and install the live-preview firmware.')
    def probe():
        nonlocal ready, active
        try:
            port.reset_input_buffer(); exchange(b'V', b'PREVIEW1')
            exchange(b'P', b'P')  # Apply the five PWM neutrals compiled during startup.
            ready = active = True
            status.set('Mega ready · servos holding saved neutrals')
        except (OSError, RuntimeError) as exc: fail(str(exc))
    def connect():
        nonlocal port
        try:
            port = serial.Serial(PORT, 115200, timeout=.25, write_timeout=.2, exclusive=True)
            root.after(2500, probe)
        except OSError as exc: fail(str(exc))
    def heartbeat():
        if ready:
            try:
                if active: exchange(b'H', b'H')
                port.write(b'S00000000\nG00000000\n')
                fields = port.readline().split()
                if len(fields)!=10 or fields[0]!=b'S00000000': raise ValueError('Invalid pot snapshot')
                readings = list(map(int, fields[1:7]))
                if not all(0<=v<=1023 for v in readings): raise ValueError('Invalid ADC reading')
                state = port.readline().strip()
                if state not in (b'D8,0', b'D8,1'): raise ValueError('Invalid gripper reading')
                switch.set('D8 gripper: ' + ('Pressed (LOW)' if state==b'D8,0' else 'Released (HIGH)'))
                for pin,v in zip(PINS, readings):
                    samples[pin].append(v); dials[pin].update_value(v)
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
            if not ready:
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
            tk.Label(card,text=f'{name} · D8 switch',bg='#16283a',fg='white').pack()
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
        if not ready: return
        try: measured = stationary_centers(samples)
        except ValueError as exc:
            status.set(str(exc)); return
        for pin,v in measured.items(): staged[pin].set(v)
        status.set('Pot neutrals captured · not yet saved')
    ttk.Button(panel,text='Capture pot neutrals',command=capture).grid(row=7,column=6,columnspan=3)
    def persist():
        if not ready:
            status.set('Not saved · connect the Mega to capture pot neutrals'); return
        if any(entries[k].get() != str(v.get()) for k,v in values.items()):
            messagebox.showwarning('Unapplied edit', 'Click Apply for each manually edited angle before saving.'); return
        try:
            measured = stationary_centers(samples)
            save(measured, servos={k:v.get() for k,v in values.items()})
        except (ValueError, OSError) as exc:
            messagebox.showerror('Cannot save calibration', str(exc)); return
        for pin,v in measured.items(): staged[pin].set(v)
        status.set('Saved · captured pot neutrals and applied servo presets')
    ttk.Label(panel, text='−/+ : 1 degree     0 : restore factory neutral').grid(row=9,columnspan=5,pady=8)
    ttk.Button(panel, text='Release servos', command=lambda: (release(), status.set('Servos released'))).grid(row=7,column=0)
    ttk.Button(panel, text='Save pots + servos', command=persist).grid(row=7,column=1,columnspan=4)
    ttk.Label(panel, textvariable=status).grid(row=8,columnspan=5,pady=6)
    def flash():
        flags = ' '.join(f'-DNEUTRAL_{pin}={deg}' for pin, deg in saved.items() if pin != 'RS00')
        try:
            if subprocess.run(['fuser', PORT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                fail('Mega is busy. Close the bridge or serial monitor and relaunch.'); return
            upload = subprocess.Popen(['arduino-cli', 'compile', '--fqbn', 'arduino:avr:mega',
                                       '--build-property', 'compiler.cpp.extra_flags=' + flags,
                                       '--upload', '--verify', '--port', PORT, str(CONFIG.parent)])
        except OSError as exc:
            fail(str(exc)); return
        def finish():
            result = upload.poll()
            if result is None:
                root.after(100, finish)
            elif result:
                fail(f'Firmware upload failed ({result}). Check terminal output and relaunch.')
            else:
                status.set('Firmware verified · connecting to Mega…')
                connect()
        finish()
    root.after_idle(flash)
    root.after(150, heartbeat)
    try: root.mainloop()
    finally:
        release()
        if port: port.close()


if __name__ == '__main__':
    main()