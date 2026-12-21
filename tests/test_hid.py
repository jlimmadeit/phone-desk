import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from pymobiledevice3.remote.core_device.hid_service import (
    TOUCHSCREEN_STATE_CONTACT, TOUCHSCREEN_STATE_RELEASE, UniversalHIDServiceService,
)
from server.coredevice import Video
from server.devices import Phone


class InputTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.link = AsyncMock()
        self.link.reader = asyncio.StreamReader()
        # Use the pinned RemoteXPC frame parser with a synthetic peer.
        from pymobiledevice3.remote.remotexpc import RemoteXPCConnection
        peer = RemoteXPCConnection(('::1', 1))
        async def read_frame():
            peer._reader = self.link.reader
            return await peer._receive_next_data_frame()
        self.link._receive_next_data_frame = read_frame
        self.link.writer = Mock()
        self.link.writer.is_closing.return_value = False
        self.link.send_receive_request.side_effect = AssertionError('No HID queries on a touch channel')
        self.rsd = SimpleNamespace(
            service=SimpleNamespace(address=('::1', 1)),
            peer_info={'Services': {UniversalHIDServiceService.SERVICE_NAME: {}}},
            start_remote_service=Mock(return_value=self.link),
        )
        self.video = Video(self.rsd)
        self.video.stream._active_service = object()
        self.video.stream._stream_ready.set()
        self.video.stream._last_good_au_t = asyncio.get_running_loop().time()
        self.phone = Phone('usb-test', 'Phone', 'coredevice')
        self.phone.video = self.video
        self.addAsyncCleanup(self.video.touch.close)

    def states(self):
        return [call.args[0]['payload']['send']['_0'][3]
                for call in self.link.send_request.await_args_list]

    async def test_silent_link_after_release_cannot_report_sent_or_repeat_tap(self):
        async def disconnect_on_release(_):
            if self.states()[-1] == TOUCHSCREEN_STATE_RELEASE:
                self.link.reader.feed_eof()

        self.link.send_request.side_effect = disconnect_on_release
        with self.assertRaisesRegex(ValueError, 'unconfirmed'):
            await self.phone.control('tap', [.25, .75])
        self.assertNotEqual(self.phone.touch_state, 'Sent')
        self.assertEqual(self.states(), [TOUCHSCREEN_STATE_CONTACT, TOUCHSCREEN_STATE_RELEASE])
        self.link.close.assert_awaited_once()

    async def test_two_taps_share_a_channel_and_send_only_contact_and_release(self):
        for _ in range(2):
            await self.phone.control('tap', [.25, .75])
        self.assertEqual(self.states(), [TOUCHSCREEN_STATE_CONTACT, TOUCHSCREEN_STATE_RELEASE] * 2)
        self.link.send_receive_request.assert_not_called()
        self.link.connect.assert_awaited_once()
        self.link.close.assert_not_awaited()

    async def test_restart_closes_touch_channel_and_next_tap_uses_a_new_one(self):
        await self.phone.control('tap', [.5, .2])
        self.video.stream._ensure_fresh_stream = AsyncMock()
        await self.video.start_source(restart=True)
        self.link.close.assert_awaited_once()
        await self.phone.control('tap', [.25, .6])
        self.assertEqual(self.link.connect.await_count, 2)
        self.assertEqual(self.states(), [TOUCHSCREEN_STATE_CONTACT, TOUCHSCREEN_STATE_RELEASE] * 2)

    async def test_lost_idle_connection_reopens_only_before_contact(self):
        await self.video.touch.prepare()
        self.assertEqual(self.states(), [])
        self.link.reader.feed_eof()
        async def connect():
            self.link.reader = asyncio.StreamReader()
        self.link.connect.side_effect = connect
        await self.phone.control('tap', [.2, .4])
        self.assertEqual(self.link.connect.await_count, 2)
        self.assertEqual(self.states(), [TOUCHSCREEN_STATE_CONTACT, TOUCHSCREEN_STATE_RELEASE])

    async def test_pause_during_input_setup_blocks_contact(self):
        async def pause():
            self.video.stream._stream_ready.clear()

        self.link.connect.side_effect = pause
        with self.assertRaisesRegex(ValueError, 'not sent'):
            await self.phone.control('tap', [.5, .5])
        self.assertEqual(self.states(), [])

    async def test_cancelled_hold_releases_once_and_discards_the_connection(self):
        down = asyncio.Event()
        async def write(_):
            down.set()

        self.link.send_request.side_effect = write
        task = asyncio.create_task(self.phone.control('drag', [.5, .8, .5, .2], 1))
        await asyncio.wait_for(down.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.states(), [TOUCHSCREEN_STATE_CONTACT, TOUCHSCREEN_STATE_RELEASE])
        self.link.close.assert_awaited_once()

    async def test_idle_connection_reopens_on_local_transport_error_without_any_input(self):
        await self.video.touch.maintain()
        self.link.reader.set_exception(ConnectionResetError())
        async def connect():
            self.link.reader = asyncio.StreamReader()
        self.link.connect.side_effect = connect
        await self.video.touch.maintain()
        self.assertEqual(self.link.connect.await_count, 2)
        self.link.send_receive_request.assert_not_called()
        self.link.send_request.assert_not_called()

    async def test_repeated_setup_timeouts_are_logged_without_sending_or_replaying(self):
        async def stall():
            await asyncio.sleep(1)

        self.link.connect.side_effect = stall
        with self.assertLogs('server.hid_input', level='WARNING') as events:
            with self.assertRaisesRegex(ValueError, 'not sent'):
                await self.phone.control('tap', [.12345, .67891])
        self.assertEqual(self.phone.touch_state, 'Not sent')
        self.assertEqual(self.states(), [])
        self.assertIn('stage=connect', events.output[0])
        self.assertIn('elapsed_ms=', events.output[0])
        self.assertNotIn('12345', str(events.output))
        self.link.connect.side_effect = None
        await self.video.touch.maintain()
        self.assertIsNotNone(self.video.touch.hid)
        self.assertEqual(self.states(), [])

    async def test_fast_eof_leaves_the_remaining_time_for_a_slow_reconnect(self):
        async def connect():
            if self.link.connect.await_count == 1:
                raise asyncio.IncompleteReadError(b'', 9)
            await asyncio.sleep(.21)

        self.link.connect.side_effect = connect
        await self.phone.control('tap', [.2, .4])
        self.assertEqual(self.states(), [TOUCHSCREEN_STATE_CONTACT, TOUCHSCREEN_STATE_RELEASE])

    async def test_idle_checks_never_issue_requests_or_reopen_a_working_channel(self):
        for _ in range(10):
            await self.video.touch.maintain()
        self.link.connect.assert_awaited_once()
        self.link.send_request.assert_not_called()
        self.link.send_receive_request.assert_not_called()

    async def test_pending_handshake_bytes_do_not_hide_idle_disconnect(self):
        from hyperframe.frame import SettingsFrame
        await self.video.touch.prepare()
        self.link.reader.feed_data(SettingsFrame(flags=['ACK']).serialize())
        self.link.reader.feed_eof()
        await asyncio.sleep(.01)
        async def reconnect():
            self.link.reader = asyncio.StreamReader()
        self.link.connect.side_effect = reconnect
        await self.phone.control('tap', [.25, .75])
        self.assertEqual(self.link.connect.await_count, 2)
        self.assertEqual(self.states(), [TOUCHSCREEN_STATE_CONTACT, TOUCHSCREEN_STATE_RELEASE])

    async def test_peer_reset_after_write_is_unconfirmed_without_replay(self):
        from hyperframe.frame import GoAwayFrame
        async def end_stream(_):
            if self.states()[-1] == TOUCHSCREEN_STATE_RELEASE:
                asyncio.get_running_loop().call_soon(self.link.reader.feed_data, GoAwayFrame().serialize())
        self.link.send_request.side_effect = end_stream
        with self.assertRaisesRegex(ValueError, 'unconfirmed'):
            await self.phone.control('tap', [.25, .75])
        self.assertEqual(self.phone.touch_state, 'Unconfirmed')
        self.assertEqual(self.states(), [TOUCHSCREEN_STATE_CONTACT, TOUCHSCREEN_STATE_RELEASE])
        self.link.close.assert_awaited_once()

    async def test_long_idle_reconnects_only_when_input_arrives(self):
        await self.video.touch.prepare()
        self.video.touch.last_use = 0
        await self.video.touch.maintain()
        self.link.connect.assert_awaited_once()
        await self.phone.control('tap', [.25, .75])
        self.assertEqual(self.link.connect.await_count, 2)
        self.assertEqual(self.states(), [TOUCHSCREEN_STATE_CONTACT, TOUCHSCREEN_STATE_RELEASE])


class LegacyTunnelTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_daemon_uses_only_the_selected_paired_usb_phone(self):
        from unittest.mock import patch
        from server import hid_input as hid
        with patch.object(hid, 'get_tunneld_device_by_udid', return_value=None), \
             patch.object(hid, 'UserspaceRsdTunnel') as tunnel, \
             patch.object(hid, 'send_gesture') as send:
            link = tunnel.return_value.__aenter__.return_value
            link.udid = 'other'
            with self.assertRaises(ValueError):
                await hid.dispatch('usb', 'home', .3, [])
            send.assert_not_called()
            link.udid = 'usb'
            await hid.dispatch('usb', 'home', .3, [])
            tunnel.assert_called_with(serial='usb', autopair=False, remotepairing_fallback=False)
            send.assert_awaited_once_with(link, 'home', .3, [])

    async def test_legacy_tap_requires_device_authorization(self):
        from unittest.mock import patch
        from server import hid_input as hid
        with patch('pymobiledevice3.remote.core_device.hid_service.touch_session') as session, \
             patch.object(hid, 'send_touch') as send:
            session.return_value.__aenter__.side_effect = ValueError(
                'Remote control requires iOS 27.0 or later on this device.')
            with self.assertRaisesRegex(ValueError, 'requires iOS 27'):
                await hid.legacy_gesture(object(), 'tap', .3, [10, 20])
            send.assert_not_called()
