"""Setup actions isolated from MT5, the owner's profile and network."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import Mock, patch

import setup_panel as setup
from mt5_accounts import Account, AccountList
from panel_state import run_control


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(setup,"STATE",self.root))
        self.s = Obj(mode="stopped", stop_set=True, health="offline", stop_token="none", details={},
                     terminal=Obj(real=False, identity="demo", issue=""))
        self.enterContext(patch.object(setup,"inspect_state",return_value=self.s))
        self.run = self.enterContext(patch.object(setup,"run_script"))

    def task(self,key):
        return setup.task(key,"tv-test-999",None)

    def test_first_setup_and_existing_profile_have_distinct_buttons(self):
        self.s.rows = {"บัญชีที่ตั้งไว้": (0, "ยังไม่ผูกเดโม")}
        self.assertEqual(setup.account_controls(self.s)[2], "setup")
        self.s.rows["บัญชีที่ตั้งไว้"] = (1, "ตั้งค่าแล้ว")
        for real in (False, True):
            self.s.terminal.real = real
            controls = setup.account_controls(self.s)
            self.assertEqual(controls[1:], ("ตรวจสอบบัญชี MT5","account","เปิด MT5","open_mt5"))

    def test_check_account_requests_only_a_panel_refresh(self):
        panel = Obj(pending=None, parent=Obj(last_read=5,next_state=12), status=Obj(set=lambda text: None))
        setup.SetupPanel.start(panel,"account")
        self.assertEqual((panel.check_after,panel.parent.next_state), (5,0))
        self.run.assert_not_called()

    def test_switch_requires_explicit_confirmation_and_unchanged_source(self):
        self.s.terminal.account = "บัญชีทดลอง ••••1111"
        panel = Obj(pending=None, parent=Obj(s=self.s, pool=Mock(), management=Mock()),
                    status=Mock(), window=Mock())
        item = Account(12222, "", "Navigator")
        listing = AccountList(Path("terminal64.exe"), 100, "demo", (item,))
        picker = Obj(panel=panel, selected=lambda: item, listing=listing, loading=None, buttons=Mock())
        with patch.object(setup.messagebox, "askokcancel", return_value=False) as confirm:
            setup.AccountPicker.confirm(picker)
            confirm.assert_called_once()
            panel.parent.pool.submit.assert_not_called()
            confirm.return_value = True
            def changed(*args, **kwargs):
                self.s.terminal.identity = "changed"
                return True
            confirm.side_effect = changed
            setup.AccountPicker.confirm(picker)
            panel.parent.pool.submit.assert_not_called()
            self.s.terminal.identity = "demo"
            confirm.side_effect = None
            setup.AccountPicker.confirm(picker)
            panel.parent.pool.submit.assert_called_once_with(setup.switch_account, self.root, listing, item)
            panel.parent.management.set.assert_called_once_with(False)

    def test_ambiguous_suffix_blocks_switch(self):
        panel = Obj(pending=None, parent=Obj(s=self.s, pool=Mock()), status=Mock())
        rows = (Account(10001, "", "Navigator"), Account(20001, "", "Navigator"))
        listing = AccountList(Path("terminal64.exe"), 100, "demo", rows)
        picker = Obj(panel=panel, selected=lambda: rows[0], listing=listing, loading=None)
        setup.AccountPicker.confirm(picker)
        panel.parent.pool.submit.assert_not_called()
        self.assertIn("ซ้ำ", panel.status.set.call_args.args[0])

    def test_preview_no_live_and_no_start(self):
        self.s.terminal.real = True
        self.task("preview")
        self.run.assert_not_called()
        self.s.terminal.real = False
        self.task("preview")
        self.run.assert_called_once_with("preview_orders.py","--kind","all")

    def test_running_or_unconfirmed_stop_blocks_setup(self):
        self.s.mode = "running"
        for key in ("receive","preview","account","ngrok"):
            self.task(key)
        self.s.mode, self.s.stop_set = "stopped",False
        self.task("receive")
        self.run.assert_not_called()

    def test_receiver_preserves_existing_url(self):
        self.task("receive")
        self.run.assert_called_once_with("start-receiver.ps1","-RecordOnly")
        (self.root/"webhook-url.txt").touch()
        self.task("receive")
        self.run.assert_called_with("start-receiver.ps1","-RecordOnly","-ExistingWebhook")

    def test_reopening_receiver_rotates_probe_id(self):
        panel = object.__new__(setup.SetupPanel)
        panel.pending, panel.status = None, Mock()
        panel.parent = Obj(s=self.s, pool=Mock(), release=None)
        panel.start("receive")
        first = panel.test_id
        panel.pending = None
        panel.start("receive")
        self.assertNotEqual(first,panel.test_id)
        self.assertEqual(panel.parent.pool.submit.call_args.args[-1],panel.test_since)

    def test_probe_cannot_count_previous_test(self):
        self.s.health = "record-only"
        obj = json.loads(setup.probe_text("tv-test-999"))
        self.assertEqual(obj["event"],"TEST")
        self.assertEqual(obj["signal_id"],"tv-test-999")
        self.assertEqual(obj["sent_at"],"{{timenow}}")
        with patch.object(setup,"latest_test",return_value=("today","tv-test-998-123")) as latest:
            self.assertIn("ยังไม่พบ",self.task("test"))
            latest.return_value = ("today","tv-test-999-123")
            self.assertIn("ยังไม่พบ",self.task("test"))
            latest.return_value = ("today","tv-test-999")
            self.assertIn("รับ TEST",self.task("test"))

    def test_management_opt_in_not_inherited(self):
        with patch("panel_state.subprocess.run",return_value=Obj(returncode=0)) as run:
            for action,flag,expected in (("Start",True,"1"),("Stop",True,"0"),("Start",False,"0")):
                run_control(action,self.s,manage=flag)
                self.assertEqual(run.call_args.kwargs["env"]["NONG_ZUUS_MANAGE"],expected)
