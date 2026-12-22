"""Simulated desktop, broker, clock and Webhook journal. Never run a real terminal."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import tempfile
import io
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

import activity
import entry_report
import planb
from demo_target import DemoTarget
from mt5_screen import mt5
from planb_pending import PendingFeed
from signals import Journal
from trade_policy import bindings


class FallbackTests(unittest.TestCase):
    def setUp(self):
        self.bar = 1800000000
        self.started = self.bar - 1
        self.clock = self.enterContext(patch("time.time", return_value=self.bar + 2))
        self.target = DemoTarget(9876, Path("terminal64.exe"))
        self.pin = self.enterContext(patch("planb_pending.local_target", return_value=self.target))
        self.current = self.enterContext(patch("demo_target.local_target", return_value=self.target))
        self.journal = Journal(Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.db")
        self.broker = Mock(symbol="GOLD")
        self.broker.confirm.return_value = "order=101 deal=102 position=103"
        self.broker.quote.side_effect = self.quote
        self.broker.validate.side_effect = lambda *a, **kw: (self.tick, .01)
        self.feed = PendingFeed(self.journal, self.broker, self.started, fallback=True)
        self.session()
        self.event = dict(stage="PREP", symbol="XAUUSD", side="SELL", entry="3000", lots="0.12",
                          version="v3", sl="3010", tp="2990",
                          expires_thai=datetime.fromtimestamp(self.bar+180, planb.THAI).strftime("%H:%M:%S"))
        self.form = self.enterContext(patch("stop_fallback.OrderForm")).return_value
        self.pending = self.enterContext(patch("planb_pending.StopForm")).return_value
        self.clicked = Mock()
        self.form.click.side_effect = self.click
        self.stop_click = self.enterContext(patch("planb_pending.win32gui.SendMessageTimeout"))
        self.send = self.enterContext(patch.object(mt5, "order_send", side_effect=AssertionError("no API order")))
        self.enterContext(patch.object(mt5, "order_check", return_value=Obj(retcode=0)))
        self.enterContext(patch.object(mt5, "symbol_info", return_value=Obj(
            trade_mode=mt5.SYMBOL_TRADE_MODE_FULL, trade_tick_size=.01, point=.01,
            trade_stops_level=20, volume_min=.01, volume_step=.01, volume_max=10)))
        self.enterContext(patch.object(mt5, "symbol_info_tick", side_effect=lambda symbol: self.tick))
        self.book = {name: self.enterContext(patch.object(mt5, name, return_value=())) for name in
                     ("orders_get", "positions_get", "history_orders_get", "history_deals_get")}
        self.stopped = Mock(return_value=False)

    def session(self, state="running"):
        self.journal.desktop_update("d"*32, self.started, state, {"account_key":self.target.identity}, "demo")

    def quote(self, wait, **kwargs):
        kwargs["observe"](self.tick)
        return self.tick

    def click(self, signal, before_dispatch):
        before_dispatch()
        self.clicked(signal)

    def price(self, bid, ask=None, delta=0):
        self.tick = Obj(bid=bid, ask=round(bid+.02, 2) if ask is None else ask,
                        time=self.clock.return_value, time_msc=self.clock.return_value * 1000 + delta)

    def events(self):
        return activity.read_events(self.journal.path, self.target.identity)

    def arm(self, bid=3000.08):
        self.price(bid)
        planb.record(self.journal, self.event)
        self.poll()
        self.assertIn(self.events()[0].status, ("watching", "recoverable"))
        self.stop_click.assert_not_called()
        self.clicked.assert_not_called()

    def poll(self):
        self.feed.poll(self.stopped)

    def record_event(self, stage="FILLED", **fields):
        planb.record(self.journal, dict(self.event, stage=stage, **fields))

    def tearDown(self):
        self.send.assert_not_called()
        self.assertLessEqual(self.clicked.call_count + self.stop_click.call_count, 1)

    def test_virtual_sell_one_market_preserves_setup_and_one_report_row(self):
        self.arm()
        self.price(2999.98, delta=100)
        self.poll()
        self.clicked.assert_called_once()
        signal = self.clicked.call_args.args[0]
        self.assertEqual((signal.side, signal.entry, signal.sl, signal.tp, signal.lots),
                         ("SELL","3000","3010","2990","0.12"))
        self.record_event()
        self.record_event()
        self.poll()
        self.poll()
        self.assertEqual(self.events()[-1].status, "filled")
        self.assertIn("Virtual Stop", self.events()[-1].label)
        self.assertIn("ยืนยันไม้ Market", self.events()[0].result)
        day = entry_report.report(self.journal.path, self.target.identity, "day", now=self.bar+3)
        self.assertEqual((day["total"], day["entered"]), (1, 1))
        self.assertIsNone(self.journal.next("demo"))
        self.record_event("PREP")
        self.poll()
        self.assertEqual(self.events()[0].status, "skipped")

    def test_webhook_to_market_confirmation_and_report(self):
        import receiver
        from mt5_screen import DemoTerminal
        # Real parser, broker validation, confirmation, dispatch journal and reports.
        # Only the MT5 data source, clock and native form are simulated.
        terminal = object.__new__(DemoTerminal)
        terminal.last_tick, terminal.last_change = None, 0
        terminal.account = Mock(return_value=Obj(margin_free=1000))
        self.feed = PendingFeed(self.journal, terminal, self.started, fallback=True)
        self.enterContext(patch.object(mt5, "terminal_info", return_value=Obj(connected=True)))
        margin = self.enterContext(patch.object(mt5, "order_calc_margin", return_value=100))
        def tick(symbol):
            self.tick.time_msc += 1
            return Obj(**vars(self.tick))
        self.enterContext(patch.object(mt5, "symbol_info_tick", side_effect=tick))
        def fill(signal):
            self.book["positions_get"].return_value = (Obj(symbol="GOLD", comment=signal.tag, identifier=103,
                                                           volume=.12, sl=3010, tp=2990),)
            self.book["history_deals_get"].return_value = (Obj(symbol="GOLD", comment=signal.tag, ticket=102,
                position_id=103, order=101, type=mt5.DEAL_TYPE_SELL, entry=mt5.DEAL_ENTRY_IN, price=2999.96, volume=.12),)
        self.clicked.side_effect = fill
        state = self.journal.path.parent
        with patch.object(receiver, "Journal", return_value=self.journal):
            app = receiver.application(state, allow_received_market=True)
        def deliver(text):
            data = ("PlanB-Version: V3\n"+text).encode()
            env = {"PATH_INFO":receiver.route(state), "REMOTE_ADDR":min(receiver.SENDERS),
                   "REQUEST_METHOD":"POST", "wsgi.url_scheme":"https", "CONTENT_TYPE":"text/plain",
                   "CONTENT_LENGTH":str(len(data)), "wsgi.input":io.BytesIO(data)}
            responses = []
            app(env, lambda status, headers: responses.append(status))
            self.assertEqual(responses, ["200 OK"])
            self.poll()
        levels = " SL: 3010 TP: 2990 Lot Size: 0.12"
        self.price(2999.97)
        deliver("PREP (SHORT): XAUUSD ตั้ง Sell Stop (ราคา Bid): 3000" + levels +
                f" หมดอายุ: {self.event['expires_thai']} (เวลาไทย) — ไม่เบรกให้ยกเลิก")
        self.clicked.assert_not_called()
        self.price(2999.96, delta=100)
        for _ in range(2):
            deliver("SELL STOP FILLED (ออเดอร์เติมแล้ว ห้ามเข้าซ้ำ): XAUUSD Entry: 3000" + levels)
        self.clicked.assert_called_once()
        margin.assert_called_with(mt5.ORDER_TYPE_SELL, "GOLD", .12, 2999.96)
        placed, = activity.read_events(self.journal.path, self.target.identity, orders_only=True)
        self.assertEqual((placed.ticket, placed.position), (101, 103))
        day = entry_report.report(self.journal.path, self.target.identity, "day", now=self.bar+5)
        self.assertEqual((day["total"], day["entered"]), (1, 1))
        self.assertIn("FILLED Recovery", day["rows"][0])

    def test_virtual_buy_uses_ask_not_bid(self):
        self.event.update(side="BUY", sl="2990", tp="3010")
        self.arm(2999.88)
        self.price(2999.97, delta=100)
        self.poll()
        self.clicked.assert_not_called()
        self.price(2999.98, delta=200)
        self.poll()
        self.clicked.assert_called_once()
        self.assertEqual(self.clicked.call_args.args[0].side, "BUY")

    def test_crossed_waits_for_filled_and_matches_gap_to_original_entry(self):
        self.event.update(ref="v3@sample", sent=self.bar+1)
        self.arm(2999.97)
        self.price(2999.96, delta=100)
        self.poll()
        self.clicked.assert_not_called()
        self.record_event(version="v2", ref="v2@sample")
        self.poll()
        self.clicked.assert_not_called()
        self.record_event(entry="2999.90", gap="0.10", planned_entry="3000")
        self.price(2999.95, delta=200)
        self.poll()
        self.clicked.assert_called_once()
        self.assertIn("FILLED Recovery", self.events()[-1].label)
        with closing(self.journal.connect()) as db:
            record, = bindings(db, self.target.identity).values()
            self.assertEqual((record.ticket, record.source), (101, "v3@sample"))

    def test_recovery_buy_requires_new_tick(self):
        self.event.update(side="BUY", sl="2990", tp="3010")
        self.arm(3000)
        self.record_event()
        self.poll()
        self.clicked.assert_not_called()
        self.assertIn("รอราคา MT5", self.events()[0].result)
        self.price(3000.01, delta=200)
        self.poll()
        self.clicked.assert_called_once()
        self.assertIn("ยืนยันไม้ Market", self.events()[0].result)

    def test_prep_and_filled_arrive_before_first_poll(self):
        self.price(2999.98)
        self.record_event("PREP")
        self.record_event()
        self.poll()
        self.clicked.assert_not_called()
        self.price(2999.97, delta=100)
        self.poll()
        self.clicked.assert_called_once()
        self.pending.open.assert_not_called()

    def test_new_tick_after_expired_recovery_window_cannot_trigger(self):
        self.arm(2999.98)
        self.record_event()
        self.poll()
        self.clock.return_value += 5
        self.price(2999.99)
        self.poll()
        self.clicked.assert_not_called()
        self.assertIn("เกินเวลา", self.events()[-1].result)

    def test_inconsistent_filled_cannot_recover(self):
        self.arm(2999.98)
        self.record_event(lots="0.30")
        self.price(2999.99, delta=100)
        self.poll()
        self.clicked.assert_not_called()
        self.assertIn("จับคู่ FILLED", self.events()[-1].result)

    def test_no_recovery_for_unrelated_filled(self):
        self.arm(2999.98)
        self.record_event(entry="3000.15")
        self.price(2999.99, delta=100)
        self.poll()
        self.clicked.assert_not_called()
        self.assertIn("ไม่พบ PREP", self.events()[0].result)

    def test_stale_quote_is_terminal(self):
        self.arm()
        self.clock.return_value += 3
        self.poll()
        self.assertIn("ไม่มีราคาใหม่", self.events()[0].result)
        self.price(2999.98)
        self.poll()
        self.clicked.assert_not_called()

    def test_stop_reaches_target_before_recovery(self):
        self.arm(2999.98)
        self.price(2989.98, delta=100)
        self.poll()
        self.price(2999.98, delta=200)
        self.record_event()
        self.poll()
        self.clicked.assert_not_called()
        self.assertIn("แตะ SL หรือ TP", self.events()[-1].result)

    def test_stop_failure_after_price_block_does_not_create_a_second_order(self):
        self.arm()
        self.record_event("CANCEL")
        self.poll()
        self.record_event()
        self.price(2999.99, delta=100)
        self.poll()
        self.clicked.assert_not_called()

    def test_pending_ticket_in_book_blocks_at_last_check(self):
        self.arm()
        watch, = self.feed.fallback.watches.values()
        self.price(2999.98, delta=100)
        def existing(*args):
            self.book["orders_get"].return_value = (Obj(comment=watch.pending.tag),)
        self.form.fill.side_effect = existing
        self.poll()
        self.clicked.assert_not_called()
        self.assertIn("หลักฐาน", self.events()[0].result)

    def test_duplicate_market_alert_consumes_same_setup_once(self):
        self.arm()
        signal = planb.received_market(dict(self.event, stage="SIGNAL"), "GOLD", "v3", self.clock.return_value)
        self.journal.receipt(signal, "desktop")
        self.price(2999.99, delta=100)
        self.poll()
        self.clicked.assert_not_called()
        self.assertEqual(self.journal.next("demo").signal_id, signal.signal_id)

    def test_clock_pause_clears_watch(self):
        self.arm()
        self.session("clock-paused")
        self.price(2999.99, delta=100)
        self.poll()
        self.clicked.assert_not_called()
        self.assertEqual(self.events()[0].status, "skipped")

    def test_fill_after_bar_close_is_never_traded(self):
        self.arm(2999.99)
        self.clock.return_value = self.bar + 187
        self.session()
        self.record_event()
        self.price(2999.95)
        self.poll()
        self.assertIn("หมดเวลา", self.events()[-1].result)
        self.clicked.assert_not_called()

    def test_cancel_after_filled_in_same_batch_wins(self):
        self.arm()
        self.record_event()
        self.record_event("CANCEL")
        self.price(2999.99, delta=100)
        self.poll()
        self.assertIn("CANCEL", self.events()[-1].result)
        self.form.open.assert_not_called()

    def test_cancel_while_authorizing_click_is_terminal(self):
        self.arm()
        self.price(2999.98, delta=100)
        def cancel(*args):
            self.record_event("CANCEL")
        self.form.verify.side_effect = cancel
        self.poll()
        self.form.cancel.assert_called_once()
        self.clicked.assert_not_called()
        self.assertEqual(self.events()[-1].status, "skipped")
        self.record_event()
        self.poll()
        self.assertFalse(self.feed.fallback.watches)

    def test_exit_in_same_message_never_reopens(self):
        self.arm(2999.97)
        planb.record(self.journal, dict(stage="SAME_BAR", version="v3",
            events=[dict(self.event, stage="FILLED"), dict(stage="TAKE_PROFIT_HIT")]))
        self.price(2999.99, delta=100)
        self.poll()
        self.assertEqual(self.events()[-1].status, "skipped")
        self.clicked.assert_not_called()

    def test_spread_widens_before_click(self):
        self.arm()
        self.price(2999.99, delta=100)
        self.form.fill.side_effect = lambda s: self.price(2999.99, 3001.5, 200)
        self.poll()
        self.assertIn("สเปรด", self.events()[-1].result)
        self.clicked.assert_not_called()

    def test_gap_over_ten_percent_of_stop_distance_rejected(self):
        self.arm()
        self.price(2998.99, delta=100)
        self.poll()
        self.assertIn("เกณฑ์", self.events()[-1].result)
        self.form.open.assert_not_called()

    def test_quote_retraces_before_click(self):
        self.arm()
        self.price(2999.98, delta=100)
        self.form.fill.side_effect = lambda s: self.price(3000.03, delta=200)
        self.poll()
        self.clicked.assert_not_called()
        self.assertIn("ถอยกลับ", self.events()[-1].result)

    def test_broker_history_unavailable_blocks_recovery(self):
        self.arm(2999.98)
        self.record_event()
        self.book["history_deals_get"].return_value = None
        self.price(2999.99, delta=100)
        self.poll()
        self.form.open.assert_not_called()
        self.assertEqual(self.events()[-1].status, "skipped")

    def test_previously_closed_order_blocks_virtual(self):
        self.arm()
        watch, = self.feed.fallback.watches.values()
        self.book["history_orders_get"].return_value = (Obj(comment=watch.pending.tag),)
        self.price(2999.99, delta=100)
        self.poll()
        self.assertIn("หลักฐาน", self.events()[-1].result)
        self.clicked.assert_not_called()

    def test_uncertain_never_clicks_twice_after_restart(self):
        self.arm()
        self.price(2999.98, delta=100)
        self.clicked.side_effect = TimeoutError("MT5 timeout")
        with self.assertRaisesRegex(RuntimeError, "unconfirmed"):
            self.poll()
        self.assertEqual(len(self.journal.uncertain()), 1)
        self.journal.restart()
        self.session()
        self.feed = PendingFeed(self.journal, self.broker, self.started, fallback=True)
        self.record_event()
        self.poll()
        self.clicked.assert_called_once()

    def test_restart_never_rearms_old_prep(self):
        self.arm()
        self.session("stopped")
        self.session()
        self.feed = PendingFeed(self.journal, self.broker, self.started, fallback=True)
        self.record_event()
        self.price(2999.98, delta=100)
        self.poll()
        self.clicked.assert_not_called()
        self.assertEqual(self.events()[-1].status, "skipped")

    def test_demo_only_even_with_flag(self):
        self.pin.return_value = replace(self.target, account_type="real")
        with self.assertRaisesRegex(ValueError, "requires demo"):
            PendingFeed(self.journal, self.broker, self.started, fallback=True)

    def test_stop_before_cross(self):
        self.arm()
        self.price(2999.98, delta=100)
        self.stopped.return_value = True
        self.poll()
        self.clicked.assert_not_called()

    def test_only_matching_session_can_consume_watch(self):
        self.arm()
        self.journal.desktop_update("e"*32, self.started+1, "running", {"account_key":self.target.identity}, "demo")
        self.price(2999.98, delta=100)
        self.poll()
        self.clicked.assert_not_called()
        self.assertIn("รอบก่อน", self.events()[-1].result)

    def test_valid_stop_keeps_original_path_and_no_market(self):
        self.price(3002)
        with patch("planb_pending.matching_order", return_value=102):
            self.record_event("PREP")
            self.poll()
        self.stop_click.assert_called_once()
        self.record_event()
        self.price(2999.99, delta=100)
        self.poll()
        self.clicked.assert_not_called()
        self.assertEqual(self.events()[-1].status, "placed")
