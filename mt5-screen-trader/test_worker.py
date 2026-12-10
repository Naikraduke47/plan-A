"""Offline regression tests for queue transitions and at-most-once demo submission."""
import time
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from types import SimpleNamespace

from check_demo import send
from mt5_screen import DemoTerminal, mt5
from mt5_worker import process, run, worker_lock
from receiver import application, route
from signals import Journal, Signal


class WorkerTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.db = Journal(self.path / "alerts.sqlite3")
        self.s = Signal("test-1", "GOLD", "BUY", time.time(), "0.01", "3100", "3110")
        self.form = Mock()
        self.broker = Mock()

    def queue(self):
        self.db.announce("demo")
        self.assertEqual(self.db.accept(self.s, "worker"), "queued")
        return self.db.next("demo")

    def run_mock(self, signal):
        process(self.db, signal, "demo", self.broker, lambda: self.form, lambda: False, confirm_seconds=0)

    def test_full_and_duplicate(self):
        s = self.queue()
        self.broker.confirm.return_value = "order=123 lots=0.01"
        self.run_mock(s)
        self.assertEqual(self.db.recent()[0]["status"], "filled")
        self.assertEqual(self.db.accept(self.s, "worker"), "duplicate")
        self.assertIsNone(self.db.next("demo"))
        self.form.click.assert_called_once_with(s)

    def test_wrong_form_never_clicks(self):
        self.form.verify.side_effect = ValueError("lot readback differs")
        self.run_mock(self.queue())
        self.assertEqual(self.db.recent()[0]["status"], "skipped")
        self.form.click.assert_not_called()
        self.form.cancel.assert_called_once()

    def test_disconnect_after_dispatch_does_not_retry(self):
        s = self.queue()
        self.form.click.side_effect = TimeoutError("dispatch outcome unknown")
        self.run_mock(s)
        self.db.restart()
        self.assertEqual(self.db.uncertain(), [s])
        self.assertEqual(self.db.accept(s, "worker"), "duplicate")
        self.assertIsNone(self.db.next("demo"))
        self.form.click.assert_called_once()

    def test_unconfirmed_fill_pauses_execution(self):
        self.broker.confirm.return_value = None
        self.run_mock(self.queue())
        self.assertEqual(self.db.recent()[0]["status"], "uncertain")
        s = Signal("next", "GOLD", "SELL", time.time(), "0.01", "3110", "3100")
        self.assertEqual(self.db.accept(s, "worker"), "recorded")

    def test_crash_at_submission_boundary(self):
        s = self.queue()
        self.db.mark(s.signal_id, "preparing", "submitting")
        self.db.restart()
        self.assertEqual(self.db.uncertain(), [s])
        self.assertIsNone(self.db.next("demo"))

    def test_recovery_rechecks_after_temporary_disconnect(self):
        signal = self.queue()
        self.db.mark(signal.signal_id, "preparing", "submitting")

        def confirm(recovering):
            self.assertEqual(recovering, signal)
            self.assertEqual(self.db.recent()[0]["status"], "uncertain")
            self.assertIsNone(self.db.next("demo"))
            if self.broker.confirm.call_count == 1:
                raise ValueError("MT5 disconnected")
            (self.path / "mt5-worker.stop").touch()
            return "order=123 lots=0.01"

        self.broker.confirm.side_effect = confirm
        with (patch("mt5_screen.DemoTerminal", return_value=self.broker),
              patch("mt5_screen.OrderForm") as order_form,
              patch("mt5_screen.mt5.shutdown"),
              patch("mt5_worker.time.sleep")):
            run(self.path, "demo")

        self.assertEqual(self.broker.confirm.call_count, 2)
        self.assertEqual(self.db.recent()[0]["status"], "filled")
        order_form.assert_not_called()

    def test_idle_capture_is_never_replayed(self):
        self.assertEqual(self.db.accept(self.s, "worker"), "recorded")
        self.db.announce("demo")
        self.assertEqual(self.db.accept(self.s, "worker"), "duplicate")
        self.assertIsNone(self.db.next("demo"))

    def test_test_payload_never_queues_even_in_demo(self):
        self.db.announce("demo")
        payload = {"event":"TEST", "signal_id":"test-probe", "sent_at":datetime.now(timezone.utc).isoformat()}
        self.assertEqual(send(application(self.path, Decimal("0.10")), route(self.path), payload), "recorded")
        self.assertIsNone(self.db.next("demo"))

    def test_queue_is_abandoned_on_restart(self):
        self.db.announce("demo")
        self.db.accept(self.s, "worker")
        self.db.restart()
        self.assertEqual(self.db.recent()[0]["status"], "skipped")
        self.assertIsNone(self.db.next("demo"))

    def test_partial_or_wrong_protection_not_filled(self):
        broker = object.__new__(DemoTerminal)
        broker.account = Mock()
        deal = SimpleNamespace(comment=self.s.tag,symbol="GOLD",entry=mt5.DEAL_ENTRY_IN,
                               type=mt5.DEAL_TYPE_BUY,position_id=123,order=456,ticket=789,price=3105,volume=0.005)
        pos = SimpleNamespace(identifier=123,sl=3090,tp=3110,volume=0.01)
        with patch.object(mt5, "history_deals_get", return_value=[deal]), patch.object(mt5, "positions_get", return_value=[pos]):
            self.assertIsNone(broker.confirm(self.s))
            deal.volume = 0.01
            self.assertIsNone(broker.confirm(self.s))
            pos.sl = 3100
            self.assertIn("order=456", broker.confirm(self.s))

    def test_conflicting_tagged_entry_blocks_confirmation(self):
        broker = object.__new__(DemoTerminal)
        broker.account = Mock()
        buy = SimpleNamespace(comment=self.s.tag, symbol="GOLD", entry=mt5.DEAL_ENTRY_IN,
                              type=mt5.DEAL_TYPE_BUY, position_id=123, order=456, ticket=789,
                              price=3105, volume=0.01)
        sell = SimpleNamespace(**{**vars(buy), "type": mt5.DEAL_TYPE_SELL, "ticket": 790})
        position = SimpleNamespace(identifier=123, sl=3100, tp=3110, volume=0.01)
        with (patch.object(mt5, "history_deals_get", return_value=[buy, sell]),
              patch.object(mt5, "positions_get", return_value=[position])):
            self.assertIsNone(broker.confirm(self.s))

    def test_two_workers_cannot_own_one_database(self):
        with worker_lock(self.path):
            with self.assertRaises(RuntimeError), worker_lock(self.path):
                pass


if __name__ == "__main__":
    unittest.main()
