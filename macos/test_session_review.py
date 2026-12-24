"""Temporary journals and an offline MT5 adapter. No broker or running panel."""
from contextlib import closing
from dataclasses import asdict, replace
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

import bridge
import bot_status
from demo_target import DemoTarget
from signals import Journal, Signal
import session_review as review


class SessionReview(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(TemporaryDirectory())) / "receiver"
        self.state.mkdir()
        self.path = self.state / "alerts.sqlite3"
        self.journal = Journal(self.path)
        self.db = self.enterContext(closing(self.journal.connect()))
        self.sid = "a" * 32
        self.stop = self.state / "mt5-worker.stop"
        self.stop.touch()
        (self.state / "desktop-session.txt").write_text(self.sid)
        self.target = DemoTarget(12345678, self.state.parent / "terminal64.exe")
        self.identity = self.target.identity
        self.journal.desktop_update(self.sid, time.time(), "review",
                                    dict(reason="MT5 disconnected private-note", account_key=self.identity))
        self.enterContext(patch("bot_status.needs_setup", return_value=False))
        self.enterContext(patch("bot_status.read_target", return_value=self.target))
        self.enterContext(patch("bot_status.build_opener", side_effect=OSError))
        self.screen = self.enterContext(patch("bot_status.mt5_status",
                     return_value=bot_status.TerminalStatus(identity=self.identity)))
        self.enterContext(patch("bridge.STATE", self.state))
        self.b = object.__new__(bridge.Bridge)
        self.b.demo = self.b.worker = self.b.serving = self.b.challenge = None
        self.b.check_required = False
        self.use = self.enterContext(patch("demo_target.use_desktop_target", return_value=self.target))
        self.broker = self.enterContext(patch("mt5_screen.DemoTerminal")).return_value
        self.match = self.enterContext(patch("planb_pending.matching_order"))
        self.enterContext(patch("mt5_screen.mt5.shutdown"))
        for name in ("mt5_screen.mt5.order_send", "mt5_screen.OrderForm", "mt5_worker.run_desktop",
                     "waitress.create_server", "mt5_screen.mt5.login"):
            call = self.enterContext(patch(name, side_effect=AssertionError(name)))
            self.addCleanup(call.assert_not_called)

    def snapshot(self):
        return bot_status.inspect_state(self.state)

    def view(self):
        return review.describe(self.state, self.snapshot())

    def submit(self, token, **changes):
        msg = dict(action="review_session", identity=self.identity, token=token, confirmed=True)
        msg.update(changes)
        return self.b.handle(msg)

    def test_explicit_review_stops_once_without_erasing_history_or_starting(self):
        result = self.view()
        self.assertIn("ขาดการเชื่อมต่อ", result["reason"])
        self.assertNotIn("private-note", str(result))
        self.assertNotIn(self.identity, str(result))
        self.assertEqual(self.view(), result)
        token = result["token"]
        for changes in (dict(confirmed=False), dict(confirmed=1), dict(identity="other"), dict(token="")):
            with self.assertRaises(ValueError):
                self.submit(**dict({"token":token}, **changes))
        for name in ("challenge", "worker", "serving", "demo", "check_required"):
            with patch.object(self.b, name, Mock()), self.assertRaises(ValueError):
                self.submit(token)
        self.assertIn("หยุดอยู่", self.submit(token))
        self.assertIsNone(self.view())
        s = self.snapshot()
        self.assertEqual((s.mode, s.session, s.stop_set, s.health), ("stopped", self.sid, True, "offline"))
        self.assertGreater(s.details["owner_reviewed_at"], 0)
        self.assertIn("private-note", s.details["reason"])
        with self.assertRaises(ValueError):
            self.submit(token)
        self.use.assert_not_called()

    def test_review_requires_same_account_session_and_stop_marker(self):
        token = self.view()["token"]
        original = self.screen.return_value
        for screen in (replace(original, identity="other"), replace(original, issue="ตรวจบัญชี")):
            with patch("bot_status.mt5_status", return_value=screen):
                self.assertFalse(self.view()["token"])
                with self.assertRaises(ValueError):
                    self.submit(token)
        with patch("session_review.inspect_state", return_value=replace(self.snapshot(), health="record-only")), \
                self.assertRaises(ValueError):
            self.submit(token)
        (self.state / "desktop-last-stop.txt").write_text("new")
        with self.assertRaises(ValueError):
            self.submit(token)
        token = self.view()["token"]
        self.db.execute("UPDATE desktop_session SET heartbeat=heartbeat-1")
        with self.assertRaises(ValueError):
            self.submit(token)
        token = self.view()["token"]
        (self.state / "desktop-session.txt").write_text("b" * 32)
        with self.assertRaises(ValueError):
            self.submit(token)
        self.assertEqual(Journal.desktop_status(self.path, self.sid)["state"], "review")

    def test_crash_before_identity_only_when_initial_fields_empty_and_no_events(self):
        initial = dict(account="", server="", account_type="", reason="failed")
        for field in ("account", "server", "account_type"):
            self.journal.desktop_update(self.sid, 1, "review", dict(initial, **{field:"other"}))
            self.assertFalse(self.view()["token"])
        self.journal.desktop_update(self.sid, 1, "review", initial)
        token = self.view()["token"]
        self.db.execute("INSERT INTO desktop_events VALUES(1,?,?,1,NULL,NULL)", (self.sid, self.identity))
        self.assertFalse(self.view()["token"])
        self.db.execute("DELETE FROM desktop_events")
        self.submit(token)
        self.assertEqual(self.snapshot().mode, "stopped")

    def setup_pending(self):
        self.db.execute("""CREATE TABLE desktop_pending(tag TEXT PRIMARY KEY,request TEXT,
                           account_key TEXT,status TEXT,note TEXT,receipt INTEGER)""")

    def test_expired_worker_cannot_bypass_review_by_opening_receiver(self):
        self.journal.desktop_update(self.sid, 1, "running", dict(account_key=self.identity))
        self.assertIsNone(self.view())
        self.db.execute("UPDATE desktop_session SET heartbeat=heartbeat-60")
        self.setup_pending()
        self.db.executemany("INSERT INTO desktop_pending VALUES(?, '{}',?,?,'',1)",
                            (("A", self.identity, "watching"), ("B", "other", "watching"),
                             ("C", self.identity, "placed")))
        with self.assertRaises(ValueError):
            self.b.receive()
        result = self.view()
        self.assertIn("ขาดการติดต่อ", result["reason"])
        self.submit(result["token"])
        self.assertEqual(self.snapshot().mode, "stopped")
        self.assertEqual(dict(self.db.execute("SELECT tag,status FROM desktop_pending")),
                         {"A":"skipped", "B":"watching", "C":"placed"})

    def test_management_must_be_reviewed_first(self):
        token = self.view()["token"]
        self.db.execute("CREATE TABLE management(receipt INTEGER, account_key TEXT, tag TEXT, action TEXT, status TEXT, note TEXT)")
        self.db.execute("""INSERT INTO management VALUES(1,?,'a','cancel','uncertain','{"ticket":12}')""",
                        (self.identity,))
        self.assertFalse(self.view()["token"])
        with self.assertRaises(ValueError):
            self.submit(token)
        self.b.handle(dict(action="review_management", identity=self.identity,
                           review=self.snapshot().details["management_review"]))
        self.assertEqual(self.snapshot().mode, "review")
        self.submit(self.view()["token"])
        self.assertEqual(self.snapshot().mode, "stopped")

    def receipts(self):
        signal = Signal("example", "GOLD", "BUY", 1, "0.01", "2990", "3010")
        self.db.execute("INSERT INTO signals VALUES('example',?,'demo','uncertain','',1)",
                        (json.dumps(asdict(signal)),))
        self.db.execute("INSERT INTO desktop_submissions VALUES('example',?,'0.02')", (self.identity,))
        self.setup_pending()
        self.db.execute("INSERT INTO desktop_pending VALUES('tag', '{}',?,'submitting','',1)", (self.identity,))
        self.broker.confirm.return_value = "broker evidence"
        self.match.return_value = 12

    def assert_unresolved(self):
        self.assertEqual(self.snapshot().mode, "review")
        self.assertEqual(self.db.execute("SELECT status FROM signals").fetchone()[0], "uncertain")
        self.assertEqual(self.db.execute("SELECT status FROM desktop_pending").fetchone()[0], "submitting")

    def test_no_owner_override_or_partial_commit_of_unverified_results(self):
        self.receipts()
        token = self.view()["token"]
        for evidence, ticket in ((None, 12), ("broker evidence", None)):
            self.broker.confirm.return_value = evidence
            self.match.return_value = ticket
            with self.assertRaisesRegex(ValueError, "ห้ามส่งซ้ำ"):
                self.submit(token)
            self.assert_unresolved()
        self.match.return_value = 12
        self.submit(token)
        self.assertEqual(self.broker.confirm.call_args.args[0].lots, "0.02")
        self.assertEqual(tuple(self.db.execute("SELECT status,note FROM signals").fetchone()), ("filled","broker evidence"))
        self.assertEqual(tuple(self.db.execute("SELECT status,note FROM desktop_pending").fetchone()), ("placed","12"))
        self.assertEqual(self.snapshot().mode, "stopped")

    def test_foreign_receipts_and_changes_during_lookup_cannot_clear_review(self):
        self.receipts()
        for table in ("desktop_pending","desktop_submissions"):
            self.db.execute(f"UPDATE {table} SET account_key='other'")
            self.assertFalse(self.view()["token"])
            self.db.execute(f"UPDATE {table} SET account_key=?", (self.identity,))
        token = self.view()["token"]
        self.use.return_value = replace(self.target, login=9999999)
        with self.assertRaises(ValueError):
            self.submit(token)
        self.use.return_value = self.target
        def change(*args):
            self.db.execute("UPDATE desktop_pending SET request='changed'")
            return 12
        self.match.side_effect = change
        with self.assertRaises(ValueError):
            self.submit(token)
        self.assert_unresolved()

    def test_transaction_rolls_back_even_if_last_write_fails(self):
        self.receipts()
        self.db.execute("""CREATE TRIGGER reject_session BEFORE UPDATE ON desktop_session
                          BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.submit(self.view()["token"])
        self.assert_unresolved()
