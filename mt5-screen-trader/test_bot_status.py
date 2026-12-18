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
    def test_thai_windows_titles_and_mismatches(self):
        import os
        from demo_target import DemoTarget
        from mt5_screen import OrderForm
        target = DemoTarget(1234, Path("terminal64.exe"))
        with patch.dict(os.environ, NONG_ZUUS_MAC="0"), \
                patch("first_run_ui.terminal_windows", return_value={target.terminal: 99}), \
                patch("mt5_screen.local_target", return_value=target), \
                patch("win32gui.GetWindowText") as title:
            text = "1234 - CastleMarket-Server: บัญชีทดลอง - Hedge - Broker - [GOLD,M3]"
            title.return_value = text
            self.assertTrue(OrderForm.correct_title(99))
            self.assertEqual(status.mt5_status(target, target.identity).issue, "")
            for old, new in (("ทดลอง", "จริง"), ("ทดลอง", "อื่น"), ("Hedge", "Netting"),
                             ("GOLD", "SILVER"), ("CastleMarket", "Other"), ("1234", "12345")):
                title.return_value = text.replace(old, new)
                self.assertFalse(OrderForm.correct_title(99))
                self.assertTrue(status.mt5_status(target, target.identity).issue)

    def test_account_status_compares_full_login_server_and_kind_without_writing(self):
        from demo_target import DemoTarget
        target = DemoTarget(1234, Path("terminal64.exe"))
        with patch("first_run_ui.terminal_windows", return_value={target.terminal: 99}), \
                patch("win32gui.GetWindowText") as title:
            title.return_value = "1234 - CastleMarket-Server: Demo Account - Hedge - Castle Market Ltd - [GOLD,M3]"
            view = status.mt5_status(target, target.identity)
            self.assertFalse(view.issue)
            self.assertNotIn("1234", view.account)
            self.assertIn("••••34", view.account)
            original = title.return_value
            for before, after in [("1234", "9934"), ("Demo", "Real"), ("CastleMarket-Server", "Other")]:
                title.return_value = original.replace(before, after)
                view = status.mt5_status(target, target.identity)
                self.assertTrue(view.issue)
                self.assertNotIn("9934", view.account)
            title.return_value = original.replace("Demo", "Real")
            self.assertTrue(status.mt5_status(target).real)
            self.assertIn("บัญชีเปลี่ยน", status.mt5_status(target, target.identity).issue)
            title.return_value = "MetaTrader 5"
            self.assertTrue(status.mt5_status(target).issue)

    def test_mt5_closed_does_not_launch_terminal(self):
        from demo_target import DemoTarget
        with patch("first_run_ui.terminal_windows", return_value={}), patch("MetaTrader5.initialize") as init:
            self.assertIn("เปิด MT5", status.mt5_status(DemoTarget(1234, Path("terminal64.exe"))).issue)
            init.assert_not_called()

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name) / "receiver"
        self.enterContext(patch.object(status, "build_opener")).return_value.open.side_effect = OSError()

    def test_blank_install_read_only(self):
        snapshot = status.inspect_state(self.state)
        data = snapshot.rows
        self.assertIn("ผูกเดโม", status.summary(snapshot, None)[2])
        self.assertEqual(data["บอท"][1], "หยุดอยู่")
        self.assertEqual(data["บัญชีที่ตั้งไว้"][0], 0)
        self.assertFalse(self.state.exists())

    def test_test_receipt_is_specific_to_id_and_start_time(self):
        path = self.state.parent / "alerts.sqlite3"
        journal = Journal(path)
        now = time.time()
        for key in ("tv-test-1","tv-test-2"):
            journal.accept(Probe(key, now), "capture")
        self.assertEqual(status.latest_test(path,"tv-test-1",now)[1],"tv-test-1")
        self.assertIsNone(status.latest_test(path,"tv-test-1",now+10))
        self.assertIsNone(status.latest_test(path,"tv-test-3",now))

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
        self.assertEqual(status.inspect_state(self.state).rows["บอท"][0], 2)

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
        db.accept(Probe("tv-test-2000-01-01T00:00:00Z", time.time()), "capture")
        data = status.inspect_state(self.state).rows
        self.assertIn("tv-test-", status.latest_test(db.path)[1])
        self.assertNotIn("TEST ล่าสุด", data)
        self.assertEqual(data["ตัวรับในเครื่อง"][1], "ปิดอยู่")


class CompactStatusTest(TestCase):
    def panel(self, mode, *, real=False, issue="", clock=(1, "ผ่าน")):
        terminal = status.TerminalStatus(issue, status.account_label(1234, "real" if real else "demo"), real)
        return status.summary(status.Snapshot(mode, terminal, {}, configured=True), clock)

    def test_demo_instructions_follow_bot_state(self):
        self.assertIn("ตรวจบัญชี", self.panel("stopped")[2])
        title, color, hint = self.panel("running")
        self.assertIn("กำลังทำงาน", title)
        self.assertEqual(color, 1)
        self.assertIn("เปิดคอมพิวเตอร์", hint)

    def test_real_requires_confirmation_and_warns_while_running(self):
        self.assertIn("ยืนยันใช้เงินจริง", self.panel("stopped", real=True)[2])
        self.assertIn("ยังไม่ส่งคำสั่ง", self.panel("confirming", real=True)[2])
        self.assertIn("กำลังใช้เงินจริง", self.panel("running", real=True)[2])
        self.assertEqual(self.panel("running", real=True)[1], 2)

    def test_clock_warning_visible_without_opening_details(self):
        self.assertIn("ตรวจเวลา", self.panel("stopped", clock=None)[2])
        for mode in ("stopped", "running", "clock-paused"):
            self.assertEqual(self.panel(mode, clock=(2, "Sync now"))[1:], (2, "Sync now"))
        self.assertIn("พัก", self.panel("clock-paused")[0])

    def test_account_change_is_visible_even_if_clock_pending(self):
        self.assertEqual(self.panel("running", issue="บัญชีเปลี่ยน", clock=None)[1:], (2, "บัญชีเปลี่ยน"))

    def test_uncertain_states_never_suggest_start(self):
        for mode in ("unknown", "review", "starting", "unexpected"):
            _, color, hint = self.panel(mode)
            self.assertNotEqual(color, 1)
            self.assertNotIn("Start Bot", hint)
