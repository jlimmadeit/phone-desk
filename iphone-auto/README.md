# USB iPhone capture and touch

Connect one unlocked iPhone directly with a USB data cable. Accept the Trust prompt and confirm the phone appears in Finder.

## AVFoundation screen capture

```sh
mkdir -p .build
swiftc -module-cache-path "$PWD/.build/cache" mirror.swift -o .build/iphone-mirror
.build/iphone-mirror --list
.build/iphone-mirror 'CAPTURE_DEVICE_ID'
```

Use the capture ID from `--list`. The native preview opens a macOS window and prints frame counts, presentation timestamps, and pixel hashes to stderr. Swipe between Home Screen pages on the physical phone to verify the preview updates.

## Universal HID touch

Enable Developer Mode and use the device's matching Developer Disk Image for RSD developer services. Use the full hardware UDID from `usbmux list` for the touch probe.

```sh
.venv/bin/python -m pip install -r requirements-touch.txt
.venv/bin/python -m pymobiledevice3 usbmux list
.venv/bin/python probe_hid.py 'FULL_HARDWARE_UDID'
```

The probe checks the service advertisement over the paired USB tunnel and requests the registered surfaces from Universal HID. Choose a harmless target on the physical screen and run the probe with `--tap X Y` once. The coordinates span 0 to 65535 on each axis. Confirm the response on the physical screen.

In 11.3.1, `touch_session` calls `DisplayService.start_video_stream` for authorization before it opens Universal HID. If the traceback shows 9021 from that call, record it against DisplayService's `com.apple.coredevice.action.mediastreamstart` operation. Service discovery and the HID surface query are separate operations. The probe preserves the package's authorization flow and stops if setup fails.
