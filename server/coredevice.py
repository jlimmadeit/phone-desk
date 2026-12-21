"""Phone Desk's adapter for pymobiledevice3 11.3.1. No second HTTP listener."""
import asyncio
import base64
import contextlib
import hashlib
import io
import logging
import os
from pathlib import Path

from PIL import Image
from pymobiledevice3.exceptions import AlreadyMountedError
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.remote.core_device.device_info import DeviceInfoService
from pymobiledevice3.remote.core_device.display_service import DisplayService
from pymobiledevice3.remote.core_device.screen_capture_service import ScreenCaptureService
from pymobiledevice3.remote.core_device.screen_stream import (
    ScreenStreamServer, _SubState, _hevc_rbsp, hevc_decoder_configuration_record,
)
from pymobiledevice3.remote.native_tunnel import NativeRemotedTunnel
from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel
from pymobiledevice3.services.mobile_image_mounter import PersonalizedImageMounter

from server.hid_input import InputNotSent, TouchChannel, send_gesture

log = logging.getLogger(__name__)
DDI_CACHE = Path.home() / '.pymobiledevice3' / 'Xcode_iOS_DDI_Personalized'


class DisplayUnavailable(ValueError):
    """The tunnel opened but did not advertise DisplayService."""


async def ensure_developer_image(uid, *, restart=False):
    """Use only the paired USB device and the local image. Never unmount a working image."""
    async with asyncio.timeout(45):
        async with await create_using_usbmux(serial=uid, connection_type='USB', autopair=False) as device:
            if device.udid != uid or not device.paired or int(device.product_version.split('.')[0]) < 27:
                raise ValueError('Unlock the selected iPhone and trust this Mac.')
            if not await device.get_developer_mode_status():
                raise ValueError('Enable Developer Mode on the iPhone.')
            async with PersonalizedImageMounter(device) as mounter:
                mounted = await mounter.is_image_mounted('Personalized')
                if mounted and not restart:
                    return False
                files = [DDI_CACHE / name for name in ('Image.dmg', 'BuildManifest.plist', 'Image.trustcache')]
                if not all(path.is_file() for path in files):
                    raise ValueError('No cached developer disk image. Prepare the phone in Xcode.')
                if mounted:
                    # Only cycle the exact cached image with a ticket on this phone.
                    digest = hashlib.sha384(files[0].read_bytes()).digest()
                    images = [d for d in await mounter.copy_devices() if d.get('DiskImageType') == 'Personalized']
                    if len(images) != 1 or images[0].get('ImageSignature') != digest:
                        raise ValueError('Leaving a different developer image mounted. Check Xcode.')
                    if not await mounter.query_personalization_manifest('DeveloperDiskImage', digest):
                        raise ValueError('Developer image ticket missing. Check Xcode.')
                    await mounter.umount()
            async with PersonalizedImageMounter(device) as mounter:
                try:
                    await mounter.mount(*files)
                except AlreadyMountedError:
                    return False
                return True


async def usb_version(uid):
    async with asyncio.timeout(4):
        async with await create_using_usbmux(serial=uid, connection_type='USB', autopair=False) as device:
            if device.udid != uid:
                raise ValueError('Unlock the iPhone and trust this Mac.')
            return device.all_values.get('DeviceName') or 'iPhone', int(device.product_version.split('.')[0])


@contextlib.asynccontextmanager
async def tunnel(uid):
    # pymobiledevice3 uses process-global UDP routing. Never mix tunnel types.
    native = os.getenv('PHONE_DESK_TUNNEL') == 'native'
    connection = (NativeRemotedTunnel(serial=uid) if native else
                  UserspaceRsdTunnel(serial=uid, autopair=False, remotepairing_fallback=False))
    async with contextlib.AsyncExitStack() as stack:
        try:
            async with asyncio.timeout(15):
                rsd = await stack.enter_async_context(connection)
        except TimeoutError as exc:
            raise TimeoutError('Timed out opening the USB tunnel.') from exc
        if rsd.udid != uid or int(rsd.product_version.split('.')[0]) < 27:
            raise ValueError('The tunnel does not match the selected iOS 27+ device.')
        if DisplayService.SERVICE_NAME not in rsd.peer_info['Services']:
            raise DisplayUnavailable('DisplayService unavailable. Checking Developer Mode and the developer disk image.')
        yield rsd


def picture_order_bits(sps, pps):
    """Read the counter width for CoreDevice's single-layer, low-delay HEVC.

    Skip this extra validation for other layouts. Reordered video can
    legitimately have nonconsecutive picture numbers in decode order.
    """
    raw = _hevc_rbsp(sps)
    if len(raw) < 14 or raw[0] & 0x0e:
        return None
    bits = ''.join(f'{b:08b}' for b in _hevc_rbsp(pps))
    pos = 0

    def unsigned_exp_golomb():
        nonlocal pos
        first = bits.index('1', pos)
        end = first + 1 + first - pos
        if end > len(bits):
            raise ValueError('Truncated Exp-Golomb code')
        value = int(bits[first:end], 2) - 1
        pos = end
        return value

    try:
        # CoreDevice uses parameter set 1 on some phones, 0 on others.
        pps_id = unsigned_exp_golomb()
        sps_id = unsigned_exp_golomb()
        if pps_id not in (0, 1) or bits[pos+1:pos+5] != '0000':
            return None  # Output flag or extra slice header bits.
        # SPS header and general profile_tier_level occupy 13 bytes.
        bits = ''.join(f'{b:08b}' for b in raw[13:])
        pos = 0
        if unsigned_exp_golomb() != sps_id or unsigned_exp_golomb() != 1:
            return None  # Require the referenced 4:2:0 SPS.
        unsigned_exp_golomb()  # width
        unsigned_exp_golomb()  # height
        cropped = bits[pos] == '1'
        pos += 1
        if cropped:
            for _ in range(4):
                unsigned_exp_golomb()
        unsigned_exp_golomb()  # luma depth
        unsigned_exp_golomb()  # chroma depth
        width = unsigned_exp_golomb() + 4
        pos += 1  # sub-layer ordering info present
        unsigned_exp_golomb()  # max_dec_pic_buffering_minus1
        if width <= 16 and unsigned_exp_golomb() == 0:
            return width
    except (ValueError, IndexError):
        pass
    return None


def picture_number(packet, bits):
    """Read the first slice of an IDR, CRA or predicted picture."""
    offset = 5  # size and frame type
    while offset + 4 <= len(packet):
        size = int.from_bytes(packet[offset:offset+4], 'big')
        offset += 4
        if size < 2 or offset + size > len(packet):
            return None
        nal_type = (packet[offset] >> 1) & 63
        if nal_type in (19, 20):
            return 0  # IDR resets the counter. CRA keeps it running.
        if nal_type in (1, 21) and size >= 5:
            prefix = int.from_bytes(packet[offset+2:offset+5], 'big')
            if nal_type == 1 and prefix >> 19 == 0b11010:
                shift = 19  # first slice, PPS 0, P slice
            elif nal_type == 1 and prefix >> 17 == 0b1010010:
                shift = 17  # first slice, PPS 1, P slice
            elif nal_type == 21 and (prefix >> 18) & 0b101111 == 0b101011:
                shift = 18  # first slice, no_output flag, PPS 0, I slice
            elif nal_type == 21 and (prefix >> 16) & 0b10111111 == 0b10010011:
                shift = 16  # first slice, no_output flag, PPS 1, I slice
            else:
                return None
            return (prefix >> (shift - bits)) & ((1 << bits) - 1)
        if nal_type < 32:
            return None
        offset += size
    return None


def display_geometry(packet):
    """Find the active encoder size in the DisplayService slice footer.

    The SPS can stay at full resolution while the encoder changes its
    prediction grid. The escaped footer carries two big-endian size pairs
    separated by four zero bytes, followed by a format byte.
    """
    tail = packet[-24:].replace(b'\x00\x00\x03', b'\x00\x00')[-13:]
    if len(tail) != 13 or tail[4:8] != bytes(4) or tail[12] != 3:
        return None
    width, height, screen_w, screen_h = (
        int.from_bytes(tail[i:i+2], 'big') for i in (0, 2, 8, 10))
    if not all(0 < x <= 16384 for x in (width, height, screen_w, screen_h)):
        return None
    return width, height


class _ReportReader:
    """Read sender reports before pymobiledevice3 discards RTCP packets."""

    def __init__(self, transport, stream):
        self.transport = transport
        self.stream = stream
        self.clock = 0
        self.before_packet = None

    async def recv(self, size):
        data = await self.transport.recv(size)
        if len(data) < 12:
            return data
        s = self.stream
        if not 192 <= data[1] <= 223:
            # The parser updates the good-picture time only on a complete AU.
            self.before_packet = s._last_good_au_t
            s.last_report_at = None
        elif data[1] == 200 and data[0] >> 6 == 2:
            length = 4 * (1 + int.from_bytes(data[2:4], 'big'))
            if (28 <= length <= len(data)
                    and int.from_bytes(data[4:8], 'big') == s._remote_ssrc):
                clock = int.from_bytes(data[8:16], 'big')
                if clock > self.clock:
                    self.clock = clock
                    s.sender_report(int.from_bytes(data[20:24], 'big'), self.before_packet)
        return data


class DisplayStream(ScreenStreamServer):
    last_report_at = None

    async def _udp_recv_and_depacketize(self, transport):
        self.last_report_at = None
        await super()._udp_recv_and_depacketize(_ReportReader(transport, self))

    def sender_report(self, sent, before_packet):
        # iOS stops encoding an unchanged display, but keeps reporting the
        # cumulative RTP count once a second. Never excuse a missing packet,
        # an unfinished picture or a subscriber waiting for a keyframe.
        if (sent != self._rtp_packets_received or before_packet is None
                or before_packet == self._last_good_au_t):
            self.last_report_at = None
            return
        self.last_report_at = asyncio.get_running_loop().time()
        if self.last_report_at - self._last_good_au_t > .2:
            for queue, state in self._subscribers.items():
                if queue.empty() and not state.needs_key:
                    queue.put_nowait(None)

    def idle(self, now):
        return (self.last_report_at is not None and now - self.last_report_at < 2.5
                and now - self._last_good_au_t < 75
                and not any(state.needs_key and now - state.needs_key_since > 3
                            for state in self._subscribers.values()))


class Video:
    def __init__(self, rsd):
        self.rsd = rsd
        self.touch = TouchChannel(rsd)
        self.restarting = False
        self.next_visual_refresh = 0
        # Reuse its RTP receiver, HEVC parser and RTCP feedback without starting
        # serve(), which would expose its own independent control endpoints.
        self.stream = DisplayStream(
            rsd, bind='127.0.0.1', audio_default_on=False,
            motion_idr=False, rctl_enabled=True,
        )

    def fresh(self):
        s = self.stream
        now = asyncio.get_running_loop().time()
        return (not self.restarting and s._active_service is not None and s._stream_ready.is_set()
                and (now - s._last_good_au_t < 3 or s.idle(now)))

    def refresh_picture(self):
        # Share the limit across viewers. Repeated forced keyframes can
        # stall the device encoder, especially during heavy motion.
        now = asyncio.get_running_loop().time()
        if self.fresh() and now >= self.next_visual_refresh:
            self.stream._request_recovery_idr(reason='decoder-artifacts')
            self.next_visual_refresh = now + 3

    async def control(self, kind, duration, coords):
        try:
            if kind == 'home':
                async with asyncio.timeout(8):
                    await send_gesture(self.rsd, kind, duration, coords)
            else:
                await self.touch.dispatch(kind, duration, coords, self.fresh)
        except InputNotSent:
            raise
        except Exception as exc:
            raise ValueError(f'iPhone input failed: {str(exc)[:180] or type(exc).__name__}') from exc

    async def snapshot(self):
        # Preserve Phone Desk's JPEG API for explicit snapshot requests.
        async with asyncio.timeout(5):
            async with ScreenCaptureService(self.rsd) as capture:
                png = (await capture.capture_screenshot())['image']
        def jpeg():
            buf = io.BytesIO()
            with Image.open(io.BytesIO(png)) as im:
                im.thumbnail((960, 960))
                im.convert('RGB').save(buf, 'JPEG', quality=80)
            return buf.getvalue()
        return await asyncio.to_thread(jpeg)

    async def packets(self):
        """One bounded HEVC queue per viewer. Never join on a delta frame."""
        s = self.stream
        queue = asyncio.Queue(maxsize=32)
        state = _SubState()
        state.mark_needs_key(asyncio.get_running_loop().time())
        s._subscribers[queue] = state
        bits = None
        geometry = None
        resync = False
        try:
            s._request_recovery_idr(reason='viewer-joined')
            while self.restarting or s._active_service is not None:
                try:
                    packet = await asyncio.wait_for(queue.get(), .75 if resync else 2)
                except TimeoutError:
                    # Only the stream watchdog handles a silent source. Keep
                    # the decoder attached across gaps on the same stream.
                    if self.fresh() and (state.needs_key or resync):
                        s._request_recovery_idr(reason='viewer-waiting')
                    continue
                if packet is None:
                    if not resync and not state.needs_key and s.idle(asyncio.get_running_loop().time()):
                        yield {'idle': True}
                    continue
                if packet[4] == 1:
                    if resync:
                        # Keep looking for an already queued key. Once drained,
                        # let the receiver suppress deltas and retry on timeout.
                        if queue.empty():
                            state.mark_needs_key(asyncio.get_running_loop().time())
                        continue
                    # A resolution switch on a P picture invalidates its
                    # references even when every RTP packet and POC arrived.
                    # A return to the old size cannot repair those references.
                    reason = None
                    if display_geometry(packet) != geometry:
                        reason = 'resolution-change'
                    elif bits:
                        current = picture_number(packet, bits)
                        if current is None:
                            bits = None
                        elif current != (previous + 1) % (1 << bits):
                            # RTP may be contiguous even if an encoded reference
                            # was skipped. Hold deltas until a new intra picture.
                            reason = 'missing-picture'
                        else:
                            previous = current
                    if reason:
                        resync = True
                        if queue.empty():
                            state.mark_needs_key(asyncio.get_running_loop().time())
                        s._request_recovery_idr(reason=reason)
                        yield {'paused': True}
                        continue
                else:
                    geometry = display_geometry(packet)
                    bits = picture_order_bits(s._sps_nal, s._pps_nal)
                    previous = picture_number(packet, bits) if bits else None
                    if previous is None:
                        bits = None
                    record = hevc_decoder_configuration_record(s._vps_nal, s._sps_nal, s._pps_nal)
                    yield dict(codec=s._codec_string, description=base64.b64encode(record).decode())
                    if resync:
                        resync = False
                        yield b'\x02' + packet[5:]
                        continue
                yield packet[4:]
        finally:
            s._subscribers.pop(queue, None)

    async def start_source(self, *, restart=False):
        # A forced restart flushes the old queues while keeping the viewers.
        self.restarting = restart
        stage = 'starting the display service'
        try:
            if restart:
                async with self.touch.lock:
                    await self.touch.close()
            async with asyncio.timeout(12 if restart else 25):
                try:
                    await self.stream._ensure_fresh_stream(force=restart)
                except TimeoutError:
                    # RemoteXPC has its own short first-reply timeout. Retry
                    # once inside the same deadline, only before a session exists.
                    if self.stream._active_service is not None:
                        raise
                    await self.stream._ensure_fresh_stream(force=restart)
                stage = 'waiting for the first video keyframe'
                await self.stream._stream_ready.wait()
        except TimeoutError as exc:
            raise TimeoutError(f'Timed out {stage}.') from exc
        finally:
            self.restarting = False

    async def maintain_input(self, phone):
        while phone.video is self:
            if self.fresh() and self.touch.advertised():
                try:
                    await self.touch.maintain()
                    if self.touch.hid is not None and phone.touch_state == 'Unavailable':
                        phone.touch_state = 'Ready'
                except InputNotSent:
                    phone.touch_state = 'Unavailable'
            await asyncio.sleep(3)

    async def run(self, phone):
        s = self.stream
        maintenance = None
        feedback = asyncio.create_task(s._rctl_feedback_loop())
        try:
            await self.start_source()
            phone.touch_state = 'Unavailable'
            phone.video = self
            maintenance = asyncio.create_task(self.maintain_input(phone))
            phone.error = ''
            requested_key = False
            next_restart = 0
            while phone.connected:
                if s._active_recv_task.done():
                    await s._active_recv_task
                    raise ValueError('The phone stopped sending video.')
                now = asyncio.get_running_loop().time()
                silence = now - s._last_good_au_t
                idle = s.idle(now)
                if silence > 6 and not idle:
                    if now < next_restart:
                        raise VideoStalled('Video stalled again. Reconnecting live video.')
                    await self.start_source(restart=True)
                    next_restart = asyncio.get_running_loop().time() + 30
                    requested_key = False
                    continue
                # One request per gap, ahead of the browser's 1.8s input cutoff.
                if silence < 1 or idle:
                    requested_key = False
                elif not requested_key:
                    s._request_recovery_idr(reason='video-stalled')
                    requested_key = True
                if self.fresh():
                    phone.frame_event.set()
                await asyncio.sleep(.5)
        finally:
            phone.video = None
            if maintenance:
                maintenance.cancel()
                await asyncio.gather(maintenance, return_exceptions=True)
            async with self.touch.lock:
                await self.touch.close()
            feedback.cancel()
            await asyncio.gather(feedback, return_exceptions=True)
            await s._stop_active_stream()


class VideoStalled(ValueError):
    """Video stalled again shortly after restarting on the same USB tunnel."""


async def display_is_unresponsive(uid):
    # Rule out a general tunnel failure and a healthy but idle encoder.
    async with tunnel(uid) as rsd:
        async with asyncio.timeout(6), DeviceInfoService(rsd):
            pass
        try:
            async with asyncio.timeout(6), DisplayService(rsd):
                return False
        except TimeoutError:
            return True


async def stream_display(phone):
    try:
        async with tunnel(phone.uid) as rsd:
            await Video(rsd).run(phone)
    except DisplayUnavailable as exc:
        # Service discovery is a snapshot. Reopen the tunnel after mounting.
        phone.error = str(exc)
        try:
            mounted = await ensure_developer_image(phone.uid)
        except TimeoutError as error:
            raise ValueError('Developer disk image check timed out. Unlock the iPhone.') from error
        if not mounted:
            raise ValueError('Developer image mounted. Waiting for DisplayService.') from exc
        phone.error = 'Developer image mounted. Reconnecting live video…'
        await asyncio.sleep(1)


async def capture_core(phone):
    delay = 2
    timeouts = 0
    next_reset = 0
    while phone.connected:
        try:
            if timeouts >= 3 and asyncio.get_running_loop().time() >= next_reset:
                timeouts = 0
                next_reset = asyncio.get_running_loop().time() + 300
                if await display_is_unresponsive(phone.uid):
                    phone.error = 'DisplayService is unresponsive. Restarting developer services…'
                    await ensure_developer_image(phone.uid, restart=True)
                    await asyncio.sleep(1)
                    delay = 2
                    continue
            await stream_display(phone)
            timeouts = 0
        except Exception as exc:
            log.warning('CoreDevice capture failed (%s)', type(exc).__name__, exc_info=log.isEnabledFor(logging.DEBUG))
            if phone.frame_at or phone.error == '':
                delay = 2
                timeouts = 0
            timeouts = timeouts + 1 if isinstance(exc, TimeoutError) else 0
            phone.frame_at = 0
            phone.frame = b''
            detail = str(exc).strip()[:200] or type(exc).__name__
            if 'userspace tunnel is already active' in detail:
                detail = 'For multiple iPhones, restart with PHONE_DESK_TUNNEL=native.'
            if isinstance(exc, TimeoutError) and not str(exc).strip():
                detail = 'Timed out checking the device connection.'
            phone.error = f'CoreDevice · {detail} Retrying in {delay}s.'
            await asyncio.sleep(delay)
            delay = min(delay * 2, 15)
