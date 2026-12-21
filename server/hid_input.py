"""Dispatch one browser gesture through the selected phone's paired tunnel."""
import asyncio
import logging
import os
import sys
import time
from urllib.parse import quote

import aiohttp

from pymobiledevice3.exceptions import ConnectionTerminatedError, StreamClosedError, TunneldConnectionError
from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel
from pymobiledevice3.remote.core_device.hid_service import (
    HID_BUTTON_STATE_DOWN, HID_BUTTON_STATE_UP, IndigoHIDService,
    TOUCHSCREEN_STATE_CONTACT, TOUCHSCREEN_STATE_RELEASE, UniversalHIDServiceService,
)
from pymobiledevice3.tunneld.api import get_tunneld_device_by_udid


log = logging.getLogger(__name__)
log.addHandler(logging.NullHandler())
TAP_SETUP_LIMIT = .3
TOUCH_IDLE_LIMIT = 60
RELEASE_GRACE = .02


class InputNotSent(ValueError):
    """No contact report was attempted."""


async def dispatch(uid, kind, duration, coords):
    try:
        rsd = await get_tunneld_device_by_udid(uid)
    except TunneldConnectionError:
        rsd = None
    if rsd is None:
        # Legacy capture runs HID in its own process, so the userspace
        # tunnel cannot interfere with another phone's video connection.
        async with UserspaceRsdTunnel(serial=uid, autopair=False, remotepairing_fallback=False) as usb:
            if usb.udid != uid:
                raise ValueError("The tunnel does not match the selected phone.")
            return await legacy_gesture(usb, kind, duration, coords)
    try:
        if rsd.udid != uid:
            raise ValueError("The tunnel does not match the selected phone.")
        await legacy_gesture(rsd, kind, duration, coords)
    finally:
        await rsd.close()


async def legacy_gesture(rsd, kind, duration, coords):
    if kind == 'home':
        return await send_gesture(rsd, kind, duration, coords)
    # AVFoundation supplies video but does not authorize touchscreen reports.
    # Ask the device for a touch session before claiming a gesture was sent.
    from pymobiledevice3.remote.core_device.hid_service import touch_session
    try:
        async with touch_session(rsd) as hid:
            await send_touch(hid, kind, duration, coords)
    except Exception as exc:
        if 'Remote control requires iOS 27.0 or later' in str(exc):
            raise ValueError('This iPhone requires iOS 27 or later for remote taps and drags.') from exc
        raise


async def direct_swipe_target(uid):
    """Snapshot tracking before a standalone USB helper sends a gesture."""
    try:
        origin = f"http://127.0.0.1:{int(os.getenv('PORT', '8766'))}"
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=.4)) as client:
            async with client.get(origin + '/api/phones', allow_redirects=False) as response:
                response.raise_for_status()
                phones = (await response.json())['phones']
                for phone in phones:
                    if phone['id'] == uid and not phone['demo'] and phone['tracking'] and phone['live']:
                        path = f"/api/{quote(uid, safe='')}/accounts"
                        return origin, path, phone['session'], phone['tracking']
    except (aiohttp.ClientError, TimeoutError, KeyError, TypeError, ValueError):
        log.warning('Could not check Phone Desk tracking before USB swipe.')


async def report_direct_swipe(target):
    # Use the same duplicate window as preview motion. A reporting error must
    # never cause a caller to retry an already delivered gesture.
    origin, path, session, account = target
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1)) as client:
            async with client.post(origin + path, params={'session': session},
                                   headers={'Origin': origin}, allow_redirects=False,
                                   json={'action': 'scroll', 'account': account}) as response:
                response.raise_for_status()
    except (aiohttp.ClientError, TimeoutError):
        log.warning('Could not record completed USB swipe.')


async def send_gesture(rsd, kind, duration, coords):
    service = IndigoHIDService if kind == "home" else UniversalHIDServiceService
    if service.SERVICE_NAME not in rsd.peer_info["Services"]:
        raise ValueError("The selected phone does not advertise the requested HID service on this tunnel.")
    # Direct callers bypass Phone.control. The regular Desk touch path uses
    # TouchChannel or legacy_gesture and already records its own drags.
    target = None
    if kind == 'drag':
        x1, y1, x2, y2 = coords
        if y1 - y2 >= .05 * 65535 and y1 - y2 > abs(x2 - x1):
            target = await direct_swipe_target(rsd.udid)
    async with service(rsd) as hid:
        if kind == "home":
            await hid.send_button(0x0C, 0x40, HID_BUTTON_STATE_DOWN)
            try:
                await asyncio.sleep(.05)
            finally:
                await hid.send_button(0x0C, 0x40, HID_BUTTON_STATE_UP)
            await asyncio.sleep(.2)
            return
        await send_touch(hid, kind, duration, coords)
    if target:
        await report_direct_swipe(target)


async def send_touch(hid, kind, duration, coords):
    x, y = coords[:2]
    try:
        await hid.send_touchscreen(TOUCHSCREEN_STATE_CONTACT, x, y)
        if kind == "drag":
            steps = max(2, round(duration * 30))
            for step in range(1, steps + 1):
                await asyncio.sleep(duration / steps)
                x = round(coords[0] + (coords[2] - coords[0]) * step / steps)
                y = round(coords[1] + (coords[3] - coords[1]) * step / steps)
                await hid.send_touchscreen(TOUCHSCREEN_STATE_CONTACT, x, y)
        else:
            await asyncio.sleep(.08)
    finally:
        await hid.send_touchscreen(TOUCHSCREEN_STATE_RELEASE, x, y)


class TouchChannel:
    """One ordered touchscreen connection for a single live display stream."""

    def __init__(self, rsd):
        self.rsd = rsd
        self.hid = None
        self.monitor = None
        self.last_use = 0
        self.lock = asyncio.Lock()

    def advertised(self):
        services = getattr(self.rsd, 'peer_info', {}).get('Services', {})
        return UniversalHIDServiceService.SERVICE_NAME in services

    async def close(self):
        hid, self.hid = self.hid, None
        monitor, self.monitor = self.monitor, None
        if monitor is not None:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        if hid is not None:
            try:
                async with asyncio.timeout(1):
                    await hid.close()
            except Exception:
                pass

    @staticmethod
    async def watch_peer(link):
        # Touch reports are one-way. Drain pending handshake/control frames
        # so they can't mask EOF, and let RemoteXPC detect GOAWAY/RST_STREAM.
        try:
            while True:
                frame = await link._receive_next_data_frame()
                if 'END_STREAM' in frame.flags:
                    break
        except Exception as exc:
            log.warning('stage=peer-closed error=%s', type(exc).__name__)

    def connected(self):
        # Check the local transport only. Repeated connectedServices queries
        # on the same channel can crash dtuhidd on iOS 27.
        if self.hid is None or (self.monitor is not None and self.monitor.done()):
            return False
        link = self.hid.service
        return not (link.reader.at_eof() or link.reader.exception() or link.writer.is_closing())

    async def prepare(self, *, deadline=None):
        if not self.advertised():
            raise InputNotSent('Input not sent. The iPhone touchscreen service is unavailable.')
        if self.connected():
            if deadline is None or time.monotonic() - self.last_use < TOUCH_IDLE_LIMIT:
                return
            log.info('stage=idle-refresh')
            await self.close()
        if self.hid is not None:
            log.warning('stage=closed')
            await self.close()
        # A fast connection failure can be retried before contact. Both
        # attempts share one deadline, including any wait for the lock.
        for attempt in (1, 2):
            started = time.monotonic()
            remaining = deadline - started if deadline is not None else 1.5
            if remaining <= 0:
                raise InputNotSent('Input not sent. The iPhone input service is reconnecting.')
            try:
                async with asyncio.timeout(remaining):
                    self.hid = UniversalHIDServiceService(self.rsd)
                    await self.hid.connect()
                    self.monitor = asyncio.create_task(self.watch_peer(self.hid.service))
                    await asyncio.sleep(0)
                    if not self.connected():
                        raise ConnectionError('Touch channel closed during setup.')
                    self.last_use = time.monotonic()
            except BaseException as exc:
                await self.close()
                if not isinstance(exc, Exception):
                    raise
                log.warning('stage=connect mode=%s attempt=%d elapsed_ms=%.0f error=%s',
                            'input' if deadline is not None else 'idle', attempt,
                            (time.monotonic() - started) * 1000, type(exc).__name__)
                if attempt == 1 and isinstance(exc, (ConnectionError, asyncio.IncompleteReadError,
                        ConnectionTerminatedError, StreamClosedError)):
                    continue
                raise InputNotSent('Input not sent. The iPhone input service did not respond.') from exc
            log.info('stage=connected attempt=%d elapsed_ms=%.0f', attempt,
                     (time.monotonic() - started) * 1000)
            return

    async def maintain(self):
        if self.lock.locked() or not self.advertised() or self.connected():
            return
        async with self.lock:
            await self.prepare()

    async def dispatch(self, kind, duration, coords, fresh):
        started = time.monotonic()
        try:
            async with asyncio.timeout(TAP_SETUP_LIMIT):
                await self.lock.acquire()
        except TimeoutError as exc:
            log.warning('stage=busy elapsed_ms=%.0f', (time.monotonic() - started) * 1000)
            raise InputNotSent('Input not sent. The iPhone input service is reconnecting.') from exc
        try:
            await self.prepare(deadline=started + TAP_SETUP_LIMIT)
            elapsed = time.monotonic() - started
            if elapsed > TAP_SETUP_LIMIT or not fresh():
                log.warning('stage=expired elapsed_ms=%.0f', elapsed * 1000)
                raise InputNotSent('Input not sent. Waiting for a fresh phone preview.')
            stage = 'gesture'
            try:
                async with asyncio.timeout(duration + 2):
                    await send_touch(self.hid, kind, duration, coords)
                    stage = 'after-release'
                    # A local write can finish before the transport reports
                    # a reset. Never retry after attempting contact.
                    await asyncio.wait([self.monitor], timeout=RELEASE_GRACE)
                    if not self.connected():
                        raise ConnectionError('Touch channel closed after release.')
                    self.last_use = time.monotonic()
            except BaseException as exc:
                log.warning('stage=%s elapsed_ms=%.0f error=%s', stage,
                            (time.monotonic() - started) * 1000, type(exc).__name__)
                await self.close()
                if isinstance(exc, Exception):
                    raise ValueError('Input unconfirmed. Check the phone before trying again.') from exc
                raise
            log.info('stage=sent setup_ms=%.0f elapsed_ms=%.0f', elapsed * 1000,
                     (time.monotonic() - started) * 1000)
        finally:
            self.lock.release()


if __name__ == "__main__":
    try:
        asyncio.run(dispatch(sys.argv[1], sys.argv[2], float(sys.argv[3]), list(map(int, sys.argv[4:]))))
    except Exception as exc:
        sys.exit(str(exc) or type(exc).__name__)
