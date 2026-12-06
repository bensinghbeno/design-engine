"""Check the USB serial adapter and motor separately, without commanding motion."""

import argparse

from control import Link, identifier


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", help="Use this serial port instead of auto-detecting CH340")
    parser.add_argument("--motor-id", type=identifier, action="append",
                        help="CAN ID to query (repeatable; default: 127 then 1)")
    parser.add_argument("--baud", type=int, default=921600)
    args = parser.parse_args(argv)
    ids = args.motor_id or [127, 1]
    if 253 in ids or args.baud <= 0:
        parser.error("Motor ID must differ from host ID 253; baud must be positive")

    try:
        import serial
        from serial.tools import list_ports
    except ImportError:
        print("Controller: not checked (install pyserial).\nMotor: not checked.")
        return 2

    port = args.port
    try:
        if not port:
            matches = [p.device for p in list_ports.comports()
                       if (p.vid, p.pid) == (0x1A86, 0x7523)]
            if len(matches) != 1:
                detail = ("multiple CH340 ports: " + ", ".join(matches) if matches
                          else "no CH340 USB serial port found")
                print(f"Controller: {detail}; use --port to select a port.\nMotor: not checked.")
                return 2
            port = matches[0]
        with serial.Serial(port, args.baud, timeout=0.02, write_timeout=0.2, exclusive=True) as device:
            print(f"Controller: serial port {port} opened at {args.baud} baud.")
            for motor_id in dict.fromkeys(ids):
                try:
                    mode = Link(device, motor_id, 253).read(0x7005, "B")
                except TimeoutError:
                    print(f"Motor ID {motor_id}: no matching reply.")
                    continue
                except RuntimeError as error:
                    print(f"Motor ID {motor_id}: responded with an error: {error}.")
                    return 1
                print(f"Motor ID {motor_id}: connected (mode register = {mode}).")
                return 0
            return 1
    except (OSError, ValueError) as error:
        print(f"Controller: serial access failed: {error}\nMotor: connection not verified.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())