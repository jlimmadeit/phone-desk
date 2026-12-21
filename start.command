#!/bin/sh
set -eu
cd "$(dirname "$0")"
py=
for candidate in .venv/bin/python "$HOME/iphone-station/.venv/bin/python" python3; do
  if "$candidate" -c 'import aiohttp,PIL,dotenv,certifi,server.coredevice; from importlib.metadata import version; assert version("pymobiledevice3")=="11.3.1"' 2>/dev/null; then
    py="$candidate"
    break
  fi
done
if [ -z "$py" ]; then
  echo 'Phone Desk needs Python 3.11+ with the packages in requirements.txt. Check your .venv.' >&2
  exit 1
fi
if [ ! -x build/phone-capture ] || [ capture/main.swift -nt build/phone-capture ]; then ./build-capture.sh; fi
exec "$py" serve.py
