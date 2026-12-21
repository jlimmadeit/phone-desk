import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from server.devices import Phone, discover

UID = '00000001-0000000000000002'
USB = b'+-o iPhone\n"USB Product Name" = "iPhone"\n"USB Serial Number" = "000000010000000000000002"'


class CoreDeviceTests(unittest.IsolatedAsyncioTestCase):
    async def test_resolution_change_without_a_key_breaks_the_reference_chain(self):
        from server.coredevice import Video, picture_order_bits, picture_number
        video = Video(SimpleNamespace(service=SimpleNamespace(address=('::1', 1))))
        stream = video.stream
        stream._active_service = object()
        stream._codec_string = 'hev1.1.6.L150.B0'
        stream._vps_nal = bytes.fromhex('40011c01ffff016000000300b000000300000300960cc090')
        stream._sps_nal = bytes.fromhex(
            '420111016000000300b000000300000300964800a22002c05880cee45218b9fc4fc2'
            'fe86fd43fea823f5504feaa82bf55505feaaa833f555529b8101010040')
        stream._pps_nal = bytes.fromhex('440148072f05b240')
        # Two DisplayService trailers from a real swipe. The SPS and physical
        # display stay the same, and there is no missing picture number.
        full = '05100b00000300000300050a0aec03'
        small = '044007800000030000050a0aec03'
        def packet(prefix, trailer, key=False):
            nal = bytes.fromhex(prefix + trailer)
            body = bytes([0 if key else 1]) + len(nal).to_bytes(4, 'big') + nal
            return len(body).to_bytes(4, 'big') + body
        key = packet('280193c658160680', full, True)
        clean = packet('0201a40060c40a58', full)
        resized = packet('0201a400a2e8814b', small)
        restored = packet('0201a400e2e8814b', full)
        bits = picture_order_bits(stream._sps_nal, stream._pps_nal)
        self.assertEqual(bits, 11)
        self.assertEqual([picture_number(p, bits) for p in (key, clean, resized, restored)],
                         [0, 1, 2, 3])
        viewer = video.packets()
        with patch.object(stream, '_request_recovery_idr') as request:
            config = asyncio.create_task(anext(viewer))
            await asyncio.sleep(0)
            queue, = stream._subscribers
            for item in [key, clean, resized, restored, None, key, clean]:
                queue.put_nowait(item)
            self.assertIsInstance(await config, dict)
            self.assertEqual(await anext(viewer), key[4:])
            self.assertEqual(await anext(viewer), clean[4:])
            self.assertEqual(await anext(viewer), {'paused': True})
            request.assert_called_with(reason='resolution-change')
            self.assertIn('codec', await anext(viewer))
            self.assertEqual(await anext(viewer), b'\x02' + key[5:])
            self.assertEqual(await anext(viewer), clean[4:])
            await viewer.aclose()

    async def test_viewer_survives_a_brief_stall_without_extra_key_requests(self):
        from server import coredevice as core
        video = core.Video(SimpleNamespace(service=SimpleNamespace(address=('::1', 1))))
        stream = video.stream
        stream._active_service = object()
        viewer = video.packets()
        async def stalled(read, timeout):
            read.close()
            if stalled.once:
                raise asyncio.CancelledError()
            stalled.once = True
            raise TimeoutError()
        stalled.once = False
        with patch.object(core.asyncio, 'wait_for', side_effect=stalled), \
             patch.object(stream, '_request_recovery_idr') as request:
            with self.assertRaises(asyncio.CancelledError):
                await anext(viewer)
            request.assert_called_once_with(reason='viewer-joined')
            self.assertFalse(stream._subscribers)

    async def test_visual_refresh_is_limited_across_viewers_and_ignored_when_stalled(self):
        from server.coredevice import Video
        video = Video(SimpleNamespace(service=SimpleNamespace(address=('::1', 1))))
        stream = video.stream
        with patch.object(stream, '_request_recovery_idr') as request, \
             patch.object(video, 'fresh', return_value=False) as fresh:
            video.refresh_picture()
            request.assert_not_called()
            fresh.return_value = True
            video.refresh_picture()
            video.refresh_picture()
            request.assert_called_once_with(reason='decoder-artifacts')

    async def test_only_mount_the_cached_image_on_the_paired_selected_device(self):
        from server import coredevice as core
        with patch.object(core, 'create_using_usbmux') as connect, \
             patch.object(core, 'PersonalizedImageMounter') as factory, \
             patch.object(core.Path, 'is_file', return_value=True) as exists:
            device = connect.return_value.__aenter__.return_value
            device.udid, device.paired, device.product_version = UID, True, '27.2.1'
            device.get_developer_mode_status = AsyncMock(return_value=True)
            mounter = factory.return_value.__aenter__.return_value
            mounter.is_image_mounted = AsyncMock(return_value=True)
            mounter.mount = AsyncMock()
            self.assertFalse(await core.ensure_developer_image(UID))
            connect.assert_awaited_once_with(serial=UID, connection_type='USB', autopair=False)
            mounter.mount.assert_not_awaited()
            mounter.is_image_mounted.return_value = False
            exists.return_value = False
            with self.assertRaisesRegex(ValueError, 'cached'):
                await core.ensure_developer_image(UID)
            exists.return_value = True
            device.get_developer_mode_status.return_value = False
            with self.assertRaisesRegex(ValueError, 'Developer Mode'):
                await core.ensure_developer_image(UID)
            device.get_developer_mode_status.return_value = True
            with self.assertRaisesRegex(ValueError, 'trust'):
                await core.ensure_developer_image('another phone')
            self.assertTrue(await core.ensure_developer_image(UID))
            mounter.mount.assert_awaited_once_with(core.DDI_CACHE/'Image.dmg',
                core.DDI_CACHE/'BuildManifest.plist', core.DDI_CACHE/'Image.trustcache')

    async def test_restart_requires_matching_image_and_ticket(self):
        from server import coredevice as core
        with patch.object(core, 'create_using_usbmux') as connect, \
             patch.object(core, 'PersonalizedImageMounter') as factory, \
             patch.object(core.Path, 'is_file', return_value=True), \
             patch.object(core.Path, 'read_bytes', return_value=b'cached'):
            device = connect.return_value.__aenter__.return_value
            device.udid, device.paired, device.product_version = UID, True, '27.2.1'
            device.get_developer_mode_status = AsyncMock(return_value=True)
            mounter = factory.return_value.__aenter__.return_value
            mounter.is_image_mounted = AsyncMock(return_value=True)
            image = dict(DiskImageType='Personalized', ImageSignature=b'other')
            mounter.copy_devices = AsyncMock(return_value=[image])
            mounter.umount, mounter.mount = AsyncMock(), AsyncMock()
            mounter.query_personalization_manifest = AsyncMock(return_value=b'')
            with self.assertRaisesRegex(ValueError, 'different'):
                await core.ensure_developer_image(UID, restart=True)
            image['ImageSignature'] = core.hashlib.sha384(b'cached').digest()
            with self.assertRaisesRegex(ValueError, 'ticket'):
                await core.ensure_developer_image(UID, restart=True)
            mounter.umount.assert_not_awaited()
            mounter.query_personalization_manifest.return_value = b'ticket'
            self.assertTrue(await core.ensure_developer_image(UID, restart=True))
            mounter.umount.assert_awaited_once()
            mounter.mount.assert_awaited_once()

    async def test_transient_display_timeout_keeps_the_usb_tunnel(self):
        from server import coredevice as core
        video = core.Video(SimpleNamespace(service=SimpleNamespace(address=('::1', 1))))
        stream = video.stream
        stream._stream_ready.set()
        with patch.object(stream, '_ensure_fresh_stream', side_effect=[TimeoutError(), None]) as start, \
             patch.object(core, 'tunnel') as tunnel, patch.object(core, 'ensure_developer_image') as mount:
            await video.start_source(restart=True)
            self.assertEqual(start.await_count, 2)
            self.assertFalse(video.restarting)
            tunnel.assert_not_called()
            mount.assert_not_called()

    async def test_silent_video_requests_one_key_before_preview_goes_stale(self):
        from server import coredevice as core
        phone = Phone(UID, 'Phone', 'coredevice')
        video = core.Video(SimpleNamespace(service=SimpleNamespace(address=('::1', 1))))
        stream = video.stream
        stream._stream_ready.set()
        stream._active_service = object()
        stream._active_recv_task = asyncio.get_running_loop().create_future()
        stream._last_good_au_t = asyncio.get_running_loop().time() - 1.4
        with patch.object(stream, '_ensure_fresh_stream') as start, \
             patch.object(stream, '_stop_active_stream'), \
             patch.object(stream, '_request_recovery_idr') as refresh, \
             patch.object(core.asyncio, 'sleep', side_effect=[None, asyncio.CancelledError()]):
            with self.assertRaises(asyncio.CancelledError):
                await video.run(phone)
            refresh.assert_called_once_with(reason='video-stalled')
            start.assert_awaited_once()

    async def test_timeout_reports_the_stage_without_guessing_about_the_phone(self):
        from server import coredevice as core
        for stage in ('tunnel', 'display', 'keyframe'):
            with self.subTest(stage=stage):
                phone = Phone(UID, 'Phone', 'coredevice')
                with patch.object(core, 'UserspaceRsdTunnel') as connection, \
                     patch.dict('os.environ', PHONE_DESK_TUNNEL='userspace'), \
                     patch.object(core, 'DisplayStream') as factory, \
                     patch.object(core.asyncio, 'sleep', side_effect=asyncio.CancelledError()), \
                     patch.object(core, 'log'):
                    rsd = connection.return_value.__aenter__.return_value
                    rsd.udid, rsd.product_version = UID, '27.2'
                    rsd.peer_info = {'Services': {core.DisplayService.SERVICE_NAME: {}}}
                    stream = factory.return_value
                    stream._active_service = None
                    stream._rctl_feedback_loop = AsyncMock()
                    stream._stop_active_stream = AsyncMock()
                    stream._ensure_fresh_stream = AsyncMock()
                    stream._stream_ready.wait = AsyncMock()
                    failed = {'tunnel': connection.return_value.__aenter__,
                              'display': stream._ensure_fresh_stream,
                              'keyframe': stream._stream_ready.wait}[stage]
                    failed.side_effect = TimeoutError()
                    with self.assertRaises(asyncio.CancelledError):
                        await core.capture_core(phone)
                    self.assertIn(stage, phone.error.lower())
                    self.assertNotIn('microphone', phone.error.lower())
                    self.assertIsNone(phone.video)

    async def test_repeated_timeouts_probe_and_limit_resets(self):
        from server import coredevice as core
        for hung in (True, False):
            phone = Phone(UID, 'Phone', 'coredevice')
            with patch.object(core, 'stream_display', side_effect=[TimeoutError() for _ in range(7)] +
                              [asyncio.CancelledError()]) as stream, \
                 patch.object(core, 'display_is_unresponsive', return_value=hung) as probe, \
                 patch.object(core, 'ensure_developer_image') as mount, \
                 patch.object(core, 'log'), patch.object(core.asyncio, 'sleep', side_effect=[None]*8):
                with self.assertRaises(asyncio.CancelledError):
                    await core.capture_core(phone)
                self.assertEqual(stream.await_count, 8)
                probe.assert_awaited_once_with(UID)
                if hung:
                    mount.assert_awaited_once_with(UID, restart=True)
                else:
                    mount.assert_not_awaited()

    async def test_missing_service_remounts_then_reopens_tunnel(self):
        from server import coredevice as core
        phone = Phone(UID, 'Phone', 'coredevice')
        with patch.object(core, 'tunnel') as connect, \
             patch.object(core, 'ensure_developer_image', return_value=True) as mount, \
             patch.object(core.Video, 'run') as run, patch.object(core.asyncio, 'sleep'):
            rsd = SimpleNamespace(service=SimpleNamespace(address=('::1', 1)))
            connect.return_value.__aenter__.side_effect = [core.DisplayUnavailable(), rsd]
            await core.stream_display(phone)
            await core.stream_display(phone)
            self.assertEqual(connect.call_count, 2)
            mount.assert_awaited_once_with(UID)
            run.assert_awaited_once_with(phone)

    async def test_repeat_stall_escalates_without_restarting_in_a_loop(self):
        from server import coredevice as core
        phone = Phone(UID, 'Phone', 'coredevice')
        video = core.Video(SimpleNamespace(service=SimpleNamespace(address=('::1', 1))))
        stream = video.stream
        stream._stream_ready.set()
        stream._active_recv_task = asyncio.get_running_loop().create_future()
        stream._last_good_au_t = asyncio.get_running_loop().time() - 7
        with patch.object(stream, '_ensure_fresh_stream') as start, \
             patch.object(video, 'snapshot') as snapshot:
            with self.assertRaises(core.VideoStalled):
                await video.run(phone)
            self.assertEqual([call.kwargs for call in start.await_args_list],
                             [{'force': False}, {'force': True}])
            snapshot.assert_not_called()
            self.assertIsNone(phone.video)

    async def test_ios27_without_avfoundation_source(self):
        with patch('server.devices.command', side_effect=[USB, b'[]']) as command, \
             patch('server.devices.usb_version', return_value=('Joe', 27), create=True):
            self.assertEqual((await discover({}, []))[UID], ('Joe', 'coredevice'))
            command.assert_awaited_once()

    async def test_bound_legacy_phone_opens_without_a_second_capture_helper(self):
        import tempfile
        import json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder, \
             patch('server.devices.CAPTURE', Path(folder) / 'phone-capture'), \
             patch('server.devices.command', return_value=USB) as command, \
             patch('server.devices.usb_version', return_value=('Phone', 26)):
            (Path(folder) / 'capture-bindings.json').write_text(json.dumps({UID: 'capture-id'}))
            self.assertEqual((await discover({}, []))[UID], ('Phone', UID))
            command.assert_awaited_once()

    async def test_legacy_device_keeps_capture_binding(self):
        listing = ('[{"id":"%s","name":"Phone"}]' % UID).encode()
        with patch('server.devices.command', side_effect=[USB, listing]), \
             patch('server.devices.usb_version', return_value=('Joe', 26), create=True):
            self.assertEqual((await discover({}, []))[UID], ('Phone', UID))

    async def test_gestures_share_the_stream_and_reject_stale_frames(self):
        phone = Phone(UID, 'Joe', 'coredevice')
        phone.video = SimpleNamespace(fresh=lambda: True, control=AsyncMock())
        with patch('server.devices.command') as legacy:
            await phone.control('tap', [.5, 1])
            phone.video.control.assert_awaited_once_with('tap', .3, [32768, 65535])
            phone.video.fresh = lambda: False
            with self.assertRaises(ValueError):
                await phone.control('home', [])
            legacy.assert_not_called()

    async def test_real_hevc_stream_and_cleanup(self):
        # Two 64x96 solid green frames generated with libx265, bframes=0.
        from server.coredevice import Video
        import struct
        import base64
        import uuid
        from unittest.mock import Mock
        from pymobiledevice3.remote.core_device import screen_stream as lib

        nals = [
            '40010c01ffff01600000030090000003000003001e928090',
            '42010101600000030090000003000003001ea0208185964a924caf016808000003000800000300c840',
            '4401c172b42240', '2801af1d80f7cf80fff1cc1fc9847df8b6baff3380',
            '0201d0097e10c63bf96a40',
        ]
        wire = asyncio.Queue()
        def feed(seq):
            for i, nal in enumerate(nals):
                wire.put_nowait(struct.pack('!BBHII', 128, 224 if i>=3 else 96,
                                            seq+i, 800 if i==4 else 0, 11) + bytes.fromhex(nal))
        async def read(_):
            return await wire.get()
        sock = SimpleNamespace(port=7654, recv=read, sendto=AsyncMock(), close=Mock())
        display = AsyncMock()
        # The replacement display handshake times out once. Keep the viewer
        # attached and deliver the first frame on the retry.
        display.connect.side_effect = [None, TimeoutError(), None]
        display.start_video_stream.return_value = {'connection': {
            'options': {'avcMediaStreamOptionClientSessionID': {'uuid': uuid.uuid4()}},
            'streamConfig': {'SourcePort': 4567, 'LocalSSRC': 11, 'RemoteSSRC': 22}}}
        video = Video(SimpleNamespace(service=SimpleNamespace(address=('::1', 1))))
        phone = Phone(UID, 'Phone', 'coredevice')
        with patch.object(lib, 'DisplayService', return_value=display), \
             patch.object(lib, 'open_media_receiver', return_value=(sock,'::1')):
            task = asyncio.create_task(video.run(phone))
            feed(1)
            try:
                async with asyncio.timeout(2):
                    await phone.frame_event.wait()
                    self.assertTrue(phone.fresh())
                    viewer = video.packets()
                    next_config = asyncio.create_task(anext(viewer))
                    await asyncio.sleep(0)
                    feed(6)
                    config = await next_config
                    self.assertTrue(config['codec'].startswith('hev1.'))
                    self.assertEqual(base64.b64decode(config['description'])[0], 1)
                    self.assertEqual((await anext(viewer))[0], 0)
                    self.assertEqual((await anext(viewer))[0], 1)
                    # On the Home Screen iOS stops producing frames but sends
                    # an RTCP sender report every second, with no new RTP.
                    async def report(ssrc, clock, packets, size=28):
                        data = struct.pack('!BBHIQIII', 128, 200, 6, ssrc, clock, 9000, packets, 800)
                        wire.put_nowait(data[:size])
                        while not wire.empty():
                            await asyncio.sleep(0)
                    stream = video.stream
                    stream._last_good_au_t -= 7
                    await report(11, 100, 10)
                    self.assertTrue(phone.fresh())
                    self.assertEqual(await anext(viewer), {'idle': True})
                    self.assertEqual(display.start_video_stream.await_count, 1)
                    stream.last_report_at -= 4
                    self.assertFalse(phone.fresh())
                    for bad in ((11, 100, 10), (12, 101, 10), (11, 102, 11), (11, 103, 10, 20)):
                        await report(*bad)
                        self.assertFalse(phone.fresh())
                    await report(11, 104, 10)
                    self.assertTrue(phone.fresh())
                    self.assertEqual(await anext(viewer), {'idle': True})
                    stream._last_good_au_t -= 70
                    self.assertFalse(phone.fresh())
                    # Continuous RTP sequence numbers, but the HEVC encoder
                    # skipped picture 2. Do not feed its dependents to WebCodecs.
                    for seq, prefix in [(11, '0201d019'), (12, '0201d021')]:
                        wire.put_nowait(struct.pack('!BBHII',128,224,seq,seq*800,11) +
                                        bytes.fromhex(prefix + 'fe208081'))
                    feed(13)
                    self.assertEqual(await anext(viewer), {'paused': True})
                    self.assertIn('codec', await anext(viewer))
                    self.assertEqual((await anext(viewer))[0], 2)
                    self.assertEqual((await anext(viewer))[0], 1)
                    # Keep the same viewer across a stalled source. The first
                    # key from the replacement stream must reach that viewer.
                    video.stream._last_good_au_t -= 7
                    async def wait_for_restart():
                        while display.start_video_stream.await_count < 2:
                            if task.done():
                                await task
                            await asyncio.sleep(.01)
                        feed(20)
                    restart = asyncio.create_task(wait_for_restart())
                    first = asyncio.create_task(anext(viewer))
                    await restart
                    self.assertIsInstance(await first, dict)
                    self.assertEqual((await anext(viewer))[0], 0)
                    self.assertEqual((await anext(viewer))[0], 1)
                    self.assertIs(phone.video, video)
                    self.assertTrue(phone.fresh())
                    self.assertEqual(display.connect.await_count, 3)
                    # Even an exact sender count cannot confirm an incomplete
                    # picture. Packet 25 has no end-of-frame marker.
                    stream._last_good_au_t -= 7
                    wire.put_nowait(struct.pack('!BBHII', 128, 96, 25, 1600, 11)
                                    + bytes.fromhex(nals[4]))
                    await report(11, 105, 6)
                    self.assertFalse(phone.fresh())
                    await viewer.aclose()
                    self.assertFalse(video.stream._subscribers)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            self.assertFalse(phone.fresh())
            self.assertEqual(display.stop_media_stream.await_count, 2)
            self.assertEqual(sock.close.call_count, 2)

    async def test_tunnel_rejects_unexpected_phone_and_missing_display(self):
        from server.coredevice import tunnel
        with patch.dict('os.environ', PHONE_DESK_TUNNEL='userspace'), \
             patch('server.coredevice.UserspaceRsdTunnel') as factory:
            rsd = factory.return_value.__aenter__.return_value
            rsd.udid, rsd.product_version = 'wrong', '27.0'
            rsd.peer_info = {'Services': {}}
            with self.assertRaisesRegex(ValueError, 'match'):
                async with tunnel(UID):
                    self.fail('wrong phone')
            rsd.udid = UID
            with self.assertRaisesRegex(ValueError, 'Developer Mode'):
                async with tunnel(UID):
                    self.fail('unsupported phone')

    async def test_video_requires_local_origin_and_current_session(self):
        from aiohttp import web
        from aiohttp.test_utils import make_mocked_request
        from app import application
        import sqlite3
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        app=application(db)
        host='127.0.0.1:8766'
        async def call(origin):
            req=make_mocked_request('GET','/api/sandbox/video?session=invalid',
                                    headers={'Host':host, 'Origin':origin},app=app)
            req._match_info=await app.router.resolve(req)
            return await app.middlewares[0](req,req._match_info.handler)
        with self.assertRaises(web.HTTPForbidden):
            await call('https://example.org')
        self.assertEqual((await call('http://'+host)).status,400)
