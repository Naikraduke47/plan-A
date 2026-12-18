"""Offline quote checks. The UI dispatch is intercepted before it can reach MT5."""
import csv
import io
import json
import sqlite3
import time
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from entry_price import DEFAULT_MAX_ADVERSE_POINTS, EntryPrice, points_limit
from mt5_screen import OrderForm
from mt5_worker import process
from signals import Journal, Signal
from watch_entry import watch


class EntryCheckTest(unittest.TestCase):
    def test_direction_and_point_size(self):
        for side, bid, ask, expected in [
            ("BUY", "3000.01", "3000.15", 15), ("SELL", "2999.85", "2999.99", 15),
            ("BUY", "2999.70", "2999.84", 0), ("SELL", "3000.10", "3000.24", 0)
        ]:
            with self.subTest(side=side, bid=bid):
                result = EntryPrice.compare(side, "3000", bid, ask, "0.01")
                self.assertEqual(result.adverse_points, expected)
                self.assertEqual(result.spread_points, 14)
                self.assertIn("quote=", result.check(expected))
        self.assertEqual(EntryPrice.compare("BUY", 10, 10, "10.015", "0.001").adverse_points, 15)

    def test_invalid_limits(self):
        for limit in ("NaN", "-1", "Infinity", "bad"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                points_limit(limit)

    def test_default_accepts_200_points_and_rejects_201_on_both_sides(self):
        for side, bid, ask, beyond_bid, beyond_ask in [
            ("BUY", "3001.99", "3002.00", "3002.00", "3002.01"),
            ("SELL", "2998.00", "2998.01", "2997.99", "2998.00"),
        ]:
            with self.subTest(side=side):
                at_limit = EntryPrice.compare(side, "3000", bid, ask, "0.01")
                self.assertIn("limit=200 ", at_limit.check(DEFAULT_MAX_ADVERSE_POINTS))
                beyond = EntryPrice.compare(side, "3000", beyond_bid, beyond_ask, "0.01")
                with self.assertRaisesRegex(ValueError, "adverse_points=201 "):
                    beyond.check(DEFAULT_MAX_ADVERSE_POINTS)

    def setup_worker(self, entry="3000"):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        journal = Journal(Path(tmp.name) / "alerts.sqlite3")
        signal = Signal("case", "GOLD", "BUY", time.time(), "0.01", "2990", "3010", entry)
        journal.accept(signal, "demo")
        signal = journal.next("demo")
        broker = Mock()
        form = Mock(spec=OrderForm)
        form.click.side_effect = lambda s, before_dispatch: OrderForm.click(form, s, before_dispatch)
        broker.confirm.return_value = "order=1 deal=1 price=3000.10"
        return journal, signal, broker, form

    def test_recheck_during_final_click(self):
        journal, signal, broker, form = self.setup_worker()
        ok = SimpleNamespace(bid=3000, ask=3000.05)
        moved = SimpleNamespace(bid=3000.10, ask=3000.15)
        broker.validate.side_effect = [(ok, 0.01), (ok, 0.01), (moved, 0.01)]
        with patch("mt5_screen.win32gui.SendMessageTimeout") as dispatch:
            process(journal, signal, "demo", broker, lambda: form, lambda: False, 0, 10)
        dispatch.assert_not_called()
        self.assertEqual(journal.recent()[0]["status"], "skipped")
        self.assertIn("adverse_points=15", journal.recent()[0]["note"])
        form.cancel.assert_called_once()

    def test_limit_equality_one_dispatch_and_duplicate(self):
        journal, signal, broker, form = self.setup_worker()
        broker.validate.return_value = SimpleNamespace(bid=3000.02, ask=3000.10), 0.01
        with patch("mt5_screen.win32gui.SendMessageTimeout") as dispatch:
            process(journal, signal, "demo", broker, lambda: form, lambda: False, 0, 10)
        dispatch.assert_called_once()
        self.assertEqual(journal.recent()[0]["status"], "filled")
        self.assertIn("adverse_points=10", journal.recent()[0]["note"])
        self.assertEqual(journal.accept(signal, "demo"), "duplicate")

    def test_guard_skips_legacy_missing_entry(self):
        journal, signal, broker, form = self.setup_worker(None)
        process(journal, signal, "demo", broker, lambda: form, lambda: False, 0, 10)
        self.assertEqual(journal.recent()[0]["status"], "skipped")
        form.open.assert_not_called()
        with closing(journal.connect()) as db:
            old = json.loads(db.execute("SELECT payload FROM signals").fetchone()[0])
        self.assertNotIn("entry", old)
        self.assertEqual(journal.accept(signal, "demo"), "duplicate")
        with self.assertRaises(FileExistsError):
            journal.accept(replace(signal, entry="3000"), "demo")

    def test_stale_signal_with_acceptable_price_never_dispatched(self):
        journal, signal, broker, form = self.setup_worker()
        broker.validate.return_value = SimpleNamespace(bid=3000, ask=3000), 0.01
        with patch("signals.time.time", return_value=signal.sent + 61):
            process(journal, signal, "demo", broker, lambda: form, lambda: False, 0, 10)
        self.assertEqual(journal.recent()[0]["status"], "skipped")
        form.click.assert_not_called()

    def test_json_reference_contract(self):
        data = dict(signal_id="case", sent_at=datetime.now(timezone.utc).isoformat(), side="SELL",
                    symbol="GOLD", entry="3000.00", sl="3010", tp="2990", lots="1.25")
        self.assertEqual(Signal.parse(data, "GOLD").lots, "1.25")
        self.assertEqual(Signal.parse(data, "GOLD").entry, "3000")
        with self.assertRaises(ValueError):
            Signal.parse(dict(data, entry="2980"), "GOLD")

    def test_watch_only_new_market_signals(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE planb_receipts(id INTEGER PRIMARY KEY,received_utc REAL,event_json TEXT)")
            def add(stage):
                message = dict(stage=stage, symbol="XAUUSD", side="BUY", entry="3000")
                db.execute("INSERT INTO planb_receipts(received_utc,event_json) VALUES(?,?)",
                           (time.time(), json.dumps(message)))
            add("SIGNAL")
            def insert_new(_):
                add("PREP")
                add("SIGNAL")
            stream = io.StringIO()
            quote = Mock(return_value=(3000, 3000.15, 0.01))
            with patch("watch_entry.time.monotonic", side_effect=[0, 0, 0, 2]), \
                 patch("watch_entry.time.sleep", side_effect=insert_new):
                watch(db, quote, 1, 10, stream)
        rows = list(csv.DictReader(io.StringIO(stream.getvalue())))
        self.assertEqual([(r["receipt"], r["result"]) for r in rows], [("3", "over_limit")])
        quote.assert_called_once()
