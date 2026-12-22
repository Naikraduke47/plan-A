import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch
from types import SimpleNamespace as Obj
from dataclasses import replace
import activity
import entry_report
import planb_demo_check as check
from mt5_screen import mt5

from demo_target import DemoTarget
import planb
from planb_demo_check import THAI
from planb_pending import PendingFeed, StopForm
from signals import Journal


class PendingSessionTests(unittest.TestCase):
    def test_cancel_message_matches_only_the_test_price(self):
        from types import SimpleNamespace
        from demo_pending_once import messages
        for side, volume in (("BUY", "0.01"), ("SELL", "0.02")):
            a, b = map(planb.parse_message, messages(side, SimpleNamespace(ask=3700.42, bid=3700), 1800000180))
            self.assertEqual(a["lots"], volume)
            self.assertEqual(b, dict(symbol="XAUUSD", stage="CANCEL", entry=a["entry"], side=side))

    def test_expired_or_filled_is_never_a_successful_cancel(self):
        import demo_pending_once as once
        item = {"tag": "test-id"}
        db = Mock()
        order = Mock(ticket=987, comment="test-id", time_done=100)
        with patch.object(once, "matching_order", return_value=987), \
                patch.object(once.mt5, "history_orders_get", return_value=(order,)), \
                patch.object(once.mt5, "positions_get", return_value=()), \
                patch.object(once.mt5, "orders_get", return_value=()):
            for state in (once.mt5.ORDER_STATE_EXPIRED, once.mt5.ORDER_STATE_FILLED):
                order.state = state
                with self.assertRaisesRegex(ValueError, "NOT canceled"):
                    once.verify_cancel(self.broker, db, item, 987, {"expiration": 120}, self.bar + 10)
                db.execute.assert_not_called()
            order.state = once.mt5.ORDER_STATE_CANCELED
            once.verify_cancel(self.broker, db, item, 987, {"expiration": 120}, self.bar + 10)
            db.execute.assert_called_once()

    def test_changed_tab_handles_block_dispatch_even_with_matching_text(self):
        form = Mock()
        form.controls = {"sl": Mock(handle=10)}
        form.stop_fields.return_value = {"sl": Mock(handle=12)}
        with self.assertRaisesRegex(ValueError, "pending tab changed"):
            StopForm.verify_stop(form, Mock(), 0)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.journal = Journal(Path(temp.name) / "alerts.db")
        self.bar = 1800000000
        self.target = DemoTarget(1234, Path("terminal64.exe"))
        self.broker = Mock(symbol="GOLD")
        self.target_mock = self.enterContext(patch("planb_pending.local_target", return_value=self.target))
        self.enterContext(patch("time.time", return_value=self.bar + 2))
        self.feed = PendingFeed(self.journal, self.broker, self.bar - 1)
        self.journal.desktop_update("a"*32, self.bar-1, "running", {"account_key": self.target.identity}, "demo")
        self.event = dict(stage="PREP", symbol="XAUUSD", side="SELL", entry="3000",
                          sl="3010", tp="2990", lots="0.28",
                          expires_thai=datetime.fromtimestamp(self.bar + 180, THAI).strftime("%H:%M:%S"))
        self.form = self.enterContext(patch("planb_pending.StopForm")).return_value
        self.request = self.enterContext(patch("planb_pending.pending_request", return_value={"expiration": self.bar + 180}))
        self.enterContext(patch("planb_pending.mt5.order_check", return_value=Mock(retcode=0)))
        self.click = self.enterContext(patch("planb_pending.win32gui.SendMessageTimeout"))
        self.match = self.enterContext(patch("planb_pending.matching_order", return_value=987))
        self.active = self.enterContext(patch.object(mt5, "orders_get", return_value=()))
        self.history = self.enterContext(patch.object(mt5, "history_orders_get", return_value=()))
        self.deals = self.enterContext(patch.object(mt5, "history_deals_get", return_value=()))
        self.positions = self.enterContext(patch.object(mt5, "positions_get", return_value=()))
        self.send = self.enterContext(patch.object(mt5, "order_send", side_effect=AssertionError("no orders")))

    def status(self):
        with closing(self.journal.connect()) as db:
            return [r[0] for r in db.execute("SELECT status FROM desktop_pending ORDER BY receipt")]

    def test_restart_inside_bar_explains_skipped_prep_without_dispatch(self):
        from activity import reason_text
        feed = PendingFeed(self.journal, self.broker, self.bar + 1)
        planb.record(self.journal, self.event)
        feed.poll(lambda: False)
        self.click.assert_not_called()
        self.form.open.assert_not_called()
        self.assertEqual(self.status(), ["skipped"])
        with closing(self.journal.connect()) as db:
            note = db.execute("SELECT note FROM desktop_pending").fetchone()[0]
        self.assertIn("แท่งถัดไป", reason_text(note))

    def events(self):
        return activity.read_events(self.journal.path, self.feed.account_key)

    def quote_path(self, *bids):
        self.request.side_effect = check.pending_request
        self.enterContext(patch.object(mt5, "symbol_info", return_value=Obj(
            trade_mode=mt5.SYMBOL_TRADE_MODE_FULL, trade_tick_size=.01, point=.01,
            trade_stops_level=20, volume_min=.01, volume_step=.01, volume_max=10)))
        prices = iter(bids)
        def quote(wait, **kwargs):
            bid = next(prices)
            tick = Obj(bid=bid, ask=round(bid+.02, 2), time=self.bar+2)
            kwargs["observe"](tick)
            return tick
        self.broker.quote.side_effect = quote

    def test_real_too_close_no_retry_and_private_report(self):
        self.target_mock.return_value = replace(self.target, account_type="real")
        self.feed = PendingFeed(self.journal, self.broker, self.bar - 1)
        self.journal.desktop_update("b"*32, self.bar-1, "running", {"account_key":self.feed.account_key}, "live")
        self.quote_path(3000.08)
        planb.record(self.journal, dict(self.event, tv_price="3000.10"))
        self.feed.poll(lambda: False)
        event, = self.events()
        self.assertIn("ต่ำกว่า", event.result)
        self.assertIn("ขาด 12 จุด", event.points)
        self.assertIn("Bid 3000.08", event.prices)
        self.assertIn("ลบราคากราฟ -2 จุด", event.prices)
        self.assertIn("รับถึงข้าม", event.prices)
        report = entry_report.report(self.journal.path, self.feed.account_key, "day", now=self.bar+4)
        self.assertEqual(report["missed"], 1)
        self.assertIn("ขาด 12 จุด", report["rows"][0])
        self.assertIn("Bid 3000.08", report["rows"][0])
        self.assertFalse(activity.read_events(self.journal.path, self.target.identity))
        # A chart FILLED just after the next M3 close cannot revive a skipped stop.
        with patch("time.time", return_value=self.bar+187):
            self.journal.desktop_update("b"*32, self.bar-1, "running", {"account_key":self.feed.account_key}, "live")
            planb.record(self.journal, dict(self.event, stage="FILLED"))
            self.feed.poll(lambda:False)
        self.assertIn("ไม่ได้ส่งคำสั่ง", self.events()[0].result)
        self.active.assert_called_once_with(symbol="GOLD")  # Original preflight only.
        self.history.assert_not_called()
        self.send.assert_not_called()
        self.broker.quote.assert_called_once()
        self.form.open.assert_not_called()
        self.click.assert_not_called()

    def test_demo_recovers_at_minimum_no_replay(self):
        self.quote_path(3000.08, 3000.20, 3000.21, 3000.22)
        planb.record(self.journal, self.event)
        self.feed.poll(lambda: False)
        self.feed.poll(lambda: False)
        event, = self.events()
        self.assertEqual(event.status, "placed")
        self.assertIn("ตรวจซ้ำ 1 ครั้ง", event.prices)
        self.assertIn("รับถึงกดส่ง", event.prices)
        self.assertIn("ห่าง 22 จุด", event.points)
        self.assertEqual(self.broker.quote.call_args.args, (0,))
        self.click.assert_called_once()

    def test_actual_quote_loop_records_first_tick_and_blocks_crossing_at_button(self):
        from mt5_screen import DemoTerminal
        self.quote_path()
        terminal = object.__new__(DemoTerminal)
        self.broker.quote.side_effect = terminal.quote
        ticks = [Obj(time=self.bar+2, time_msc=i, bid=bid, ask=bid+.02)
                 for i, bid in enumerate([3001.5, 3001, 3001, 3002, 2999])]
        with patch.object(mt5, "symbol_info_tick", side_effect=ticks), patch("time.sleep"):
            planb.record(self.journal, self.event)
            self.feed.poll(lambda: False)
        event, = self.events()
        self.assertIn("Bid 3001.5", event.prices)
        self.assertIn("Bid 2999", event.prices)
        self.assertIn("ผ่าน 100 จุด", event.points)
        self.form.cancel.assert_called_once()
        self.click.assert_not_called()

    def test_demo_stays_too_close_is_bounded(self):
        self.quote_path(3000.08, 3000.09, 3000.1, 3001)
        planb.record(self.journal, self.event)
        self.feed.poll(lambda: False)
        self.assertEqual(self.broker.quote.call_count, 3)
        self.assertIn("ตรวจซ้ำ 2 ครั้ง", self.events()[0].prices)
        self.click.assert_not_called()

    def test_demo_too_close_after_window_never_retries(self):
        self.quote_path(3000.08, 3001)
        planb.record(self.journal, self.event)
        with patch("time.time", return_value=self.bar+4):
            self.feed.poll(lambda: False)
        self.assertIn("ต่ำกว่า", self.events()[0].result)
        self.broker.quote.assert_called_once()
        self.click.assert_not_called()

    def test_stop_while_too_close_does_not_retry(self):
        self.quote_path(3000.08, 3001)
        planb.record(self.journal, self.event)
        self.feed.poll(Mock(side_effect=[False, True]))
        self.assertIn("หยุดบอท", self.events()[0].result)
        self.broker.quote.assert_called_once()
        self.click.assert_not_called()

    def test_account_change_while_too_close_does_not_retry(self):
        self.quote_path(3000.08, 3001)
        self.target_mock.side_effect = [self.target, replace(self.target, login=8888)]
        planb.record(self.journal, self.event)
        self.feed.poll(lambda: False)
        self.assertIn("เปลี่ยน", self.events()[0].result)
        self.broker.quote.assert_called_once()
        self.click.assert_not_called()

    def test_filled_at_final_guard_blocks_dispatch(self):
        planb.record(self.journal, self.event)
        def stopped():
            if self.request.call_count == 3:
                planb.record(self.journal, dict(self.event, stage="FILLED"))
            return False
        self.feed.poll(stopped)
        self.form.cancel.assert_called_once()
        self.click.assert_not_called()
        self.assertEqual(self.status(), ["skipped"])

    def test_demo_cross_during_recheck_stops_immediately(self):
        self.quote_path(3000.08, 2999.99, 3001)
        planb.record(self.journal, self.event)
        self.feed.poll(lambda: False)
        self.assertEqual(self.broker.quote.call_count, 2)
        self.assertIn("ผ่าน 1 จุด", self.events()[0].points)
        self.click.assert_not_called()

    def test_buy_uses_ask_and_never_retries_at_button(self):
        self.quote_path(2999, 2999, 2999.98)
        planb.record(self.journal, dict(self.event, side="BUY", sl="2990", tp="3010"))
        self.feed.poll(lambda: False)
        self.assertIn("ตรง Entry", self.events()[0].points)
        self.assertIn("เทียบ Ask", self.events()[0].prices)
        self.form.cancel.assert_called_once()
        self.click.assert_not_called()

    def test_cancel_during_recheck_never_opens_form(self):
        self.quote_path(3000.08, 3000.5)
        planb.record(self.journal, self.event)
        quote = self.broker.quote.side_effect
        def interrupt(*args, **kwargs):
            if self.broker.quote.call_count == 2:
                planb.record(self.journal, dict(self.event, stage="CANCEL"))
            return quote(*args, **kwargs)
        self.broker.quote.side_effect = interrupt
        self.feed.poll(lambda: False)
        self.feed.poll(lambda: False)
        self.assertIn("ไม่ได้ส่ง", self.events()[0].result)
        self.assertIn("CANCEL", self.events()[1].result)
        self.form.open.assert_not_called()
        self.click.assert_not_called()

    def test_filled_already_received_before_prepare_never_clicks(self):
        planb.record(self.journal, self.event)
        planb.record(self.journal, dict(self.event, stage="FILLED"))
        self.feed.poll(lambda: False)
        self.click.assert_not_called()
        self.assertIn("ไม่ได้ส่ง", self.events()[0].result)
        self.assertIn("FILLED", self.events()[1].result)

    def test_duplicate_prep_and_filled_notification_submit_once(self):
        for event in (self.event, self.event):
            planb.record(self.journal, event)
        self.feed.poll(lambda: False)
        planb.record(self.journal, dict(self.event, stage="FILLED"))
        self.feed.poll(lambda: False)
        self.assertIn("ยังยืนยันไม่ได้", self.events()[0].result)
        self.click.assert_called_once()
        self.assertEqual(self.request.call_args.args[-1], Decimal("0.28"))
        self.assertEqual(self.form.setup_stop.call_args.args[0].lots, "0.28")
        self.assertEqual(self.status(), ["placed", "skipped"])

    def placed(self):
        planb.record(self.journal, self.event)
        self.feed.poll(lambda: False)
        tag = self.form.setup_stop.call_args.args[0].tag
        return Obj(ticket=987, symbol="GOLD", comment=tag, price_open=3000, type=mt5.ORDER_TYPE_SELL_STOP,
                   volume_initial=.28, volume_current=.28, position_id=0, state=mt5.ORDER_STATE_PLACED)

    def test_followup_rechecks_exact_ticket_after_fill_and_close(self):
        order = self.placed()
        self.active.return_value = (order,)
        fill = dict(self.event, stage="FILLED", entry="2999", gap="1", planned_entry="3000")
        planb.record(self.journal, dict(stage="SAME_BAR", events=[fill, dict(stage="STOP_LOSS_HIT")]))
        self.feed.poll(lambda: False)
        self.assertIn("ยังรอราคา", self.events()[0].result)
        self.active.assert_called_with(ticket=987)
        self.active.return_value = ()
        order.position_id, order.state, order.volume_current = 77, mt5.ORDER_STATE_FILLED, 0
        self.history.return_value = (order,)
        self.positions.return_value = (Obj(identifier=88, symbol="GOLD"),)
        self.deals.return_value = (Obj(order=987, entry=mt5.DEAL_ENTRY_IN, volume=.28, position_id=77, symbol="GOLD"),
                                   Obj(order=988, entry=mt5.DEAL_ENTRY_OUT, volume=.28, position_id=77, symbol="GOLD"))
        with patch("planb_pending.time.monotonic", return_value=10**12):
            self.feed.poll(lambda: False)
        self.assertIn("จับคู่และปิดแล้ว", self.events()[0].result)
        self.assertFalse(self.feed.reviews)
        planb.record(self.journal, fill)
        self.feed.poll(lambda: False)
        day = entry_report.report(self.journal.path, self.feed.account_key, "day", now=self.bar+5)
        self.assertEqual((day["total"], day["entered"]), (1, 1))
        self.click.assert_called_once()
        self.send.assert_not_called()

    def test_cancel_after_fill_reports_open_only_with_matching_deals(self):
        order = self.placed()
        order.position_id, order.state, order.volume_current = 77, mt5.ORDER_STATE_FILLED, 0
        self.history.return_value = (order,)
        self.positions.return_value = (Obj(identifier=77, symbol="GOLD", volume=.28),)
        self.deals.return_value = (Obj(order=987, entry=mt5.DEAL_ENTRY_IN, volume=.28, position_id=77, symbol="GOLD"),)
        planb.record(self.journal, dict(self.event, stage="CANCEL"))
        self.feed.poll(lambda: False)
        self.assertIn("เปิดอยู่ตอนตรวจ", self.events()[0].result)
        self.assertNotIn("ยกเลิกแล้ว", self.events()[0].result)
        self.click.assert_called_once()
        self.send.assert_not_called()

    def test_partial_fill_remains_unconfirmed_and_read_retries_are_bounded(self):
        order = self.placed()
        order.state, order.volume_current = mt5.ORDER_STATE_PARTIAL, .1
        self.active.return_value = (order,)
        planb.record(self.journal, dict(self.event, stage="FILLED"))
        for t in (1, 2, 5, 10, 15):
            with patch("planb_pending.time.monotonic", return_value=t):
                self.feed.poll(lambda:False)
        self.assertIn("บางส่วน", self.events()[0].result)
        self.assertEqual(self.active.call_count, 3)
        self.assertFalse(self.feed.reviews)
        self.click.assert_called_once()

    def test_version_and_reference_scope_the_followup(self):
        prep = dict(self.event, ref="separate", sent=self.bar+1)
        planb.record(self.journal, planb.scoped_event(prep, "v3"))
        self.feed.poll(lambda: False)
        for version, ref in (("v2", "separate"), ("v3", "other")):
            planb.record(self.journal, planb.scoped_event(dict(prep, stage="CANCEL", ref=ref), version))
            self.feed.poll(lambda: False)
            self.assertIn("ไม่พบ PREP", self.events()[0].result)
        self.active.assert_not_called()
        self.click.assert_called_once()

    def test_cancel_does_not_claim_manual_order_or_empty_book(self):
        order = self.placed()
        order.state = mt5.ORDER_STATE_CANCELED
        self.history.return_value = (order,)
        for tag, expected in ((order.comment, "ยกเลิกแล้ว"), ("manual", "ยังยืนยันไม่ได้")):
            order.comment = tag
            planb.record(self.journal, dict(self.event, stage="CANCEL"))
            self.feed.poll(lambda: False)
            self.assertIn(expected, self.events()[0].result)
        self.click.assert_called_once()
        self.send.assert_not_called()

    def test_no_prep_or_ambiguous_reference_is_never_a_fill(self):
        planb.record(self.journal, dict(self.event, stage="FILLED"))
        self.feed.poll(lambda: False)
        self.assertIn("ไม่พบ PREP", self.events()[0].result)
        self.match.side_effect = [987,988]
        for ref in ("one", "two"):
            planb.record(self.journal, dict(self.event, ref=ref, sent=self.bar+1))
        self.feed.poll(lambda: False)
        planb.record(self.journal, dict(self.event, stage="FILLED"))
        self.feed.poll(lambda: False)
        self.assertIn("หลาย PREP", self.events()[0].result)
        self.active.assert_not_called()
        self.assertEqual(self.click.call_count, 2)

    def test_shared_url_pine_prep_two_streams_four_deliveries_two_orders(self):
        import io
        from concurrent.futures import ThreadPoolExecutor
        import receiver
        from activity import read_events
        state = self.journal.path.parent
        with patch.object(receiver, "Journal", return_value=self.journal):
            app = receiver.application(state)
        url = receiver.route(state)
        self.journal.desktop_update("a"*32, self.bar-1, "running",
                                    {"account_key":self.target.identity}, "demo")
        self.match.side_effect = [987, 988]
        def deliver(version):
            data = (f"PlanB-Version: {version}\n⏳ PREP (SHORT): XAUUSD\n"
                    "ตั้ง Sell Stop (ราคา Bid): 3000\nSL: 3010\nTP: 2990\nLot Size: 0.28\n"
                    f"หมดอายุ: {self.event['expires_thai']} (เวลาไทย) — ไม่เบรกให้ยกเลิก").encode()
            env = {"PATH_INFO":url, "REMOTE_ADDR":min(receiver.SENDERS), "wsgi.url_scheme":"https",
                   "REQUEST_METHOD":"POST", "CONTENT_TYPE":"text/plain", "CONTENT_LENGTH":str(len(data)),
                   "wsgi.input":io.BytesIO(data)}
            results = []
            app(env, lambda status, headers: results.append(status))
            return results
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(deliver, ["V2","V3"]*2)), [["200 OK"]]*4)
        self.feed.poll(lambda:False)
        self.assertEqual(self.click.call_count, 2)
        self.assertEqual(len({c.args[0].tag for c in self.form.setup_stop.call_args_list}), 2)
        events = read_events(self.journal.path, self.target.identity)
        self.assertCountEqual([(r.label[:3], r.status) for r in events],
                              [(v,s) for v in ("V.2","V.3") for s in ("placed","skipped")])

    def test_identical_legacy_prep_once_per_version_and_bar(self):
        self.match.side_effect = [987, 988]
        for version in ("v2", "v3", "v2", "v3"):
            planb.record(self.journal, planb.scoped_event(self.event, version))
        self.feed.poll(lambda: False)
        self.assertEqual(self.status(), ["placed", "placed", "skipped", "skipped"])
        self.assertEqual(self.click.call_count, 2)

    def test_scoped_refs_match_only_their_own_cancel(self):
        from trade_policy import bindings, Item, management_target, follow_up
        self.match.side_effect = [987, 988]
        prep = dict(self.event, ref="shared", sent=self.bar+1)
        for version in ("v2", "v3", "v2", "v3"):
            planb.record(self.journal, planb.scoped_event(prep, version))
        self.feed.poll(lambda: False)
        self.assertEqual(self.status(), ["placed", "placed", "skipped", "skipped"])
        with closing(self.journal.connect()) as db:
            records = bindings(db, self.target.identity)
        items = [Item("pending", b.ticket, 0, b.tag, False, b.side, b.lots, b.entry, b.sl, b.tp)
                 for b in records.values()]
        for v, ticket in (("v2",987), ("v3",988)):
            event = planb.scoped_event(dict(prep, stage="CANCEL", sent=self.bar+3), v)
            target = management_target(items, records, event["ref"])
            self.assertEqual(target[0].ticket, ticket)
            self.assertEqual(follow_up(event, target, now=self.bar+3, received=self.bar+3,
                                       started=self.bar-1), "cancel")
        with self.assertRaises(ValueError):
            management_target(items, records, "shared")

    def test_mixed_reference_check_does_not_suppress_other_version(self):
        self.match.side_effect = [987, 988]
        for v, data in (("v2", self.event), ("v3", dict(self.event, ref="s", sent=self.bar+1)),
                        ("v2", dict(self.event, ref="s", sent=self.bar+1))):
            planb.record(self.journal, planb.scoped_event(data, v))
        self.feed.poll(lambda: False)
        self.assertEqual(self.status(), ["placed", "placed", "skipped"])

    def test_new_prep_refs_in_same_bar_are_independent(self):
        self.match.side_effect = [987,988]
        for ref in ("a","b","a"):
            planb.record(self.journal,dict(self.event,ref=ref,sent=self.bar+2))
        self.feed.poll(lambda: False)
        self.assertEqual(self.click.call_count, 2)
        tags = [c.args[0].tag for c in self.form.setup_stop.call_args_list]
        self.assertEqual(len(set(tags)),2)
        self.assertEqual(self.status(), ["placed","placed","skipped"])

    def test_unreferenced_prep_deduplicates_equivalent_levels_only(self):
        self.match.side_effect = [987,988]
        for entry in ("3000","3000.00","3001"):
            planb.record(self.journal,dict(self.event,entry=entry))
        self.feed.poll(lambda: False)
        self.assertEqual(self.click.call_count, 2)
        self.assertEqual(self.status(), ["placed","skipped","placed"])

    def test_invalid_prep_lots_skip_without_opening_form(self):
        planb.record(self.journal, dict(self.event, lots="0"))
        self.feed.poll(lambda: False)
        self.request.assert_not_called()
        self.click.assert_not_called()
        self.assertEqual(self.status(), ["skipped"])

    def test_management_routed_only_after_start_without_clicking(self):
        self.broker.desktop_book = Mock()
        for stage in ("CANCEL","BREAKEVEN","FILLED"):
            planb.record(self.journal, dict(self.event,stage=stage))
        self.feed.poll(lambda: False)
        self.feed.poll(lambda: False)
        calls = self.broker.desktop_book.handle.call_args_list
        self.assertEqual([c.args[2]["stage"] for c in calls],["CANCEL","BREAKEVEN"])
        self.click.assert_not_called()

    def test_duplicate_ref_next_bar_does_not_submit(self):
        for offset in (2,182):
            now = self.bar + offset
            close = datetime.fromtimestamp(now+178,THAI).strftime("%H:%M:%S")
            with patch("time.time", return_value=now):
                planb.record(self.journal,dict(self.event,ref="same-id",sent=now,expires_thai=close))
                self.feed.poll(lambda: False)
        self.click.assert_called_once()
        self.assertCountEqual(self.status(),["placed","skipped"])

    def test_stop_at_last_check_and_restart_never_submit_old_prep(self):
        planb.record(self.journal, self.event)
        self.feed.poll(Mock(side_effect=[False, False, False, True]))
        self.click.assert_not_called()
        self.form.cancel.assert_called_once()
        self.assertEqual(self.status(), ["skipped"])
        planb.record(self.journal, self.event)
        PendingFeed(self.journal, self.broker, self.bar + 1).poll(lambda: False)
        self.click.assert_not_called()

    def test_unconfirmed_dispatch_blocks_next_session(self):
        planb.record(self.journal, self.event)
        self.click.side_effect = TimeoutError("no response from MT5")
        with self.assertRaisesRegex(RuntimeError, "Check MT5"):
            self.feed.poll(lambda: False)
        self.assertEqual(self.status(), ["submitting"])
        self.match.return_value = None
        with self.assertRaisesRegex(RuntimeError, "unconfirmed"):
            PendingFeed(self.journal, self.broker, self.bar + 10)
        self.match.return_value = 987
        PendingFeed(self.journal, self.broker, self.bar + 10)
        self.assertEqual(self.status(), ["placed"])
        self.click.assert_called_once()
