"""Serve one AVFoundation USB capture and its HID controls on loopback."""

import argparse
import json
import re
import struct
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Condition, Lock, Thread

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture_id")
    parser.add_argument("udid")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not re.fullmatch(r"(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{16}|[0-9a-fA-F]{40})", args.udid):
        parser.error("Use the full hardware UDID from usbmux list.")
    if not 1 <= args.port <= 65535:
        parser.error("Use a port from 1 to 65535.")

    host = f"127.0.0.1:{args.port}"
    origin = f"http://{host}"
    captures = Condition()
    touch = Lock()
    latest = None
    finished = False
    page = (ROOT / "browser_control.html").read_bytes()

    def read_frames(stream):
        nonlocal latest, finished
        try:
            while len(header := stream.read(4)) == 4:
                size, = struct.unpack(">I", header)
                if not 0 < size <= 16 * 1024 * 1024:
                    break
                frame = stream.read(size)
                if len(frame) != size:
                    break
                with captures:
                    latest = frame
                    captures.notify_all()
        finally:
            with captures:
                finished = True
                captures.notify_all()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers.get("Host") != host:
                return self.send_error(403)
            if self.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.send_header("X-Frame-Options", "DENY")
                self.end_headers()
                self.wfile.write(page)
                return
            if self.path != "/screen":
                return self.send_error(404)
            with captures:
                captures.wait_for(lambda: latest is not None or finished, timeout=90)
                ready = latest is not None and not finished
            if not ready:
                return self.send_error(503, "AVFoundation capture is unavailable")
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            previous = None
            try:
                while True:
                    with captures:
                        captures.wait_for(lambda: latest is not previous or finished)
                        if finished:
                            break
                        previous = latest
                    self.wfile.write(f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(previous)}\r\n\r\n".encode())
                    self.wfile.write(previous)
                    self.wfile.write(b"\r\n")
            except (BrokenPipeError, ConnectionResetError):
                return

        def do_POST(self):
            if self.headers.get("Host") != host or self.headers.get("Origin") != origin:
                return self.send_error(403)
            lengths = {"/tap": 2, "/swipe": 4}
            if self.path not in lengths:
                return self.send_error(404)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 128 or self.headers.get_content_type() != "application/json":
                    raise ValueError
                self.connection.settimeout(5)
                points = json.loads(self.rfile.read(size))
                self.connection.settimeout(None)
                if not isinstance(points, list) or len(points) != lengths[self.path] or any(
                    type(value) is not int or not 0 <= value <= 65535 for value in points
                ):
                    raise ValueError
            except (ValueError, TimeoutError):
                return self.send_error(400, "Invalid gesture coordinates")
            if not touch.acquire(blocking=False):
                return self.send_error(409, "A gesture is already in progress")
            try:
                result = subprocess.run(
                    [sys.executable, str(ROOT / "probe_hid.py"), args.udid, "--" + self.path[1:], *map(str, points)],
                    capture_output=True, text=True, timeout=75,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                print(error, file=sys.stderr)
                return self.send_error(502, "HID probe could not complete")
            finally:
                touch.release()
            if result.returncode:
                print(result.stderr, file=sys.stderr)
                return self.send_error(502, "HID probe failed. See the server terminal.")
            self.send_response(204)
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        try:
            capture = subprocess.Popen([ROOT / ".build/iphone-mirror", "--mjpeg", args.capture_id], stdout=subprocess.PIPE)
        except OSError as error:
            parser.exit(1, f"Build the capture tool first: {error}\n")
        reader = Thread(target=read_frames, args=(capture.stdout,), daemon=True)
        reader.start()
        print(origin, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if capture.poll() is None:
                capture.terminate()
            try:
                capture.wait(timeout=5)
            except subprocess.TimeoutExpired:
                capture.kill()
                capture.wait()
            reader.join()
            capture.stdout.close()


if __name__ == "__main__":
    main()
