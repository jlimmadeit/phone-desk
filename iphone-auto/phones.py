"""Run a CoreDevice viewer in the foreground. Stop it with Ctrl-C."""

import argparse
import os
import re
from pathlib import Path

PORTS = {"A": 9101, "B": 9102}
ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("slot", choices=PORTS)
    parser.add_argument("udid", help="Full hardware UDID of the USB iPhone")
    args = parser.parse_args()
    if not re.fullmatch(r"(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{16}|[0-9a-fA-F]{40})", args.udid):
        parser.error("Enter the full hardware UDID shown by usbmux list.")

    python = ROOT / ".venv/bin/python"
    port = str(PORTS[args.slot])
    print(f"Starting phone {args.slot} at http://127.0.0.1:{port}/. Stop with Ctrl-C.", flush=True)
    try:
        os.execv(python, [
            str(python), "-m", "pymobiledevice3", "developer", "core-device",
            "display", "serve-web", "--userspace", "--udid", args.udid,
            "--bind", "127.0.0.1", "--http-port", port,
        ])
    except OSError as error:
        parser.exit(1, f"Could not start the station virtual environment: {error}\n")


if __name__ == "__main__":
    main()
