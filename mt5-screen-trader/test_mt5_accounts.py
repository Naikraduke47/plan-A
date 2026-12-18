"""Exercise Windows account discovery and switching without opening or logging into MT5."""
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import patch

import MetaTrader5 as mt5

import mt5_accounts as picker
from bot_status import Snapshot, TerminalStatus
from demo_target import DemoTarget, SERVER


class Accounts(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.terminal = self.root / "mt5" / "terminal64.exe"
        self.old = DemoTarget(1234567, self.terminal)
        self.new = DemoTarget(2345678, self.terminal, SERVER, "real")
        self.state = self.root / "receiver"
        self.now = Snapshot("stopped", TerminalStatus(identity=self.old.identity), {}, stop_set=True)
        self.item = picker.Account(self.new.login, "", "Navigator")
        self.row = picker.Account(self.old.login, "demo", "ใช้งานอยู่")
        self.listing = picker.AccountList(self.terminal, 42, self.old.identity, (self.row, self.item))
        self.enterContext(patch.object(picker, "configured_target", return_value=self.old))
        self.windows = self.enterContext(patch.object(picker, "terminal_windows", return_value={self.terminal: 42}))
        self.status = self.enterContext(patch.object(picker, "inspect_state", return_value=self.now))
        self.screen = self.enterContext(patch.object(picker, "mt5_status",
            return_value=TerminalStatus("", "บัญชีเงินจริง ••••5678", True, self.new.identity)))
        self.enterContext(patch.object(picker.time, "sleep"))
        self.login = self.enterContext(patch.object(mt5, "login", return_value=True))
        self.init = self.enterContext(patch.object(mt5, "initialize", return_value=True))
        self.shutdown = self.enterContext(patch.object(mt5, "shutdown"))
        self.enterContext(patch.object(mt5, "terminal_info", return_value=Obj(path=str(self.terminal.parent), connected=True)))
        self.before = Obj(login=self.old.login, server=SERVER, trade_mode=mt5.ACCOUNT_TRADE_MODE_DEMO)
        self.after = Obj(login=self.new.login, server=SERVER, trade_mode=mt5.ACCOUNT_TRADE_MODE_REAL,
                         margin_mode=mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING, trade_allowed=True)
        self.info = self.enterContext(patch.object(mt5, "account_info", side_effect=[self.before, self.after]))
        self.send = self.enterContext(patch.object(mt5, "order_send"))

    def tearDown(self):
        self.send.assert_not_called()

    def test_thai_current_account_and_mid_scan_change(self):
        left = f"{self.old.login} - {SERVER}: บัญชีทดลอง - Hedge - [GOLD,M3]"
        right = f"{self.new.login} - {SERVER}: บัญชีจริง - Hedge - [GOLD,M3]"
        with patch("win32gui.GetWindowText") as title, \
                patch.object(picker, "navigator_logins", return_value=[self.old.login, self.new.login]), \
                patch.object(picker, "history_logins", return_value=[]):
            for text, account in [(left,self.old), (right,self.new)]:
                title.return_value = text
                result = picker.discover(self.state)
                self.assertEqual(result.identity, account.identity)
                self.assertEqual(result.rows[0].kind, account.account_type)
                self.assertNotIn(str(account.login), result.rows[0].label)
            title.side_effect = [left,right]
            with self.assertRaises(picker.AccountError):
                picker.discover(self.state)
        self.init.assert_not_called()
        self.login.assert_not_called()

    def test_only_matching_terminal_and_server_deduped_and_masked(self):
        self.enterContext(patch.dict(os.environ, APPDATA=str(self.root)))
        for key, path, server, login in [
            ("a", self.terminal.parent, SERVER, "3456789"),
            ("b", self.root, SERVER, "9999999"),
            ("c", self.terminal.parent, "Other", "8888888")]:
            home = self.root / "MetaQuotes" / "Terminal" / (key * 32)
            (home / "bases" / server / "trades" / login).mkdir(parents=True)
            (home / "origin.txt").write_text(str(path), encoding="utf-16")
        with patch("win32gui.GetWindowText", return_value=f"{self.old.login} - {SERVER}: Demo Account - Hedge - [GOLD,M3]"), \
                patch.object(picker, "navigator_logins", return_value=[self.new.login, self.old.login]):
            result = picker.discover(self.state)
        self.assertEqual(result.rows, (self.row, self.item, picker.Account(3456789, "", "ประวัติ MT5")))
        self.assertEqual(result.identity, self.old.identity)
        for row in result.rows:
            self.assertNotIn(str(row.login), row.label)
            self.assertNotIn(str(row.login), repr(row))
        self.init.assert_not_called()
        self.login.assert_not_called()

    def test_navigator_server_scoping(self):
        def node(name, *children):
            return Obj(text=lambda: name, children=lambda: children)
        accounts = node("Accounts", node(SERVER, node("1234567: sample"), node("invalid")),
                        node("Other", node("7654321: sample")))
        for roots in ([accounts], [node("MT5", accounts)]):
            self.assertEqual(list(picker.navigator_ids(roots)), [1234567])

    def test_refresh_with_closed_terminal_never_launches(self):
        self.windows.return_value = {}
        with patch.object(picker, "history_logins", return_value=[]):
            result = picker.discover(self.state)
        self.assertEqual(result.rows[0].source, "ตั้งค่าไว้")
        self.assertFalse(picker.can_switch(self.now, result, result.rows[0]))
        self.init.assert_not_called()

    def test_unbound_visible_account_is_read_only(self):
        with patch.object(picker,"configured_target",side_effect=ValueError), \
                patch("win32gui.GetWindowText",return_value=f"{self.old.login} - {SERVER}: Demo Account - Hedge - [GOLD,M3]"), \
                patch.object(picker,"navigator_logins",return_value=[self.old.login,self.new.login]), \
                patch.object(picker,"history_logins",return_value=[]):
            listing = picker.discover(self.state)
            self.assertEqual(listing.rows,(self.row,self.item))
            self.assertFalse(listing.bound)
            self.assertFalse(picker.can_switch(self.now,listing,self.item))
            self.windows.return_value = {self.terminal:42,self.root/"other":43}
            with self.assertRaises(picker.AccountError):
                picker.discover(self.state)
        self.init.assert_not_called()
        self.login.assert_not_called()

    def test_refresh_keeps_active_when_navigator_unavailable(self):
        title = f"{self.old.login} - {SERVER}: Demo Account - Hedge - [GOLD,M3]"
        with patch("win32gui.GetWindowText",return_value=title), \
                patch.object(picker,"navigator_logins",side_effect=PermissionError), \
                patch.object(picker,"history_logins",return_value=[self.new.login]):
            listing = picker.discover(self.state)
            self.assertEqual(listing.rows[0],self.row)
            self.assertFalse(listing.navigator_read)
            self.assertIn("Ctrl+N",listing.issue)
            self.assertEqual(listing.rows[1].source,"ประวัติ MT5")
        self.login.assert_not_called()

    def test_different_installation_or_server_does_not_authenticate(self):
        with patch("win32gui.GetWindowText",return_value="333 - Other: Demo Account - Hedge - [GOLD,M3]"), \
                patch.object(picker,"navigator_logins",return_value=[self.new.login]), \
                patch.object(picker,"history_logins",return_value=[]):
            listing = picker.discover(self.state)
            self.assertFalse(listing.identity)
            self.assertIn("เซิร์ฟเวอร์",listing.issue)
            self.windows.return_value = {self.root/"other":12}
            listing = picker.discover(self.state)
            self.assertIn("คนละตัว",listing.issue)
            self.assertFalse(listing.identity)
        self.init.assert_not_called()

    def test_unreadable_history_does_not_hide_active_or_navigator(self):
        with patch("win32gui.GetWindowText",return_value=f"{self.old.login} - {SERVER}: Demo Account - Hedge - [GOLD,M3]"), \
                patch.object(picker,"navigator_logins",return_value=[self.old.login,self.new.login]), \
                patch.object(picker,"history_logins",side_effect=PermissionError):
            listing = picker.discover(self.state)
            self.assertTrue(listing.navigator_read)
            self.assertEqual(listing.rows, (self.row, self.item))

    def test_account_changes_while_scanning_discard_results(self):
        with patch("win32gui.GetWindowText",side_effect=[
                f"{n} - {SERVER}: Demo Account - Hedge - [GOLD,M3]" for n in (123456,123457)]), \
                patch.object(picker,"navigator_logins",return_value=[123456]), \
                patch.object(picker,"history_logins",return_value=[]):
            with self.assertRaises(picker.AccountError):
                picker.discover(self.state)
        self.login.assert_not_called()

    def test_management_permissions_are_checked_only_on_same_idle_account(self):
        with patch("first_run.inspect_connected_account",return_value=self.old) as inspect:
            self.assertTrue(picker.check_management(self.state,self.old.identity))
            inspect.assert_called_once_with(self.terminal,demo_only=False,require_management=True)
            self.status.return_value = replace(self.now,health="record-only")
            self.assertFalse(picker.check_management(self.state,self.old.identity))
            self.assertEqual(inspect.call_count,1)
            self.login.assert_not_called()

    def switch(self):
        return picker.switch_account(self.state, self.listing, self.item)

    def test_login_once_without_password_and_verify_account(self):
        self.assertIn("บัญชีเงินจริง", self.switch())
        self.login.assert_called_once_with(self.new.login, server=SERVER, timeout=12000)
        self.screen.assert_called_once_with(self.new)
        self.shutdown.assert_called_once()
        self.assertFalse((self.root / "trade-target.json").exists())

    def test_block_active_receiver_changed_window_and_wrong_account(self):
        for state in (replace(self.now, mode="running"), replace(self.now, stop_set=False),
                      replace(self.now, health="record-only"), replace(self.now, mode="review"),
                      replace(self.now, terminal=TerminalStatus(identity="changed"))):
            self.status.return_value = state
            with self.assertRaises(picker.AccountError):
                self.switch()
        self.status.return_value = self.now
        self.windows.return_value = {self.terminal: 99}
        with self.assertRaises(picker.AccountError):
            self.switch()
        self.init.assert_not_called()
        self.assertFalse(picker.can_switch(self.now, self.listing, self.row))
        self.assertFalse(picker.can_switch(self.now, self.listing, replace(self.item, login=9999999)))
        self.login.assert_not_called()

    def test_recheck_before_login_and_release_session(self):
        self.status.side_effect = [self.now, replace(self.now, mode="starting")]
        with self.assertRaises(picker.AccountError):
            self.switch()
        self.login.assert_not_called()
        self.shutdown.assert_called_once()

    def test_login_rejected_no_retry_or_password_request(self):
        self.login.return_value = False
        with self.assertRaisesRegex(picker.AccountError, "เข้าสู่ระบบใน MT5"):
            self.switch()
        self.login.assert_called_once()
        self.shutdown.assert_called_once()

    def test_wrong_destination_never_reports_success(self):
        self.info.side_effect = None
        self.info.return_value = self.before
        with self.assertRaisesRegex(picker.AccountError, "ยืนยันบัญชีปลายทาง"):
            self.switch()
        self.login.assert_called_once()
        self.shutdown.assert_called_once()

    def test_mismatched_terminal_api_before_login(self):
        self.info.side_effect = [self.after]
        with self.assertRaises(picker.AccountError):
            self.switch()
        self.login.assert_not_called()
