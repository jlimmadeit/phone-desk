import json
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import make_mocked_request
from app import Desk, application
from server.accounts import Accounts
from server.devices import Phone


class AccountTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.desk = Desk(self.db)
        self.accounts = self.desk.accounts

    def test_restart_keeps_selection_and_counts_separate_by_phone_and_app(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'test.sqlite'
            db = sqlite3.connect(path)
            a = Accounts(db)
            a.add('one', 'Instagram', ' @Alice ')
            first = a.list('one')[0]['id']
            a.record('one', first, 17)
            a.add('one', 'TikTok', 'alice')
            a.add('two', 'Instagram', 'alice')
            with self.assertRaises(ValueError):
                a.add('one', 'Instagram', 'ALICE')
            with self.assertRaises(ValueError):
                a.record('two', first, 10)
            db.close()
            db = sqlite3.connect(path)
            try:
                a = Accounts(db)
                self.assertEqual([(r['selected'], r['total']) for r in a.list('one')],
                                 [(False, 17), (True, 0)])
                self.assertEqual(a.list('two')[0]['total'], 0)
                a.select('one', first)
                self.assertTrue(a.list('one')[0]['selected'])
            finally:
                db.close()

    def test_correction_cannot_erase_yesterdays_count(self):
        a = self.accounts
        a.add('one', 'Instagram', 'test')
        account = a.list('one')[0]['id']
        with patch('server.accounts.date') as clock:
            clock.today.return_value = date(2025, 1, 1)
            a.record('one', account, 18)
            clock.today.return_value = date(2025, 1, 2)
            a.record('one', account, 3)
            a.record('one', account, -1)
            for delta in (-3, 1.5, False, 0, 10001):
                with self.assertRaises(ValueError):
                    a.record('one', account, delta)
            self.assertEqual(a.list('one')[0]['today'], 2)
            self.assertEqual(a.list('one')[0]['total'], 20)
            self.assertEqual(a.history('one', account),
                             [dict(day='2025-01-02', count=2), dict(day='2025-01-01', count=18)])

    async def test_count_only_completed_vertical_swipes_while_tracking(self):
        phone = Phone('usb', 'Test', 'coredevice')
        self.desk.add(phone)
        self.accounts.add('usb', 'Instagram', 'me')
        swipe = [.5, .8, .5, .2]
        with patch.object(phone, '_control', new_callable=AsyncMock) as control:
            await phone.control('drag', swipe)
            phone.tracking = self.accounts.list('usb')[0]['id']
            for points in (swipe, [.2,.7,.9,.4], [.5,.2,.5,.9], [.4,.5,.4,.46]):
                await phone.control('drag', points)
            control.side_effect = ValueError('Disconnected')
            with self.assertRaises(ValueError):
                await phone.control('drag', swipe)
            control.side_effect = None
            await phone.control('home', [])
            await phone.control('drag', swipe)
        self.assertIsNotNone(phone.tracking)
        self.assertEqual(self.accounts.list('usb')[0]['total'], 2)

    async def test_automatic_motion_deduplicates_tabs_and_usb_swipes(self):
        self.accounts.add('usb', 'Instagram', 'me')
        phone = Phone('usb', 'Test', 'usb')
        self.desk.add(phone)
        account = phone.tracking
        self.assertIsNotNone(account)
        self.assertFalse(phone.observed_scroll(account))  # stale preview
        with patch.object(phone, 'fresh', return_value=True), patch.object(phone, '_control'):
            self.assertFalse(phone.observed_scroll(account+1))
            async with phone.lock:
                self.assertFalse(phone.observed_scroll(account))
            self.assertTrue(phone.observed_scroll(account))
            self.assertFalse(phone.observed_scroll(account))
            phone.ignore_motion_until = 0
            await phone.control('drag', [.5,.8,.5,.2])
            self.assertFalse(phone.observed_scroll(account))
        self.assertEqual(self.accounts.list('usb')[0]['today'], 2)
        await self.desk.remove('usb')
        offline, = self.accounts.offline(self.desk.phones)
        self.assertEqual(offline['accounts'][0]['total'], 2)
        self.accounts.pause('usb', True)
        replacement = Phone('usb', 'Test', 'usb')
        self.desk.add(replacement)
        self.assertIsNone(replacement.tracking)
        self.assertFalse(self.accounts.offline(self.desk.phones))

    async def test_session_and_account_switch(self):
        app = application(self.db)
        async def call(op, body=None):
            req = make_mocked_request('POST' if body else 'GET', '/api/'+op, app=app,
                headers={'Host':'127.0.0.1:8766', 'Origin':'http://127.0.0.1:8766',
                         'Content-Type':'application/json'})
            req.json = AsyncMock(return_value=body)
            req._match_info = await app.router.resolve(req)
            res = await app.middlewares[0](req, req._match_info.handler)
            return res.status, json.loads(res.body)
        _, state = await call('phones')
        path = 'sandbox/accounts?session='+state['phones'][0]['session']
        add = dict(action='add', platform='Instagram', handle='alpha')
        self.assertEqual((await call('sandbox/accounts?session=old', add))[0], 400)
        _, data = await call(path, add)
        first = data['accounts'][0]['id']
        track = dict(action='track', account=first)
        self.assertEqual((await call(path, track))[1]['tracking'], first)
        _, data = await call(path, dict(add, handle='beta'))
        self.assertEqual(data['tracking'], data['accounts'][1]['id'])
        self.assertEqual((await call(path, track))[0], 400)
        self.assertEqual((await call(path, dict(action='adjust',account=first,delta=3)))[0], 200)
        _, history = await call(path, dict(action='history',account=first))
        self.assertEqual(history['days'][0]['count'], 3)


class DirectSwipeTests(unittest.IsolatedAsyncioTestCase):
    async def test_direct_phone_desk_helper_records_on_the_correct_phone(self):
        from server import hid_input
        from types import SimpleNamespace
        from aiohttp.test_utils import TestServer
        # Exercise the real HTTP handler with two simulated USB phones.
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        desk = Desk(db)
        for uid in ('first', 'second'):
            desk.accounts.add(uid, 'Instagram', 'example')
            phone = Phone(uid, 'iPhone', 'usb')
            phone.fresh = lambda: True
            desk.add(phone)
        with patch('app.Desk',return_value=desk):
            app = application(db)
        app.cleanup_ctx.clear()
        async with TestServer(app) as server:
            link = SimpleNamespace(udid='second', peer_info={'Services': {
                hid_input.UniversalHIDServiceService.SERVICE_NAME: {}}})
            with patch('app.PORT', server.port), \
                 patch.dict('os.environ', PORT=str(server.port)), \
                 patch.object(hid_input.UniversalHIDServiceService, '__aenter__', new_callable=AsyncMock), \
                 patch.object(hid_input.UniversalHIDServiceService, '__aexit__', return_value=False), \
                 patch.object(hid_input, 'send_touch', new_callable=AsyncMock) as touch:
                async def swipe():
                    await hid_input.send_gesture(link, 'drag', .28, [29491,48299,29491,15073])
                await swipe()
                self.assertEqual(desk.accounts.list('second')[0]['total'], 1)
                self.assertEqual(desk.accounts.list('first')[0]['total'], 0)
                self.assertFalse(phone.observed_scroll(phone.tracking))
                phone.ignore_motion_until = 0
                touch.side_effect = ValueError('unconfirmed')
                with self.assertRaises(ValueError):
                    await swipe()
                touch.side_effect = None
                await hid_input.send_gesture(link, 'drag', .28, [29491,15073,29491,48299])
                self.assertEqual(desk.accounts.list('second')[0]['total'], 1)
                phone.tracking = None
                await swipe()
                self.assertEqual(desk.accounts.list('second')[0]['total'], 1)
