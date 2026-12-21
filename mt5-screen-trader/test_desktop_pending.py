import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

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
        self.enterContext(patch("planb_pending.local_target", return_value=self.target))
        self.enterContext(patch("time.time", return_value=self.bar + 2))
        self.feed = PendingFeed(self.journal, self.broker, self.bar - 1)
        self.event = dict(stage="PREP", symbol="XAUUSD", side="SELL", entry="3000",
                          sl="3010", tp="2990", lots="0.28",
                          expires_thai=datetime.fromtimestamp(self.bar + 180, THAI).strftime("%H:%M:%S"))
        self.form = self.enterContext(patch("planb_pending.StopForm")).return_value
        self.request = self.enterContext(patch("planb_pending.pending_request", return_value={"expiration": self.bar + 180}))
        self.enterContext(patch("planb_pending.mt5.order_check", return_value=Mock(retcode=0)))
        self.click = self.enterContext(patch("planb_pending.win32gui.SendMessageTimeout"))
        self.match = self.enterContext(patch("planb_pending.matching_order", return_value=987))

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

    def test_duplicate_prep_and_filled_notification_submit_once(self):
        for event in (self.event, self.event, dict(self.event, stage="FILLED")):
            planb.record(self.journal, event)
        self.feed.poll(lambda: False)
        self.click.assert_called_once()
        self.assertEqual(self.request.call_args.args[-1], Decimal("0.28"))
        self.assertEqual(self.form.setup_stop.call_args.args[0].lots, "0.28")
        self.assertEqual(self.status(), ["placed", "skipped"])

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
