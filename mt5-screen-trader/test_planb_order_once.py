import io
import json
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import receiver
from mt5_worker import process
from planb_order_once import alert_text, claim, recover_rounds, fresh_levels
from signals import Journal, Signal


class OneOrderTest(unittest.TestCase):
    def test_demo_alert_uses_price_grid_and_changed_lots(self):
        tick = SimpleNamespace(bid=2500.12, ask=2500.55)
        buy = fresh_levels("BUY", tick, Decimal("6.00"), 0.01)
        self.assertEqual(buy, (Decimal("2494.12"), Decimal("2506.55")))
        self.assertEqual(fresh_levels("SELL", tick, Decimal("6.00"), 0.01), buy[::-1])
        with self.assertRaises(ValueError):
            fresh_levels("BUY", tick, Decimal("6.005"), 0.01)
        message = alert_text(self.key, "BUY", *buy, Decimal("0.02"))
        stamp = datetime.fromtimestamp(self.opened, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        msg = message.replace("{{ticker}}", "XAUUSD").replace("{{close}}", "2500.2").replace("{{timenow}}", stamp)
        self.assertEqual(self.post(msg), (200, "planb_test_recorded"))
        result = claim(self.journal, self.key, "demo", self.opened, "BUY", *buy, Decimal("0.02"))
        self.assertEqual((result.entry, result.lots), ("2500.2", "0.02"))

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        state = Path(folder.name)
        self.app = receiver.application(state)
        self.path = receiver.route(state)
        self.journal = Journal(state / "alerts.sqlite3")
        self.journal.announce("demo")  # A regular worker must never consume a tagged test.
        self.opened = time.time()
        self.key = "1" * 32

    def message(self, side="BUY", key=None, sent=None):
        sl, tp = (Decimal("2995"), Decimal("3005")) if side == "BUY" else (Decimal("3005"), Decimal("2995"))
        template = alert_text(key or self.key, side, sl, tp)
        stamp = datetime.fromtimestamp(sent or self.opened, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return template.replace("{{ticker}}", "XAUUSD").replace("{{close}}", "3000").replace("{{timenow}}", stamp)

    def post(self, message):
        data = message.encode()
        env = {"PATH_INFO": self.path, "REMOTE_ADDR": min(receiver.SENDERS), "wsgi.url_scheme": "https",
               "REQUEST_METHOD": "POST", "CONTENT_TYPE": "text/plain", "CONTENT_LENGTH": str(len(data)),
               "wsgi.input": io.BytesIO(data)}
        codes = []
        body = self.app(env, lambda code, headers: codes.append(code.split()[0]))
        return int(codes[0]), json.loads(b"".join(body))["result"]

    def take(self, side="BUY", opened=None, mode="demo"):
        sl, tp = (Decimal("2995"), Decimal("3005")) if side == "BUY" else (Decimal("3005"), Decimal("2995"))
        return claim(self.journal, self.key, mode, self.opened if opened is None else opened, side, sl, tp)

    def test_market_buy_and_sell_and_replays(self):
        for side, key in (("BUY", "a"*32), ("SELL", "b"*32)):
            with self.subTest(side=side):
                self.key = key
                message = self.message(side)
                self.assertEqual(self.post(message), (200, "planb_test_recorded"))
                self.assertIsNone(self.journal.next("demo"))
                signal = self.take(side)
                form, broker = Mock(), Mock()
                broker.validate.return_value = (SimpleNamespace(bid=3000, ask=3000), 0.01)
                broker.confirm.return_value = "demo broker fixture: fill and protections matched"
                form.click.side_effect = lambda order, before_dispatch: before_dispatch()
                process(self.journal, signal, "demo", broker, lambda: form, lambda: False, max_adverse_points=5)
                form.click.assert_called_once()
                self.assertEqual(self.journal.recent()[0]["status"], "filled")
                self.assertEqual(self.post(message), (200, "planb_test_duplicate"))
                with self.assertRaisesRegex(ValueError, "already processed"):
                    self.take(side)

    def test_any_other_event_or_wrong_symbol_lot_or_timestamp_cannot_submit(self):
        self.assertEqual(self.post(self.message().split("\nTest-ID:")[0])[0], 200)
        self.assertIsNone(self.take())
        for message in (self.message().replace("XAUUSD", "EURUSD"),
                        self.message().replace("Lot Size: 0.01", "Lot Size: 0"), self.message(sent=self.opened - 70),
                        self.message().replace("Sent-At:", "Other:"), self.message().replace("BUY SIGNAL", "CANCEL")):
            self.assertEqual(self.post(message)[0], 400)
        self.assertIsNone(self.take())
        self.assertEqual(self.post(self.message(key="c"*32))[0], 200)
        self.assertIsNone(self.take())

    def test_nondefault_lot_requires_exact_round_approval(self):
        message = self.message("SELL").replace("Lot Size: 0.01", "Lot Size: 0.28")
        self.assertEqual(self.post(message), (200, "planb_test_recorded"))
        with self.assertRaisesRegex(ValueError, "differs"):
            self.take("SELL")
        self.key = "7" * 32
        self.assertEqual(self.post(self.message("SELL").replace("Lot Size: 0.01", "Lot Size: 0.28"))[0], 200)
        signal = claim(self.journal, self.key, "demo", self.opened, "SELL", Decimal("3005"), Decimal("2995"), Decimal("0.28"))
        self.assertEqual(signal.lots, "0.28")

    def test_mismatched_levels_consume_round_without_clicking(self):
        self.assertEqual(self.post(self.message().replace("2995", "2994"))[0], 200)
        with self.assertRaisesRegex(ValueError, "differs"):
            self.take()
        self.assertEqual(self.journal.recent()[0]["status"], "skipped")
        self.assertEqual(self.post(self.message())[0], 409)

    def test_stale_prearmed_receipt_and_restart(self):
        self.post(self.message())
        with self.assertRaisesRegex(ValueError, "predates"):
            self.take(opened=self.opened + 2)
        self.key = "c"*32
        message = self.message()
        self.post(message)
        self.take(mode="preview")
        broker = Mock()
        recover_rounds(self.journal, broker)
        broker.confirm.assert_not_called()
        self.assertEqual(self.journal.recent()[0]["status"], "skipped")
        self.assertEqual(self.post(message), (200, "planb_test_duplicate"))
        with self.assertRaisesRegex(ValueError, "already processed"):
            self.take()

    def test_restart_after_dispatch_requires_broker_evidence_and_never_replays(self):
        message = self.message()
        self.assertEqual(self.post(message), (200, "planb_test_recorded"))
        signal = self.take()
        form, broker = Mock(), Mock()
        broker.validate.return_value = (SimpleNamespace(bid=3000, ask=3000), 0.01)

        def crash_after_dispatch(order, before_dispatch):
            before_dispatch()
            raise SystemExit

        form.click.side_effect = crash_after_dispatch
        with self.assertRaises(SystemExit):
            process(self.journal, signal, "demo", broker, lambda: form, lambda: False, max_adverse_points=50)
        self.assertEqual(self.journal.recent()[0]["status"], "submitting")

        self.journal = Journal(self.journal.path)
        broker.confirm.return_value = None
        with self.assertRaisesRegex(ValueError, "unfinished order"):
            recover_rounds(self.journal, broker)
        self.assertEqual(self.journal.uncertain(), [signal])
        self.assertEqual(self.post(message), (200, "planb_test_duplicate"))
        with self.assertRaisesRegex(ValueError, "already processed"):
            self.take()

        broker.confirm.return_value = "order=456 deal=789 lots=0.01 sl=2995 tp=3005"
        recover_rounds(self.journal, broker)
        broker.confirm.assert_called_with(signal)
        self.assertEqual(self.journal.recent()[0]["status"], "filled")
        self.assertEqual(self.post(message), (200, "planb_test_duplicate"))
        form.click.assert_called_once()

    def test_recovery_leaves_the_regular_worker_queue_intact(self):
        signal = Signal("regular", "GOLD", "BUY", time.time(), "0.01", "2995", "3005")
        self.assertEqual(self.journal.accept(signal, "worker"), "queued")
        broker = Mock()
        with self.assertRaisesRegex(ValueError, "unfinished order"):
            recover_rounds(self.journal, broker)
        self.assertEqual(self.journal.recent()[0]["status"], "queued")
        broker.confirm.assert_not_called()

    def test_concurrent_replays_and_claims_have_one_winner(self):
        message = self.message()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(self.post, [message] * 4))
            self.assertEqual(results.count((200, "planb_test_recorded")), 1)
            self.assertEqual(results.count((200, "planb_test_duplicate")), 3)
            attempts = [pool.submit(self.take) for _ in range(3)]
            self.assertEqual(sum(a.exception() is None for a in attempts), 1)

