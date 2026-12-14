from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import bot_status as status
from signals import Journal
from receiver import Probe
import time
import json


class StatusTest(TestCase):
    def test_account_status_compares_full_login_server_and_kind_without_writing(self):
        from demo_target import DemoTarget
        target = DemoTarget(1234, Path("terminal64.exe"))
        with patch("first_run_ui.terminal_windows", return_value={target.terminal: 99}), \
                patch("win32gui.GetWindowText") as title:
            title.return_value = "1234 - CastleMarket-Server: Demo Account - Hedge - Castle Market Ltd - [GOLD,M3]"
            color, label = status.mt5_status(target, target.identity)
            self.assertEqual(color, 1)
            self.assertNotIn("1234", label)
            self.assertIn("••••34", label)
            original = title.return_value
            for before, after in [("1234", "9934"), ("Demo", "Real"), ("CastleMarket-Server", "Other")]:
                title.return_value = original.replace(before, after)
                color, label = status.mt5_status(target, target.identity)
                self.assertEqual(color, 2)
                self.assertNotIn("9934", label)
            title.return_value = original.replace("Demo", "Real")
            self.assertIn("ยืนยันใช้เงินจริง", status.mt5_status(target)[1])
            self.assertIn("บัญชีเปลี่ยน", status.mt5_status(target, target.identity)[1])
            title.return_value = "MetaTrader 5"
            self.assertEqual(status.mt5_status(target)[0], 0)

    def test_mt5_closed_does_not_launch_terminal(self):
        from demo_target import DemoTarget
        with patch("first_run_ui.terminal_windows", return_value={}), patch("MetaTrader5.initialize") as init:
            self.assertEqual(status.mt5_status(DemoTarget(1234, Path("terminal64.exe")))[0], 0)
            init.assert_not_called()

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name) / "receiver"
        self.enterContext(patch.object(status, "build_opener")).return_value.open.side_effect = OSError()

    def test_blank_install_read_only(self):
        data = status.inspect_state(self.state)
        self.assertEqual(data["บอท"][1], "หยุดอยู่")
        self.assertEqual(data["บัญชีที่ตั้งไว้"][0], 0)
        self.assertFalse(self.state.exists())

    def test_only_tagged_demo_is_shown_without_identifiers(self):
        self.state.mkdir()
        path = self.state / "alerts.sqlite3"
        journal = Journal(path)
        from contextlib import closing
        with closing(journal.connect()) as conn:
            for i, (sid, mode) in enumerate([("planb@private", "demo"), ("planb@live", "live"),
                                              ("market@ordinary", "demo"), ("planb@draft", "preview")]):
                data = json.dumps({"side": "BUY", "lots": "0.02" if i == 0 else "0.09"})
                conn.execute("INSERT INTO signals VALUES (?,?,?,'filled','private-ticket',?)",
                             (sid, data, mode, time.time() + i))
            color, text = status.latest_demo_order(path)
            self.assertEqual(color, 1)
            self.assertIn("BUY 0.02", text)
            self.assertNotIn("private", text)
            conn.execute("UPDATE signals SET status='uncertain' WHERE mode='demo'")
            self.assertEqual(status.latest_demo_order(path)[0], 2)

    def test_malformed_session_never_shows_stopped(self):
        self.state.mkdir()
        (self.state / "desktop-session.txt").write_text("bad")
        self.assertEqual(status.inspect_state(self.state)["บอท"][0], 2)

    def test_pending_history_is_account_scoped(self):
        from contextlib import closing
        self.state.mkdir()
        path = self.state / "alerts.sqlite3"
        with closing(Journal(path).connect()) as db:
            db.execute("CREATE TABLE planb_receipts(id,received_utc,event_json)")
            db.execute("CREATE TABLE desktop_pending(receipt,account_key,status)")
            db.execute("INSERT INTO planb_receipts VALUES (1,?,?)", (time.time(),json.dumps({"side": "SELL"})))
            db.execute("INSERT INTO desktop_pending VALUES(1,'demo1','canceled')")
            self.assertIn("ยกเลิกแล้ว", status.latest_pending(path,"demo1")[1])
            self.assertNotIn("SELL", status.latest_pending(path,"demo2")[1])
            db.execute("UPDATE desktop_pending SET status='placed'")
            self.assertNotIn("ยกเลิกแล้ว", status.latest_pending(path,"demo1")[1])

    def test_clock_failure_is_not_success(self):
        with patch.object(status.TradingClock, "verify", side_effect=status.ClockError("Clock offset")):
            self.assertEqual(status.clock_status()[0], 2)

    def test_recorded_probe_does_not_imply_live_connection(self):
        self.state.mkdir()
        db = Journal(self.state / "alerts.sqlite3")
        db.accept(Probe("tv-test-2026-12-14T13:31:59Z", time.time()), "capture")
        data = status.inspect_state(self.state)
        self.assertIn("tv-test-", data["TEST ล่าสุด"][1])
        self.assertEqual(data["ตัวรับในเครื่อง"][1], "ปิดอยู่")
