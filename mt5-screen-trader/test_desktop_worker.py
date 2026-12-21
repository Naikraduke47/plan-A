"""Contract tests for desktop arming, account policy, Stop and webhook re-delivery."""
import io
import json
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from demo_target import DemoTarget, read_trade_target
from mt5_worker import process, run_desktop
from receiver import SENDERS, application, route
from signals import Journal


class DesktopTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.app = application(self.state)
        self.route = route(self.state)
        self.journal = Journal(self.state / "alerts.sqlite3")
        self.target = DemoTarget(4567, self.state / "terminal64.exe")
        self.now = time.time()
        self.session = "a" * 32

    def text(self, key, sent):
        stamp = datetime.fromtimestamp(sent, timezone.utc).isoformat()
        return (f"BUY SIGNAL: XAUUSD\nEntry: 3000\nSL: 2990\nTP: 3010\nLot Size: 0.28\n"
                f"Signal-ID: {key}\nSent-At: {stamp}")

    def post(self, msg, media="text/plain", suffix=""):
        body = msg.encode()
        env = {"PATH_INFO": self.route + suffix, "REMOTE_ADDR": min(SENDERS), "wsgi.url_scheme": "https",
               "REQUEST_METHOD":"POST", "CONTENT_TYPE":media, "CONTENT_LENGTH":str(len(body)),
               "wsgi.input":io.BytesIO(body)}
        response = self.app(env, lambda code, headers: None)
        return json.loads(b"".join(response))["result"]

    def test_concurrent_versioned_market_and_replays_click_once_per_stream(self):
        self.paired_market(shared=False)

    def test_shared_url_concurrent_market_and_replays_click_once_per_stream(self):
        self.paired_market(shared=True)

    def test_old_pine_split_urls_and_replays_click_once_per_stream(self):
        self.paired_market(shared=False, short=True)

    def test_header_only_shared_url_and_replays_click_once_per_stream(self):
        self.paired_market(shared=True, short=True)

    def test_local_market_boundary_and_restart(self):
        self.app = application(self.state, allow_received_market=True)
        msg = self.text("key", self.now).split("\nSignal-ID:")[0]
        base = 1800000000 - 1
        with patch("time.time", return_value=base) as clock:
            self.assertEqual(self.post(msg, suffix="/v2"), "recorded")
            self.journal.restart()
            self.app = application(self.state, allow_received_market=True)
            clock.return_value += 60
            self.journal.desktop_update(self.session, base + 59, "running", {}, "demo")
            self.assertEqual(self.post("PlanB-Version: V2\n" + msg), "duplicate")
            self.assertIsNone(self.journal.next("demo"))
            clock.return_value += 1
            self.assertEqual(self.post(msg, suffix="/v2"), "queued")
            clock.return_value += 90
            self.assertEqual(self.post(msg, suffix="/v2"), "duplicate")

    def test_local_market_strict_validation_and_price(self):
        self.app = application(self.state, allow_received_market=True)
        self.journal.desktop_update(self.session, self.now - 1, "running", {}, "demo")
        msg = self.text("key", self.now).split("\nSignal-ID:")[0]
        self.assertEqual(self.post(msg), "planb_observed_signal")
        for bad in ("PlanB-Version: V3\n" + msg, msg + "\nSignal-ID: key",
                    msg + "\nSent-At: bad", msg + "\nTest-ID: bad",
                    msg.replace("3010", "2900"), msg.replace("XAUUSD", "EURUSD")):
            self.assertEqual(self.post(bad, suffix="/v2"), "invalid_message")
        self.assertEqual(self.post(self.text("expired", self.now-90), suffix="/v2"), "signal_expired")
        filled = msg.replace("BUY SIGNAL", "BUY STOP FILLED (ออเดอร์เติมแล้ว ห้ามเข้าซ้ำ)")
        self.assertEqual(self.post(filled, suffix="/v2"), "planb_observed_filled")
        self.assertIsNone(self.journal.next("demo"))
        sell = "🔴 SELL SIGNAL: XAUUSD Entry: 3000 SL: 3010 TP: 2990 Lot Size: 0.01"
        self.assertEqual(self.post(sell, suffix="/v2"), "queued")
        self.assertEqual(self.post(sell, suffix="/v2"), "duplicate")
        broker, form = Mock(), Mock()
        dispatch = Mock()
        def click(signal, before_dispatch):
            before_dispatch()
            dispatch(signal)
        form.click.side_effect = click
        broker.validate.return_value = (SimpleNamespace(bid=2997.99, ask=2998), 0.01)
        process(self.journal, self.journal.next("demo"), "demo", broker, lambda: form,
                lambda: False, desktop_target=self.target, max_adverse_points=200)
        dispatch.assert_not_called()
        broker.confirm.assert_not_called()
        self.assertEqual(self.journal.recent()[0]["status"], "skipped")

    def paired_market(self, shared, short=False):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from entry_report import report
        from entry_price import DEFAULT_MAX_ADVERSE_POINTS
        from trade_policy import bindings
        from contextlib import closing
        from planb_pending import PendingFeed
        details = {"account_key": self.target.identity}
        self.journal.desktop_update(self.session, self.now - 1, "running", details, "demo")
        broker, form = Mock(), Mock()
        with patch("planb_pending.local_target", return_value=self.target):
            PendingFeed(self.journal, broker, self.now - 1)
        msg = self.text("same", self.now)
        data = dict(signal_id="same", sent_at=msg.split("Sent-At: ")[1], symbol="GOLD",
                    side="BUY", lots="0.28", entry=3000, sl=2990, tp=3010)
        if short:
            self.app = application(self.state, allow_received_market=True)
            msg = "🟢 " + msg.split("\nSignal-ID:")[0]
        gate = Barrier(4)
        def send(path):
            gate.wait(timeout=10)
            if shared:
                return (path, self.post(f"PlanB-Version: {path[1:].upper()}\n{msg}"))
            return (path, self.post(msg, suffix=path))
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(send, ["/v2", "/v3"] * 2))
        for suffix in ("/v2", "/v3"):
            self.assertCountEqual([r for path,r in results if path == suffix], ["queued", "duplicate"])
            if short:
                normalized = msg.replace("3000", "3000.00").removeprefix("🟢 ")
                self.assertEqual(self.post(normalized, suffix=suffix), "duplicate")
                self.assertEqual(self.post(f"PlanB-Version: {suffix[1:].upper()}\n{normalized}"), "duplicate")
                continue
            self.assertEqual(self.post(json.dumps(data), "application/json", suffix), "duplicate")
            self.assertEqual(self.post(msg.replace("0.28", "0.29"), suffix=suffix),
                             "signal_id already used with different data")
        broker.validate.return_value = (SimpleNamespace(bid=2999.9, ask=3000), 0.01)
        broker.confirm.side_effect = ["order=11 deal=12 position=11", "order=21 deal=22 position=21"]
        form.click.side_effect = lambda signal, before_dispatch: before_dispatch()
        for _ in range(2):
            signal = self.journal.next("demo")
            process(self.journal, signal, "demo", broker, lambda: form, lambda: False,
                    desktop_target=self.target, max_adverse_points=DEFAULT_MAX_ADVERSE_POINTS)
        self.assertIsNone(self.journal.next("demo"))
        self.assertEqual(form.click.call_count, 2)
        with closing(self.journal.connect()) as db:
            owned = bindings(db, self.target.identity)
            if short:
                self.assertCountEqual([b.source.split("@local@")[0] for b in owned.values()], ["v2","v3"])
            else:
                self.assertCountEqual([b.source for b in owned.values()], ["v2@same","v3@same"])
        from trade_policy import Item, management_target, follow_up
        from planb import scoped_event
        items = [Item("open", b.ticket, b.position, b.tag, False, b.side, b.lots, b.entry, b.sl, b.tp)
                 for b in owned.values()]
        for stream in (() if short else ("v2","v3")):
            now = time.time()
            move = scoped_event(dict(stage="BREAKEVEN", ref="same", symbol="XAUUSD",
                                     sent=now, move_sl_to="3000"), stream)
            target = management_target(items, owned, move["ref"])
            self.assertEqual(target[1].source, stream + "@same")
            self.assertEqual(follow_up(move, target, now=now, received=now, started=self.now-1), "protect")
        daily = report(self.journal.path, self.target.identity, "day")
        self.assertEqual((daily["total"], daily["entered"]), (2, 2))
        self.assertEqual({line.split("BUY")[0].strip()[-3:] for line in daily["rows"]}, {"V.2","V.3"})
        self.journal.restart()
        self.app = application(self.state, allow_received_market=short)
        for suffix in ("/v2", "/v3"):
            self.assertEqual(self.post(msg, suffix=suffix), "duplicate")

    def test_one_version_can_skip_when_second_price_check_moves(self):
        self.journal.desktop_update(self.session, self.now - 1, "running", {}, "demo")
        form, broker = Mock(), Mock()
        broker.confirm.return_value = "order=11 deal=12 position=11"
        form.click.side_effect = lambda signal, before_dispatch: before_dispatch()
        for suffix in ("/v3", "/v2"):
            self.assertEqual(self.post(self.text("same", self.now), suffix=suffix), "queued")
        for stream, ask in (("v3", 3000), ("v2", 3002.01)):
            broker.validate.return_value = (SimpleNamespace(bid=2999.9, ask=ask), 0.01)
            signal = self.journal.next("demo")
            self.assertEqual(signal.signal_id, f"market@{stream}@same")
            process(self.journal, signal, "demo", broker, lambda: form, lambda: False,
                    desktop_target=self.target, max_adverse_points=200)
        self.assertEqual([r["status"] for r in self.journal.recent()], ["skipped", "filled"])
        broker.confirm.assert_called_once()

    def test_versioned_routes_keep_unarmed_untimed_and_test_alerts_out_of_queue(self):
        msg = self.text("before", self.now)
        self.assertEqual(self.post(msg, suffix="/v2"), "recorded")
        self.journal.desktop_update(self.session, self.now - 1, "running", {}, "demo")
        self.assertEqual(self.post(msg, suffix="/v2"), "duplicate")
        self.assertEqual(self.post(msg, suffix="/v4"), "not found")
        self.assertEqual(self.post(msg, suffix="/v2/v3"), "not found")
        self.assertEqual(self.post(msg.split("Signal-ID")[0], suffix="/v2"), "planb_observed_signal")
        self.assertEqual(self.post(msg.replace("Signal-ID: before", "Test-ID: " + "a"*32),
                                   suffix="/v3"), "invalid_message")
        self.assertEqual(self.post(msg.replace("before", "v3@before")), "invalid_message")
        self.assertIsNone(self.journal.next("demo"))

    def test_pine_header_alone_cannot_authorize_market_or_a_demo_test(self):
        from activity import read_events
        self.journal.desktop_update(self.session, self.now - 1, "running",
                                    {"account_key": self.target.identity}, "demo")
        message = self.text("trade", self.now)
        for version in ("V2", "V3"):
            prefix = f"PlanB-Version: {version}\n"
            self.assertEqual(self.post(prefix + message.split("\nSignal-ID:")[0]), "planb_observed_signal")
            self.assertEqual(self.post(prefix + self.text("late", self.now - 90)), "signal_expired")
            self.assertEqual(self.post(prefix + message.replace("Signal-ID: trade", "Test-ID: " + "a"*32)),
                             "invalid_message")
        self.assertIsNone(self.journal.next("demo"))
        rows = [r for r in read_events(self.journal.path, self.target.identity) if not r.status]
        self.assertEqual([r.label[:3] for r in rows], ["V.3","V.2"])
        self.assertTrue(all("Signal-ID" in r.result for r in rows))

    def test_one_order_per_market_event_even_across_formats_with_existing_trades(self):
        from mt5_screen import check_available
        from order_management import DesktopBook
        self.journal.desktop_update(self.session, self.now - 1, "running", {}, "demo")
        broker, api, form = Mock(symbol="GOLD"), Mock(), Mock()
        broker.desktop_book = DesktopBook(api, self.journal, broker, self.target, False)
        broker.validate.side_effect = lambda *a, **kw: check_available(broker)
        broker.confirm.side_effect = ["order=11 deal=12 position=11", "order=21 deal=22 position=21"]
        manual = SimpleNamespace(symbol="GOLD", ticket=1, identifier=1, comment="", magic=0,
                                 type=api.POSITION_TYPE_BUY, reason=api.POSITION_REASON_CLIENT,
                                 volume=.3, price_open=3000, sl=2990, tp=3010)
        api.positions_get.return_value = (manual,)
        api.orders_get.return_value = (SimpleNamespace(**dict(vars(manual),ticket=2,volume_current=.1,
            type=api.ORDER_TYPE_BUY_STOP,reason=api.ORDER_REASON_CLIENT)),)
        def click(signal, before_dispatch):
            before_dispatch()
            api.positions_get.return_value += (SimpleNamespace(**dict(vars(manual),
                ticket=11,identifier=11,comment=signal.tag,volume=.28)),)
        form.click.side_effect = click
        for key in ("first", "second"):
            data = dict(signal_id=key, sent_at=datetime.fromtimestamp(self.now, timezone.utc).isoformat(),
                        symbol="GOLD", side="BUY", lots="0.28", entry=3000, sl=2990, tp=3010)
            deliveries = [(self.text(key,self.now),"text/plain"),(json.dumps(data),"application/json")]
            if key == "second":
                deliveries.reverse()
            self.assertEqual(self.post(*deliveries[0]), "queued")
            self.assertEqual(self.post(*deliveries[1]), "duplicate")
            signal = self.journal.next("demo")
            process(self.journal, signal, "demo", broker, lambda: form, lambda: False, desktop_target=self.target)
            self.assertEqual(self.journal.recent()[0]["status"], "filled")
            self.assertEqual(self.post(json.dumps(dict(data,lots="0.29")), "application/json"),
                             "signal_id already used with different data")
            self.assertIsNone(self.journal.next("demo"))
        self.assertEqual(form.click.call_count, 2)
        self.journal.restart()
        self.assertEqual(self.post(self.text("second",self.now)), "duplicate")
        api.order_send.assert_not_called()

    def test_stop_during_journal_commit_prevents_dispatch(self):
        self.journal.desktop_update(self.session, self.now - 1, "running", {}, "demo")
        self.post(self.text("stop-commit", self.now))
        signal = self.journal.next("demo")
        form, clicked = Mock(), Mock()
        def click(s, before_dispatch):
            before_dispatch()
            clicked()
        form.click.side_effect = click
        process(self.journal, signal, "demo", Mock(), lambda: form,
                lambda: self.journal.recent()[0]["status"] == "submitting", desktop_target=self.target)
        clicked.assert_not_called()
        form.cancel.assert_called_once()
        self.assertEqual(self.journal.recent()[0]["status"], "skipped")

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
        self.assertEqual(signal.lots, "0.28")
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

    def test_real_profile_retains_account_binding_when_legacy_lot_cap_is_removed(self):
        self.target.terminal.touch()
        profile = self.state / "trade-target.json"
        data = dict(login=42, server="CastleMarket-Server", symbol="GOLD", terminal=str(self.target.terminal),
                    account_type="real", max_lot="0.05")
        profile.write_text(json.dumps(data))
        old = read_trade_target(profile)
        del data["max_lot"]
        profile.write_text(json.dumps(data))
        self.assertEqual(read_trade_target(profile), old)
        data["account_type"] = "unknown"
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
        self.enterContext(patch("trading_clock.reference_offset", return_value=0.5))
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
        broker.validate.return_value = (Mock(ask=3002.00, bid=3001.99), 0.01)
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
        self.assertEqual(form.click.call_args.args[0].lots, "0.28")
        row = self.journal.recent()[0]
        self.assertEqual(row["status"], "filled")
        self.assertIn("adverse_points=200 limit=200 ", row["note"])
        self.assertEqual(Journal.desktop_status(self.journal.path, self.session)["state"], "stopped")

    def test_time_rejection_is_visible_and_cannot_arm_after_clock_correction(self):
        message = self.text("clock-test", self.now + 76652)
        self.assertEqual(self.post(message), "signal_in_future")
        row = self.journal.recent()[0]
        self.assertEqual(row["status"], "rejected")
        self.assertIn("ahead by", row["note"])
        with patch("signals.time.time", return_value=self.now + 76652):
            self.assertEqual(self.post(message), "signal_in_future")
        self.assertIsNone(self.journal.next("demo"))

    def test_clock_pause_drops_queue_and_captures_signals_until_rearmed(self):
        self.journal.desktop_update(self.session, self.now - 2, "running", {}, "demo")
        self.assertEqual(self.post(self.text("before-pause", self.now)), "queued")
        self.journal.desktop_update(self.session, self.now - 2, "clock-paused", {"reason":"offset"})
        self.assertEqual(self.post(self.text("during-pause", self.now)), "recorded")
        self.journal.desktop_update(self.session, self.now, "running", {}, "demo")
        self.assertIsNone(self.journal.next("demo"))
        self.assertEqual(self.post(self.text("after-pause", self.now + 0.1)), "queued")

    def test_clock_fault_at_dispatch_pauses_then_only_new_signals_can_trade(self):
        import mt5_screen
        from trading_clock import TradingClock

        clock = TradingClock()
        self.enterContext(patch("trading_clock.reference_offset", return_value=0.1))
        self.enterContext(patch("mt5_worker.TradingClock", return_value=clock))
        self.enterContext(patch("demo_target.use_desktop_target", return_value=self.target))
        terminal = self.enterContext(patch.object(mt5_screen, "mt5"))
        terminal.positions_get.return_value = terminal.orders_get.return_value = ()
        broker = self.enterContext(patch.object(mt5_screen, "DemoTerminal")).return_value
        broker.validate.return_value = (Mock(bid=3000, ask=3000), 0.01)
        broker.confirm.return_value = "order=2 deal=2"
        form = self.enterContext(patch.object(mt5_screen, "OrderForm")).return_value
        dispatched = []

        def click(signal, before_dispatch):
            if signal.signal_id.endswith("@first"):
                clock.reason = "clock jumped at final check"
            before_dispatch()
            dispatched.append(signal.signal_id)

        form.click.side_effect = click
        waiting = []

        def sleep(seconds):
            if seconds == 0.5 and not waiting:
                waiting.append(self.post(self.text("during", time.time())))
                self.assertEqual(Journal.desktop_status(self.journal.path, self.session)["state"], "clock-paused")

        self.enterContext(patch("mt5_worker.time.sleep", side_effect=sleep))
        feed = self.enterContext(patch("planb_pending.PendingFeed"))
        events = iter(["first", "new", None])

        def poll(stopped):
            key = next(events)
            if key is None:
                (self.state / "mt5-worker.stop").touch()
            else:
                self.assertEqual(self.post(self.text(key, time.time())), "queued")

        feed.return_value.poll.side_effect = poll
        run_desktop(self.state, self.session)
        self.assertEqual(waiting, ["recorded"])
        self.assertEqual(dispatched, ["market@new"])
        self.assertEqual(feed.call_count, 2)

    def test_crash_at_submit_requires_same_pinned_account_and_actual_volume(self):
        self.journal.desktop_update(self.session, self.now - 1, "running", {}, "demo")
        self.post(self.text("crash", self.now))
        original = self.journal.next("demo")
        # A prior-version session submitted 0.01 even when the alert requested more.
        effective = replace(original, lots="0.01")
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
        target = replace(self.target, account_type="real", broker_symbol="GOLD")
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
