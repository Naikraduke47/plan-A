import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import MetaTrader5 as mt5
import demo_target
from demo_target import DemoTarget, SERVER
from mt5_worker import run_desktop
from signals import Journal


class StartSession(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(TemporaryDirectory()))
        self.session = "d" * 32
        self.stop = self.state / "mt5-worker.stop"
        self.terminal = self.state / "terminal64.exe"
        self.terminal.touch()
        self.saved = DemoTarget(1111, self.terminal)
        self.account = SimpleNamespace(login=2222, server=SERVER, trade_allowed=True,
            trade_mode=mt5.ACCOUNT_TRADE_MODE_REAL, margin_mode=mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)
        self.enterContext(patch.object(demo_target, "_desktop_target", None))
        self.enterContext(patch.object(demo_target, "_demo_target", return_value=self.saved))
        self.enterContext(patch.dict("os.environ", LOCALAPPDATA=str(self.state)))
        self.windows = self.enterContext(patch("first_run_ui.terminal_windows", return_value={self.terminal: 1}))
        self.init = self.enterContext(patch.object(mt5, "initialize", return_value=True))
        self.enterContext(patch.object(mt5, "terminal_info", return_value=SimpleNamespace(path=str(self.state), connected=True)))
        self.enterContext(patch.object(mt5, "account_info", return_value=self.account))
        self.enterContext(patch.object(mt5, "shutdown"))
        for name in ("positions_get", "orders_get"):
            self.enterContext(patch.object(mt5, name, return_value=()))
        self.enterContext(patch("trading_clock.reference_offset", return_value=0.1))
        self.enterContext(patch("mt5_screen.OrderForm"))
        self.enterContext(patch("mt5_screen.DemoTerminal.connect", return_value=self.account))
        self.dialog = self.enterContext(patch("mt5_worker.confirm_live", return_value=False))
        self.feed = self.enterContext(patch("planb_pending.PendingFeed"))
        self.db = Journal(self.state / "alerts.sqlite3")

    def status(self):
        return Journal.desktop_status(self.db.path, self.session)

    def mode(self):
        with closing(self.db.connect()) as db:
            return Journal.worker_mode(db)

    def test_decline_and_later_start_both_require_the_owner(self):
        for _ in range(2):
            run_desktop(self.state, self.session)
            self.assertEqual(self.status()["state"], "stopped")
            self.assertEqual(self.mode(), "capture")
        self.assertEqual(self.dialog.call_count, 2)
        self.feed.assert_not_called()
        self.assertEqual(demo_target.use_desktop_target(), self.saved)

    def test_approved_session_only_arms_after_confirmation(self):
        def owner(target, stop, heartbeat):
            heartbeat()
            self.assertEqual(self.status()["state"], "confirming")
            self.assertEqual(self.mode(), "capture")
            self.assertEqual(target.login, 2222)
            return True

        def poll(stopped):
            self.assertEqual(self.mode(), "live")
            self.stop.touch()
        self.dialog.side_effect = owner
        self.feed.return_value.poll.side_effect = poll
        run_desktop(self.state, self.session)
        self.assertEqual(self.mode(), "capture")
        self.assertNotIn("2222", json.dumps(self.status()))
        self.assertFalse((self.state / "trade-target.json").exists())

    def test_changed_account_during_confirmation_never_arms(self):
        def approve(*args):
            self.account.login += 1
            return True
        self.dialog.side_effect = approve
        with self.assertRaisesRegex(ValueError, "wrong account"):
            run_desktop(self.state, self.session)
        self.feed.assert_not_called()
        self.assertEqual(self.mode(), "capture")

    def test_different_account_since_panel_click_cannot_arm(self):
        with patch.dict("os.environ", NONG_ZUUS_EXPECTED_ACCOUNT=self.saved.identity):
            with self.assertRaisesRegex(ValueError, "wrong account"):
                run_desktop(self.state, self.session)
        self.dialog.assert_not_called()
        self.feed.assert_not_called()
        self.assertEqual(self.mode(), "capture")

    def test_changed_demo_before_poll_disarms_without_live_prompt(self):
        self.account.trade_mode = mt5.ACCOUNT_TRADE_MODE_DEMO
        def switch(stopped):
            self.assertEqual(self.mode(), "demo")
            self.account.trade_mode = mt5.ACCOUNT_TRADE_MODE_REAL
            stopped()
        self.feed.return_value.poll.side_effect = switch
        with self.assertRaisesRegex(ValueError, "wrong account"):
            run_desktop(self.state, self.session)
        self.dialog.assert_not_called()
        self.assertEqual(self.mode(), "capture")
        self.assertEqual(self.status()["state"], "review")

    def test_stop_wins_during_confirmation(self):
        def stop(*args):
            self.stop.touch()
            return True
        self.dialog.side_effect = stop
        run_desktop(self.state, self.session)
        self.assertEqual(self.mode(), "capture")
        self.feed.assert_not_called()

    def test_management_must_be_available_before_arming(self):
        self.account.trade_mode = mt5.ACCOUNT_TRADE_MODE_DEMO
        self.account.trade_expert = False
        info = SimpleNamespace(path=str(self.state),connected=True,trade_allowed=True,tradeapi_disabled=False)
        with patch.object(mt5,"terminal_info",return_value=info):
            with self.assertRaisesRegex(ValueError,"API"):
                run_desktop(self.state,self.session,manage=True)
        self.feed.assert_not_called()
        self.assertEqual(self.mode(),"capture")

    def test_other_server_contest_and_closed_terminal_rejected(self):
        self.account.server = "Other"
        with self.assertRaisesRegex(ValueError, "Castle"):
            demo_target.use_desktop_target(for_session=True)
        self.account.server = SERVER
        self.account.trade_mode = mt5.ACCOUNT_TRADE_MODE_CONTEST
        with self.assertRaises(ValueError):
            demo_target.use_desktop_target(for_session=True)
        self.windows.return_value = {}
        self.init.reset_mock()
        with self.assertRaises(ValueError):
            demo_target.use_desktop_target(for_session=True)
        self.init.assert_not_called()
        self.dialog.assert_not_called()
