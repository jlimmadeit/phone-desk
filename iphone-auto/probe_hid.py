"""Inspect the paired USB phone's advertised Universal HID service."""

import argparse
import asyncio
import re
from importlib.metadata import PackageNotFoundError, version

HID = "com.apple.coredevice.hid.universalhidservice"
DISPLAY = "com.apple.coredevice.displayservice"


async def probe(udid, tap, swipe):
    from pymobiledevice3.remote.core_device.hid_service import (
        TOUCHSCREEN_STATE_CONTACT,
        TOUCHSCREEN_STATE_RELEASE,
        UniversalHIDServiceService,
        touch_session,
    )
    from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel

    operation = "CoreDeviceProxy USB tunnel / Remote Service Discovery"
    tunnel = UserspaceRsdTunnel(serial=udid, remotepairing_fallback=False)
    try:
        rsd = await asyncio.wait_for(tunnel.aopen(), timeout=30)
        if rsd.udid.upper() != udid.upper():
            raise RuntimeError("RSD returned a different hardware UDID.")
        services = rsd.peer_info["Services"]
        print(f"iOS {rsd.product_version}")
        print(f"{DISPLAY}: {'advertised' if DISPLAY in services else 'absent'}")
        if HID not in services:
            raise RuntimeError(f"{HID} absent from RSD service list")
        print(f"{HID}: advertised")
        operation = f"{HID} / open RemoteXPC connection"
        async with asyncio.timeout(15):
            async with UniversalHIDServiceService(rsd) as hid:
                operation = f"{HID} / connectedServices"
                print(await hid.list_connected_services())
        if tap is not None or swipe is not None:
            start = tap if tap is not None else swipe[:2]
            end = start if swipe is None else swipe[2:]
            position = start
            operation = "touch_session setup (DisplayService media authorization, then Universal HID open)"
            async with asyncio.timeout(20):
                async with touch_session(rsd) as hid:
                    operation = f"{HID} / send_touchscreen CONTACT"
                    await hid.send_touchscreen(TOUCHSCREEN_STATE_CONTACT, *start)
                    try:
                        if swipe is None:
                            await asyncio.sleep(0.08)
                        else:
                            for step in range(1, 13):
                                await asyncio.sleep(0.02)
                                position = tuple(round(a + (b - a) * step / 12) for a, b in zip(start, end))
                                await hid.send_touchscreen(TOUCHSCREEN_STATE_CONTACT, *position)
                    finally:
                        operation = f"{HID} / send_touchscreen RELEASE"
                        await hid.send_touchscreen(TOUCHSCREEN_STATE_RELEASE, *position)
            print("Touch reports sent. Confirm the response on the physical phone.")
    except Exception as error:
        raise SystemExit(f"{operation}: {type(error).__name__}: {error!r}") from error
    finally:
        await tunnel.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("udid", help="Full USB hardware UDID")
    gestures = parser.add_mutually_exclusive_group()
    gestures.add_argument("--tap", nargs=2, type=int, metavar=("X", "Y"),
                          help="Send one tap at normalized coordinates in 0..65535")
    gestures.add_argument("--swipe", nargs=4, type=int, metavar=("X1", "Y1", "X2", "Y2"),
                          help="Send one swipe between normalized coordinates in 0..65535")
    args = parser.parse_args()
    if any(not 0 <= coordinate <= 65535 for coordinate in (args.tap or args.swipe or ())):
        parser.error("Gesture coordinates must be in 0..65535.")
    if not re.fullmatch(r"(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{16}|[0-9a-fA-F]{40})", args.udid):
        parser.error("Use the full hardware UDID.")
    try:
        installed = version("pymobiledevice3")
    except PackageNotFoundError:
        parser.exit(1, "Install requirements-touch.txt in the station virtual environment first.\n")
    if installed != "11.3.1":
        parser.exit(1, f"Expected pymobiledevice3 11.3.1, found {installed}.\n")
    asyncio.run(probe(args.udid, args.tap, args.swipe))
