"""No real MT5 instance, credentials, account files or trading actions."""
import ctypes
from dataclasses import replace
import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import patch

import win32gui
import mac_accounts as ac
import wine_navigator as tree
from bridge import Bridge
from bot_status import Snapshot, TerminalStatus
from demo_target import SERVER, DemoTarget


class Accounts(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, APPDATA=str(root)))
        self.root = root
        self.path = root / "program" / "terminal64.exe"
        self.path.parent.mkdir()
        self.path.touch()
        self.state = root / "receiver"
        self.state.mkdir()
        self.a, self.b = [DemoTarget(n, self.path) for n in (12345678, 98765432)]
        self.active = self.a
        self.saved = root / "demo-target.json"
        self.original = json.dumps(dict(login=self.a.login, terminal=str(self.path)))
        self.saved.write_text(self.original)
        self.enterContext(patch.object(ac, "terminal_windows", return_value={self.path: 11}))
        self.window = self.enterContext(patch.object(ac, "window", return_value=(11, 13)))
        self.nav = self.enterContext(patch.object(ac, "navigator", return_value=[self.a.login, self.b.login]))
        self.enterContext(patch("win32gui.GetWindowText", side_effect=lambda _:
            f"{self.active.login} - {SERVER}: Demo Account - Hedge - Test - [GOLD,M3]"))
        self.status = self.enterContext(patch.object(ac, "inspect_state", side_effect=self.snapshot))
        self.screen = self.enterContext(patch.object(ac, "mt5_status", side_effect=lambda t: self.snapshot().terminal))
        self.enterContext(patch("mac_accounts.time.sleep"))
        self.connect = self.enterContext(patch.object(ac.mt5, "initialize", return_value=True))
        self.quit = self.enterContext(patch.object(ac.mt5, "shutdown"))
        self.info = self.enterContext(patch.object(ac.mt5, "terminal_info",
                                      return_value=Obj(connected=True, path=str(self.path.parent))))
        self.account = self.enterContext(patch.object(ac.mt5, "account_info", side_effect=self.details))
        self.login = self.enterContext(patch.object(ac.mt5, "login", side_effect=self.change))
        send = self.enterContext(patch.object(ac.mt5, "order_send", side_effect=AssertionError("trade")))
        self.addCleanup(send.assert_not_called)
        self.picker = ac.Picker(self.state)
        self.bridge = object.__new__(Bridge)
        self.bridge.demo = None
        self.bridge.picker = self.picker
        self.bridge.worker = self.bridge.serving = self.bridge.challenge = None

    def details(self):
        return Obj(login=self.active.login, server=SERVER, trade_mode=ac.mt5.ACCOUNT_TRADE_MODE_DEMO,
                   trade_allowed=True, margin_mode=ac.mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)

    def change(self, login, *, server, timeout):
        self.assertEqual((server, timeout), (SERVER, 12000))
        self.active = {self.a.login:self.a, self.b.login:self.b}[login]
        return True

    def snapshot(self, *_):
        return Snapshot("stopped", TerminalStatus(identity=self.active.identity), {}, stop_set=True)

    def token(self):
        result = self.bridge.handle(dict(action="list_accounts"))
        self.assertNotIn(str(self.a.login), json.dumps(result))
        self.assertNotIn(str(self.b.login), json.dumps(result))
        return next(r["token"] for r in result["rows"] if r["source"] == "Navigator")

    def switch(self, token, confirmed=True):
        return self.bridge.handle(dict(action="switch_account", token=token, confirmed=confirmed))

    def test_prebind_discovery_and_damaged_pin(self):
        self.saved.write_text("{")
        with self.assertRaises(ac.AccountError):
            ac.discover(self.state)
        self.saved.unlink()
        found = ac.discover(self.state)
        self.assertFalse(found.bound)
        self.assertFalse(self.saved.exists())
        self.assertEqual(len(found.rows), 2)
        for windows in ({}, {self.path:11, self.root / "other":22}):
            with patch.object(ac, "terminal_windows", return_value=windows), self.assertRaises(ac.AccountError):
                ac.discover(self.state)

    def test_thai_and_unlabelled_require_explicit_matching_proof(self):
        import bot_status
        import mt5_screen
        self.enterContext(patch.dict(os.environ, NONG_ZUUS_MAC="1"))
        self.enterContext(patch.object(ac, "_proof", None))
        self.enterContext(patch("first_run_ui.terminal_windows", return_value={self.path:11}))
        self.enterContext(patch.object(ac.win32process, "GetWindowThreadProcessId", return_value=(1,13)))
        self.status.side_effect = lambda _: Snapshot("stopped", TerminalStatus(ac.VERIFY), {}, stop_set=True)
        self.screen.side_effect = bot_status.mt5_status
        for caption, kind in [(" - Hedge", "real"), (": บัญชีจริง - เฮดจ์", "real"),
                              (": บัญชีทดลอง - Hedge", "demo")]:
            target = replace(self.b, account_type=kind)
            data = self.details()
            data.login = target.login
            if kind == "real":
                data.trade_mode = ac.mt5.ACCOUNT_TRADE_MODE_REAL
            self.account.side_effect = lambda: data
            title = f"{target.login} - {SERVER}{caption} - Example - [GOLD,M3]"
            with patch("win32gui.GetWindowText", return_value=title), patch.object(mt5_screen, "local_target", return_value=target):
                self.assertEqual(bot_status.mt5_status(target).issue, ac.VERIFY)
                self.assertFalse(mt5_screen.OrderForm.correct_title(11))
                self.assertEqual(ac.verify_active(self.state), target.identity)
                self.assertEqual(ac.discover(self.state).identity, target.identity)
                self.assertEqual(bot_status.mt5_status(target).real, kind == "real")
                self.assertTrue(mt5_screen.OrderForm.correct_title(11))
                data.login = self.a.login
                self.assertFalse(mt5_screen.OrderForm.correct_title(11))
                self.assertFalse(ac.verified_title(self.path, 12, title))
                self.assertFalse(ac.verified_title(self.path, 11, title))
        self.login.assert_not_called()
        self.assertEqual(self.saved.read_text(), self.original)

    def test_thai_first_binding_must_be_verified_demo(self):
        self.enterContext(patch.object(ac, "_proof", None))
        self.enterContext(patch.object(ac.win32process, "GetWindowThreadProcessId", return_value=(1,13)))
        title = f"{self.a.login} - {SERVER}: บัญชีทดลอง - Hedge - Broker - [GOLD,M3]"
        with patch("win32gui.GetWindowText", return_value=title):
            ac.confirm_first_demo(self.a, 11)
            self.assertEqual(ac.verified_title(self.path, 11, title), self.a)
            with self.assertRaises(ac.AccountError):
                ac.confirm_first_demo(replace(self.a, account_type="real"), 11)
        self.login.assert_not_called()
        self.quit.assert_called_once()

    def test_reject_mismatched_type_server_and_rights(self):
        self.enterContext(patch.object(ac, "_proof", None))
        for label, server, allowed in [("บัญชีจริง", SERVER, True), ("บัญชีทดลอง", SERVER, False),
                                       ("บัญชีทดลอง", "Other", True)]:
            title = f"{self.a.login} - {server}: {label} - Hedge - Example - [GOLD,M3]"
            data = self.details()
            data.trade_allowed = allowed
            self.account.side_effect = lambda: data
            with patch("win32gui.GetWindowText", return_value=title):
                self.assertFalse(ac.attest(self.a, 11, 13))
                self.assertIsNone(ac._proof)
        self.login.assert_not_called()

    def test_round_trip_does_not_rebind_or_retry(self):
        for dest in (self.b, self.a):
            token = self.token()
            self.assertIn("สลับเป็น", self.switch(token))
            self.assertEqual(self.active, dest)
            self.login.assert_called_with(dest.login, server=SERVER, timeout=12000)
            self.assertTrue(self.bridge.check_required)
            with self.assertRaises(ac.AccountError):
                self.switch(token)
        self.assertEqual(self.login.call_count, 2)
        self.assertEqual(self.quit.call_count, 2)
        self.assertEqual(self.saved.read_text(), self.original)
        self.assertFalse((self.root / "trade-target.json").exists())

    def test_empty_closed_single_hidden_and_collision(self):
        self.window.return_value = (None, None)
        result = self.picker.scan()
        self.assertFalse(result["opened"])
        self.assertFalse(any(r["token"] for r in result["rows"]))
        self.window.return_value = (11, 13)
        self.nav.return_value = [self.a.login]
        self.assertEqual(len(self.picker.scan()["rows"]), 1)
        self.nav.side_effect = OSError()
        self.assertFalse(self.picker.scan()["complete"])
        self.nav.side_effect = None
        self.nav.return_value = [self.b.login]
        (self.path.parent/"bases"/SERVER/"trades"/"99995432").mkdir(parents=True)
        result = self.picker.scan()
        self.assertTrue(result["rows"][1]["collision"])
        self.assertFalse(any(r["token"] for r in result["rows"]))
        self.assertIn("ยังไม่ทราบ", result["rows"][1]["label"])
        self.connect.assert_not_called()
        self.login.assert_not_called()

    def test_only_matching_origin_and_server_and_numeric_folders(self):
        for letter, origin, server, name in (("a", self.path.parent, SERVER, "1234567"),
                ("b", self.root, SERVER, "1234568"), ("c", self.path.parent, "Other", "1234569"),
                ("d", self.path.parent, SERVER, "not-number")):
            base = self.root / "MetaQuotes/Terminal" / (letter * 32)
            (base / "bases" / server / "trades" / name).mkdir(parents=True)
            (base / "origin.txt").write_text(str(origin), encoding="utf-16")
        self.assertEqual(ac.history(self.path), [1234567])
        self.assertFalse(ac.local(Path("Z:/other/terminal64.exe")))
        self.nav.return_value = [self.a.login, 1234567]
        self.assertEqual(self.picker.scan()["rows"][1]["source"], "Navigator")
        self.nav.return_value = [self.a.login]
        self.assertEqual(self.picker.scan()["rows"][1]["source"], "ประวัติ MT5")

    def test_old_list_changed_source_pid_item_or_no_confirmation(self):
        token = self.token()
        self.picker.scan()
        with self.assertRaises(ac.AccountError):
            self.switch(token)
        with self.assertRaises(ac.AccountError):
            self.switch(self.token(), False)
        token = self.token()
        self.picker.until = 0
        with self.assertRaises(ac.AccountError):
            self.switch(token)
        token = self.token()
        self.active = self.b
        with self.assertRaises(ac.AccountError):
            self.switch(token)
        self.active = self.a
        token = self.token()
        self.window.return_value = (11, 99)
        with self.assertRaises(ac.AccountError):
            self.switch(token)
        token = self.token()
        self.nav.return_value = [self.a.login]
        with self.assertRaises(ac.AccountError):
            self.switch(token)
        self.login.assert_not_called()

    def test_busy_review_and_recheck(self):
        for field in ("worker","serving","challenge"):
            token = self.token()
            with patch.object(self.bridge,field,True), self.assertRaises(ValueError):
                self.switch(token)
        s = self.snapshot()
        for changed in (replace(s, mode="review"), replace(s, health="record-only"),
                        replace(s, stop_set=False), replace(s, details={"management_review": {"id":1}})):
            self.status.side_effect = [s,changed]
            with self.assertRaises(ValueError):
                self.switch(self.token())
        self.login.assert_not_called()

    def test_disconnect_timeout_missing_password_and_screen_mismatch(self):
        self.info.return_value.connected = False
        with self.assertRaises(ac.AccountError):
            self.switch(self.token())
        self.login.assert_not_called()
        self.info.return_value.connected = True
        self.login.side_effect = None
        self.login.return_value = False
        with self.assertRaisesRegex(ac.AccountError, "ยังยืนยัน"):
            self.switch(self.token())
        self.login.side_effect = TimeoutError("sensitive")
        with self.assertRaisesRegex(ac.AccountError, "ยังยืนยัน"):
            self.switch(self.token())
        self.login.side_effect = self.change
        self.screen.side_effect = None
        self.screen.return_value = self.snapshot().terminal
        with self.assertRaisesRegex(ac.AccountError, "ยังยืนยัน"):
            self.switch(self.token())
        self.assertEqual(self.login.call_count, 3)
        self.assertEqual(self.quit.call_count, 4)

    def test_destination_not_ready_is_explicit(self):
        self.screen.side_effect = lambda t: TerminalStatus("เปิด GOLD", identity=t.identity)
        self.assertIn("ยังไม่พร้อมเริ่ม", self.switch(self.token()))
        self.login.assert_called_once()


class TreeTest(TestCase):
    def test_real_wine_tree_with_synthetic_accounts(self):
        # A private, hidden common control in the test process. No desktop enumeration.
        ctypes.windll.comctl32.InitCommonControls()
        h = win32gui.CreateWindow("SysTreeView32","",0,0,0,100,100,0,0,0,None)
        self.addCleanup(win32gui.DestroyWindow,h)
        def insert(parent, text):
            label = ctypes.create_unicode_buffer(text)
            data = struct.pack("<qq",parent,-65534) + tree.ITEM.pack(
                1,0,0,0,ctypes.addressof(label),len(label),0,0,0,0)
            buf = ctypes.create_string_buffer(data)
            item = tree.send(h,0x1132,0,ctypes.addressof(buf))
            self.assertTrue(item)
            return item
        accounts = insert(insert(-65536,"MT5"),"Accounts")
        insert(insert(accounts,"Other"),"999999: ignore")
        insert(insert(accounts,SERVER),"123456: example")
        with patch.object(tree.gui,"EnumChildWindows",side_effect=lambda p,cb,d: cb(h,d)), \
                patch.object(tree.gui,"IsWindowVisible",return_value=True):
            self.assertEqual(tree.navigator(h,os.getpid()), [123456])
