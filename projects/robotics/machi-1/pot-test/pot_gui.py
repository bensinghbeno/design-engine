"""Live Mega potentiometer dashboard. Requires Tkinter and pyserial."""

import math
from time import monotonic
import tkinter as tk
from tkinter import ttk

import serial
from serial.tools.list_ports import comports


PINS = ('A0', 'A1', 'A4', 'A8', 'A12', 'A5')
JOINTS = (('A0', 'Shoulder pitch'), ('A4', 'Shoulder roll'), ('A8', 'Elbow pitch'),
          ('A12', 'Elbow yaw'), ('A1', 'Elbow roll'), ('A5', 'Wrist pitch'))
BG = '#162538'
ACCENT = '#55dfc2'
DIAL_SCALE = 3


class Dial(tk.Canvas):
    def __init__(self, parent, pin):
        super().__init__(parent, width=220 * DIAL_SCALE, height=188 * DIAL_SCALE, bg=BG, highlightthickness=0)
        title = self.create_text(110, 20, text=pin, fill='white', font=('TkDefaultFont', -12, 'bold'))
        self.create_arc(47, 42, 173, 168, start=-45, extent=270, style='arc', outline='#698197', width=4)
        for i in range(9):
            self.create_line(*self.point(i / 8, 54), *self.point(i / 8, 61), fill='white')
        self.needle = self.create_line(110, 105, 110, 105, fill=ACCENT, width=4)
        self.create_oval(105, 100, 115, 110, fill=ACCENT, outline='')
        self.value = self.create_text(110, 169, text='—', fill='white', font=('TkDefaultFont', 13))
        self.scale('all', 0, 0, DIAL_SCALE, DIAL_SCALE)
        # Canvas scaling moves coordinates but leaves fonts and strokes unchanged.
        for item in self.find_all():
            if self.type(item) == 'text':
                family, size, *style = self.tk.splitlist(self.itemcget(item, 'font'))
                self.itemconfigure(item, font=(family, int(size) * DIAL_SCALE, *style))
            else:
                self.itemconfigure(item, width=float(self.itemcget(item, 'width')) * DIAL_SCALE)
        size = 12 * DIAL_SCALE
        while size > 1:
            left, top, right, bottom = self.bbox(title)
            if left >= 8 * DIAL_SCALE and right <= 212 * DIAL_SCALE and top >= 0 and bottom < 42 * DIAL_SCALE:
                break
            size -= 1
            self.itemconfigure(title, font=('TkDefaultFont', -size, 'bold'))

    @staticmethod
    def point(fraction, radius):
        angle = math.radians(225 - 270 * fraction)
        return 110 + radius * math.cos(angle), 105 - radius * math.sin(angle)

    def update_value(self, raw=None):
        end = self.point(raw / 1023, 51) if raw is not None else (110, 105)
        self.coords(self.needle, *(v * DIAL_SCALE for v in (110, 105, *end)))
        self.itemconfigure(self.value, text=f'{raw} / 1023' if raw is not None else '—')


def main():
    root = tk.Tk()
    root.title('Potentiometer monitor')
    bar = ttk.Frame(root, padding=8)
    bar.pack(fill='x')
    ttk.Label(bar, text='Serial port').pack(side='left')
    ports = ttk.Combobox(bar, postcommand=lambda: ports.configure(values=[p.device for p in comports()]))
    ports.pack(side='left', padx=8)
    ports.set('/dev/ttyACM0')
    status = tk.StringVar(value='Disconnected')
    waiting = 'Gripper switch · D8: waiting for input'
    switch = tk.StringVar(value=waiting)
    tk.Label(root, textvariable=switch, anchor='w', padx=12, pady=6,
             bg=BG, fg=ACCENT, font=('TkDefaultFont', -20, 'bold')).pack(fill='x')
    panel = ttk.Frame(root, padding=4)
    panel.pack()
    dials = {}
    for i, (pin, joint) in enumerate(JOINTS):
        dials[pin] = Dial(panel, f'{joint} · {pin}')
        dials[pin].grid(row=i // 3, column=i % 3, padx=3, pady=3)
    ttk.Label(root, textvariable=status, padding=6).pack(anchor='w')
    port = None
    pending = b''
    last_sample = next_request = 0.0

    def disconnect(message='Disconnected'):
        nonlocal port, pending
        if port is not None:
            port.close()
        port, pending = None, b''
        switch.set(waiting)
        for dial in dials.values():
            dial.update_value()
        button.configure(text='Connect')
        status.set(message)

    def toggle():
        nonlocal port, last_sample, next_request
        if port is not None:
            disconnect()
            return
        try:
            port = serial.Serial(ports.get().strip(), 115200, timeout=0, exclusive=True)
        except (OSError, ValueError) as exc:
            status.set(str(exc))
            return
        button.configure(text='Disconnect')
        last_sample = monotonic()
        next_request = last_sample + 2
        status.set('Waiting for pot readings…')

    def poll():
        nonlocal pending, last_sample, next_request
        if port is not None:
            try:
                lines = (pending + port.read(8192)).split(b'\n')
                pending = lines.pop()[-256:]
                for line in lines:
                    if line.strip() in (b'D8,0', b'D8,1'):
                        state = 'Pressed (LOW)' if line.strip() == b'D8,0' else 'Released (HIGH)'
                        switch.set(f'Gripper switch · D8: {state}')
                        continue
                    words = line.split()
                    if len(words) == 10 and words[0] == b'S00000000':
                        try:
                            values = list(map(int, words[1:7]))
                        except ValueError:
                            continue
                        if all(0 <= v <= 1023 for v in values):
                            for pin, value in zip(PINS, values):
                                dials[pin].update_value(value)
                            last_sample = monotonic()
                            status.set(f'Live · {port.port} · master-slave')
                        continue
                    fields = line.decode('ascii', 'replace').split(',')
                    if len(fields) != 9 or fields[1] not in dials:
                        continue
                    try:
                        raw = int(fields[2])
                    except ValueError:
                        continue
                    if 0 <= raw <= 1023:
                        dials[fields[1]].update_value(raw)
                        last_sample = monotonic()
                        next_request = last_sample + 2
                        status.set(f'Live · {port.port} · 115200 baud')
                now = monotonic()
                if now >= next_request:
                    port.write(b'S00000000\nG00000000\n')  # Read-only queries; ignored by pot-test.
                    next_request = now + 0.25
                if now - last_sample > 4:
                    switch.set(waiting)
                    status.set('No pot readings. Check the selected port and board firmware.')
            except OSError as exc:
                disconnect(str(exc))
        root.after(40, poll)

    button = ttk.Button(bar, text='Connect', command=toggle)
    button.pack(side='left')
    root.after_idle(toggle)
    root.after(40, poll)
    try:
        root.mainloop()
    finally:
        if port is not None:
            port.close()


if __name__ == '__main__':
    main()