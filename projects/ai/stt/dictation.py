#!/usr/bin/env python3
"""Control this workspace's dictation without VS Code tasks (Linux/X11)."""
import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
APP = ROOT / "nerd-dictation" / "nerd-dictation"
MODEL = APP.parent / "vosk-model-small-en-us-0.15"
STATE = Path.home() / ".cache" / ("stt-" + hashlib.sha256(str(ROOT).encode()).hexdigest()[:12])
MICS = {
    "desktop": "alsa_input.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.HiFi__hw_sofhdadsp_6__source",
    "shokz": "bluez_source.C0_86_B3_60_90_1D.headset_head_unit",
}


def processes():
    """Match only this installation, including instances started by old tasks."""
    found = []
    for directory in Path("/proc").iterdir():
        if not directory.name.isdigit():
            continue
        try:
            if directory.stat().st_uid != os.getuid():
                continue
            args = (directory / "cmdline").read_bytes().decode().split("\0")
            cwd = (directory / "cwd").resolve()
            for index in range(len(args) - 1):
                if len(args) > index + 1 and args[index + 1] == "begin":
                    if args[index] and (cwd / args[index]).resolve() == APP:
                        found.append(int(directory.name))
                        break
        except (OSError, UnicodeError):
            continue
    return found


def stop():
    pids = processes()
    if not pids:
        print("Dictation is already stopped.")
        return
    # Stop the recorder too, including children of instances started by old tasks.
    children = []
    for pid in pids:
        try:
            children.extend(int(p) for p in Path("/proc/{}/task/{}/children".format(pid, pid)).read_text().split())
        except OSError:
            pass
    for pid in pids + children:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 3
    while processes() and time.monotonic() < deadline:
        time.sleep(0.05)
    for pid in processes():
        os.kill(pid, signal.SIGKILL)
    print("Dictation stopped (unfinished speech discarded).")


def start(args):
    if processes():
        print("Dictation is already running. Stop it before switching microphones.")
        return
    if not MODEL.is_dir() or not APP.is_file():
        raise RuntimeError("Dictation installation or model is missing.")
    sources = subprocess.check_output(["pactl", "list", "short", "sources"], text=True)
    if MICS[args.mic] not in [line.split("\t")[1] for line in sources.splitlines()]:
        raise RuntimeError("Selected microphone is unavailable: " + args.mic)
    command = [sys.executable, "-u", str(APP), "begin", "--config=",
               "--cookie=" + str(STATE / "session.cookie"),
               "--vosk-model-dir=" + str(MODEL),
               "--pulse-device-name=" + MICS[args.mic],
               "--sample-rate=16000", "--continuous", "--verbose=1"]
    if args.no_type:
        command.append("--output=STDOUT")
    log_path = STATE / "dictation.log"
    with log_path.open("w") as log:
        process = subprocess.Popen(command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Dictation exited. See " + str(log_path))
        if "Model loaded." in log_path.read_text():
            print("Dictation started using {} (PID {}).".format(args.mic, process.pid))
            print("Typing disabled for testing." if args.no_type else
                  "Focus the chat input before speaking. No automatic Send/Enter.")
            print("Log: " + str(log_path))
            return
        time.sleep(0.1)
    stop()
    raise RuntimeError("Model did not load within 20 seconds. See " + str(log_path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop", "status"))
    parser.add_argument("--mic", choices=MICS, default="desktop")
    parser.add_argument("--no-type", action="store_true", help="recognize to the log instead of typing")
    args = parser.parse_args()
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / "control.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "start":
            start(args)
        elif args.action == "stop":
            stop()
        else:
            pids = processes()
            print("Running: " + ", ".join(map(str, pids)) if pids else "Dictation is stopped.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)