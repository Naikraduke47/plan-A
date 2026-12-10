"""Contract tests for desktop arming, account policy, Stop and webhook re-delivery."""
import io
import json
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from demo_target import DemoTarget, read_trade_target
from mt5_worker import desktop_signal, process, run_desktop
from receiver import SENDERS, application, route
from signals import Journal


class DesktopTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.app = application(self.state, Decimal("0.10"))
        self.route = route(self.state)
        self.journal = Journal(self.state / "alerts.sqlite3")
        self.target = DemoTarget(4567, self.state / "terminal64.exe")
        self.now = time.time()
        self.session = "a" * 32

    def text(self, key, sent):
        stamp = datetime.fromtimestamp(sent, timezone.utc).isoformat()
        return (f"BUY SIGNAL: XAUUSD\nEntry: 3000\nSL: 2990\nTP: 3010\nLot Size: 0.28\n"
                f"Signal-ID: {key}\nSent-At: {stamp}")

    def post(self, msg):
        body = msg.encode()
        env = {"PATH_INFO": self.route, "REMOTE_ADDR": min(SENDERS), "wsgi.url_scheme": "https",
               "REQUEST_METHOD":"POST", "CONTENT_TYPE":"text/plain", "CONTENT_LENGTH":str(len(body)),
               "wsgi.input":io.BytesIO(body)}
        response = self.app(env, lambda code, headers: None)
        return json.loads(b"".join(response))["result"]

    def test_restart_never_replays_and_only_new_deduplicated_alert_trades(self):
        a = self.text("a", self.now)
        self.assertEqual(self.post(a), "recorded")
        self.journal.desktop_update(self.session, self.now - 1, "running", {}, "demo")
        self.assertEqual(self.post(a), "duplicate")
        self.assertEqual(self.post(self.text("late", self.now - 3)), "recorded")
        b = self.text("b", self.now)
        self.assertEqual(self.post(b), "queued")
        self.assertEqual(self.post(b), "duplicate")
        signal = self.journal.next("demo")
        self.assertEqual(signal.signal_id, "market@b")
        self.assertEqual(desktop_signal(signal, self.target).lots, "0.01")
        with self.assertRaisesRegex(ValueError, "limit"):
            desktop_signal(signal, replace(self.target, account_type="real"))
        self.journal.restart()
        self.assertIsNone(self.journal.next("demo"))
        self.assertEqual(self.post(b), "duplicate")

    def test_one_shot_tests_and_unidentified_market_message_cannot_leak_into_queue(self):
        self.journal.desktop_update(self.session, self.now - 1, "running", {}, "demo")
        self.assertEqual(self.post(self.text("x", self.now).split("\nSignal-ID:")[0]), "planb_observed_signal")
        self.assertIsNone(self.journal.next("demo"))
        self.journal.announce("demo")
        self.journal.restart()
        self.journal.announce("demo")  # legacy worker (desktop session closed)
        self.assertEqual(self.post(self.text("legacy", self.now)), "recorded")

    def test_stop_during_final_form_verification(self):
        self.journal.desktop_update(self.session, self.now - 1, "running", {}, "demo")
        self.post(self.text("stop", self.now))
        signal = self.journal.next("demo")
        form = Mock()
        submitted = []
        def click(s, before_dispatch):
            before_dispatch()
            submitted.append(s)
        form.click.side_effect = click
        stopped = Mock(side_effect=[False, False, True])
        process(self.journal, signal, "demo", Mock(), lambda: form, stopped, desktop_target=self.target)
        self.assertFalse(submitted)
        self.assertEqual(self.journal.recent()[0]["status"], "skipped")

    def test_explicit_real_profile_has_no_effect_on_default_demo_rule(self):
        self.target.terminal.touch()
        profile = self.state / "trade-target.json"
        data = dict(login=42, server="Example-Real", symbol="GOLD", terminal=str(self.target.terminal),
                    account_type="real", max_lot="0.05")
        profile.write_text(json.dumps(data))
        self.assertEqual(read_trade_target(profile).order_lots("0.04"), Decimal("0.04"))
        self.assertEqual(self.target.order_lots("0.04"), Decimal("0.01"))
        data["max_lot"] = "1.0"
        profile.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            read_trade_target(profile)

    def test_old_worker_cannot_report_ready_on_fresh_start(self):
        absent = self.state / "uninstalled.sqlite3"
        self.assertEqual(Journal.desktop_status(absent, self.session)["state"], "starting")
        self.assertFalse(absent.exists())
        self.journal.desktop_update(self.session, self.now - 1, "running", {}, "live")
        self.assertEqual(Journal.desktop_status(self.journal.path, "b" * 32)["state"], "starting")
        with patch("signals.time.time", return_value=self.now + 31):
            self.assertEqual(Journal.desktop_status(self.journal.path, self.session)["state"], "review")

    def test_upgrade_recognizes_failed_initial_setup_on_an_unused_stopped_install(self):
        profile = self.state.parent / "demo-target.json"
        reason = f"Configure the demo login and full MT5 terminal64.exe path in {profile}"
        self.journal.desktop_update(self.session, self.now, "review", {"account": "", "reason": reason})
        (self.state / "mt5-worker.stop").touch()
        self.assertEqual(Journal.desktop_status(self.journal.path, self.session),
                         {"state": "stopped", "account": "", "reason": reason})
        self.post(self.text("existing", self.now))
        self.assertEqual(Journal.desktop_status(self.journal.path, self.session)["state"], "review")

    def test_full_desktop_loop_starts_accepts_exactly_one_and_stops(self):
        import mt5_screen
        stop = self.state / "mt5-worker.stop"
        feed_module = Mock()
        calls = 0
        def poll(stopped):
            nonlocal calls
            calls += 1
            self.assertFalse(stopped())
            if calls == 1:
                self.assertEqual(Journal.desktop_status(self.journal.path, self.session)["state"], "running")
                message = self.text("new", time.time())
                self.assertEqual(self.post(message), "queued")
                self.assertEqual(self.post(message), "duplicate")
            else:
                stop.touch()
        feed_module.PendingFeed.return_value.poll.side_effect = poll
        broker, form = Mock(), Mock()
        broker.symbol = "XAUUSD"
        broker.validate.return_value = (Mock(ask=3000, bid=2999.99), 0.01)
        broker.confirm.return_value = "order=42 deal=24"
        form.click.side_effect = lambda s, before_dispatch: before_dispatch()
        with (patch.dict(sys.modules, planb_pending=feed_module),
              patch("demo_target.use_desktop_target", return_value=self.target),
              patch.object(mt5_screen, "DemoTerminal", return_value=broker),
              patch.object(mt5_screen, "OrderForm", return_value=form),
              patch.object(mt5_screen, "mt5") as terminal):
            terminal.positions_get.return_value = ()
            terminal.orders_get.return_value = ()
            run_desktop(self.state, self.session)
        self.assertEqual(form.click.call_count, 1)
        self.assertEqual(form.click.call_args.args[0].lots, "0.01")
        self.assertEqual(self.journal.recent()[0]["status"], "filled")
        self.assertEqual(Journal.desktop_status(self.journal.path, self.session)["state"], "stopped")

    def test_crash_at_submit_requires_same_pinned_account_and_actual_volume(self):
        self.journal.desktop_update(self.session, self.now - 1, "running", {}, "demo")
        self.post(self.text("crash", self.now))
        original = self.journal.next("demo")
        effective = desktop_signal(original, self.target)
        self.journal.submit_desktop(effective, self.target, "dispatch authorized")
        self.journal.restart()
        self.assertEqual(self.journal.uncertain(), [original])
        self.assertIsNone(self.journal.next("demo"))
        self.assertEqual(self.journal.bound_signal(original, self.target), effective)
        for other in (replace(self.target, login=12345), replace(self.target, account_type="real"),
                      replace(self.target, server="InterStellarFinancial-Demo")):
            with self.subTest(target=other), self.assertRaisesRegex(ValueError, "different pinned"):
                self.journal.bound_signal(original, other)

    def test_early_stop_wins_before_mt5_startup(self):
        import mt5_screen
        (self.state / "mt5-worker.stop").touch()
        with (patch.dict(sys.modules, planb_pending=Mock()),
              patch.object(mt5_screen, "DemoTerminal") as broker, patch.object(mt5_screen, "mt5")):
            run_desktop(self.state, self.session)
        broker.assert_not_called()
        self.assertEqual(Journal.desktop_status(self.journal.path, self.session)["state"], "stopped")

    def test_real_pin_rejects_other_account_type_and_wrong_login(self):
        import mt5_screen
        target = replace(self.target, account_type="real", broker_symbol="XAUUSD", server="Test-Real")
        broker = object.__new__(mt5_screen.DemoTerminal)
        m = mt5_screen.mt5
        account = SimpleNamespace(login=target.login, server=target.server, trade_allowed=True,
                                  trade_mode=m.ACCOUNT_TRADE_MODE_REAL, margin_mode=m.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)
        terminal = SimpleNamespace(connected=True, path=str(target.terminal.parent))
        with (patch.object(mt5_screen, "local_target", return_value=target),
              patch.object(m, "account_info", return_value=account), patch.object(m, "terminal_info", return_value=terminal)):
            self.assertEqual(broker.account(), account)
            account.login += 1
            with self.assertRaisesRegex(ValueError, "wrong account"):
                broker.account()
            account.login = target.login
            account.trade_mode = m.ACCOUNT_TRADE_MODE_DEMO
            with self.assertRaisesRegex(ValueError, "wrong account"):
                broker.account()
