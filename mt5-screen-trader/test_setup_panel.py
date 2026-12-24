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
        panel = Obj(pending=None, parent=Obj(s=self.s,last_read=5,next_state=12), status=Obj(set=lambda text: None))
        setup.SetupPanel.start(panel,"account")
        self.assertEqual((panel.check_after,panel.parent.next_state), (5,0))
        self.run.assert_not_called()

    def test_switch_requires_explicit_confirmation_and_unchanged_source(self):
        self.s.terminal.account = "บัญชีทดลอง ••••1111"
        panel = Obj(pending=None, parent=Obj(s=self.s, pool=Mock(), management=Mock(), fallback=Mock()),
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
            panel.parent.fallback.set.assert_called_once_with(False)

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

    def test_signed_update_preserves_pending_review_and_checks_current_state(self):
        release = setup.update_kit.Update("99.0.0", "Windows", None, None)
        install = self.enterContext(patch.object(setup.windows_update, "install"))
        legacy = self.enterContext(patch.object(setup, "download"))
        pending = {"management_review": {"label": "pending"}}
        for mode, details in (("review", {}), ("stopped", pending), ("review", pending)):
            self.s.mode, self.s.details = mode, details.copy()
            self.assertIs(setup.task("download", "", release), True)
            install.assert_called_once_with(release, self.root)
            install.reset_mock()
            self.assertEqual((self.s.mode, self.s.details), (mode, details))
            setup.task("download", "", Obj(version="99.0.0"))
        legacy.assert_not_called()
        for mode, health, stop in (("running", "offline", True), ("unknown", "offline", True),
                                   ("review", "offline", False), ("review", "record-only", True),
                                   ("stopped", "offline", False), ("review", "live", True)):
            self.s.mode, self.s.health, self.s.stop_set = mode, health, stop
            self.assertIsNot(setup.task("download", "", release), True)
        install.assert_not_called()
        self.run.assert_not_called()

    def test_review_update_rechecks_after_confirmation(self):
        self.s.mode = "review"
        parent = Obj(s=self.s, release=setup.update_kit.Update("99.0.0", "Windows", None, None), pool=Mock())
        panel = Obj(pending=None, parent=parent, status=Mock(), window=Mock(), test_id="", test_since=0)
        def change(*args, **kwargs):
            self.s.health = "record-only"
            return True
        with patch.object(setup.messagebox, "askokcancel", side_effect=change) as confirm:
            setup.SetupPanel.start(panel, "download")
            self.assertIn("รอตรวจ", confirm.call_args.args[1])
            parent.pool.submit.assert_not_called()

    def test_copy_stream_urls_requires_verified_base(self):
        self.s.health = "record-only"
        key = "k" * 43
        base = "https://sample.invalid/tv/" + key
        (self.root/"route.key").write_text(key)
        (self.root/"webhook-url.txt").write_text(base)
        with patch.object(setup, "check_tunnel", return_value="ready") as check:
            for action, suffix in (("url",""), ("url_v2","/v2"), ("url_v3","/v3")):
                self.assertEqual(self.task(action), ("clipboard", base + suffix))
            check.return_value = "offline"
            self.assertNotIsInstance(self.task("url_v2"), tuple)
            self.assertEqual((self.root/"webhook-url.txt").read_text(), base)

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
            self.assertNotIn("รับ TEST รอบนี้แล้ว",self.task("test"))
            self.s.terminal.identity = "a"*64
            for name in ("webhook-url.txt", "route.key"):
                (self.root/name).write_text("original")
            proof = setup.test_proof(self.root, self.s.terminal.identity)
            with patch.object(setup,"check_tunnel",return_value="ready"):
                check = lambda: setup.task("test","tv-test-999",None,expected=proof.identity)
                self.assertIn("รับ TEST รอบนี้แล้ว",check())
                from guided_setup import SetupGuide
                from setup_history import Progress, windows_receipt
                history = Progress(self.root, self.s.terminal.identity)
                guide = Obj(state=self.root, history=history, p=Obj(probe_scope=proof.identity, test_id="tv-test-999"))
                self.assertTrue(SetupGuide.verified(guide))
                self.assertTrue(windows_receipt(self.root, history))
                (self.root/"route.key").write_text("changed")
                self.assertNotIn("รับ TEST รอบนี้แล้ว",check())
                self.assertFalse(SetupGuide.verified(guide))
                self.assertFalse(windows_receipt(self.root, history))

    def test_fallback_opt_in_bound_to_one_demo_start(self):
        with patch("panel_state.subprocess.run", return_value=Obj(returncode=0)) as run, \
                patch.dict("os.environ", NONG_ZUUS_FALLBACK="old"):
            for action, flag, real, expected in (("Start",True,False,"demo"), ("Start",False,False,None),
                                                 ("Start",True,True,None), ("Stop",True,False,None)):
                self.s.terminal.real = real
                run_control(action, self.s, fallback=flag)
                self.assertEqual(run.call_args.kwargs["env"].get("NONG_ZUUS_FALLBACK"), expected)

    def test_management_opt_in_not_inherited(self):
        with patch("panel_state.subprocess.run",return_value=Obj(returncode=0)) as run:
            for action,flag,expected in (("Start",True,"1"),("Stop",True,"0"),("Start",False,"0")):
                run_control(action,self.s,manage=flag)
                self.assertEqual(run.call_args.kwargs["env"]["NONG_ZUUS_MANAGE"],expected)


class GuidedTests(unittest.TestCase):
    def setUp(self):
        import self_service as svc
        self.svc = svc
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "receiver"
        self.root.mkdir()
        self.id = "d" * 64
        self.s = Obj(mode="stopped", stop_set=True, health="offline", configured=True,
                     terminal=Obj(real=False, identity=self.id, issue=""))
        self.enterContext(patch.object(svc, "inspect_state", return_value=self.s))
        self.emit = Mock()
        self.stream = self.enterContext(patch.object(svc, "stream"))

    def test_history_is_account_scoped_and_rehearsals_persist(self):
        h = self.svc.Progress(self.root, self.id)
        self.assertTrue(h.save((*self.svc.FORMS, "system", "test", "secret")))
        self.assertTrue(self.svc.Progress(self.root, self.id).rehearsed())
        self.assertFalse(self.svc.Progress(self.root, "b"*64).rehearsed())
        self.assertNotIn("secret", h.path.read_text())
        with patch.object(self.svc.time, "time", return_value=h.times["BUY"]+86401):
            self.assertTrue(h.rehearsed())
        h.save(clear=("SELL",))
        self.assertFalse(self.svc.Progress(self.root, self.id).rehearsed())
        h.path.write_text("[]")
        self.assertFalse(self.svc.Progress(self.root, self.id).rehearsed())

    def test_legacy_windows_history_is_bound_to_account_and_unchanged_files(self):
        import os
        from setup_history import Progress, windows_receipt
        key = "k"*43
        for name, value in (("webhook-url.txt","https://test.invalid/tv/"+key), ("route.key",key)):
            path = self.root/name
            path.write_text(value)
            os.utime(path, (1000000000,1000000000))
        old = self.root.parent/"setup-history"/"2.0.3"
        old.mkdir(parents=True)
        (old/(self.id+".json")).write_text('{"test":1000000001}')
        h = Progress(self.root,self.id)
        self.assertEqual(windows_receipt(self.root,h), 1000000001)
        self.assertFalse(windows_receipt(self.root,Progress(self.root,"c"*64)))
        (self.root/"route.key").write_text("new")
        self.assertFalse(windows_receipt(self.root,h))

    def test_windows_start_checks_live_state_and_preserves_old_results(self):
        from setup_history import test_proof
        self.s.details, self.s.session, self.s.stop_token = {}, "session", "original"
        for name in ("webhook-url.txt", "route.key"):
            (self.root/name).write_text("original")
        self.svc.Progress(self.root, self.id).save(self.svc.FORMS)
        test_proof(self.root, self.id).save(("test",))
        def check():
            return self.svc.windows_prestart(self.root, self.s)
        with patch.object(self.svc, "packages_ok", return_value=True), \
                patch.object(self.svc, "clock_status", return_value=(1,"ok")) as clock, \
                patch.object(self.svc, "terminal_checks", return_value=(True,False,False)) as read:
            self.assertFalse(check())
            read.assert_called_once()
            read.return_value = False, False, False
            self.assertIn("GOLD",check())
            read.return_value = True, False, False
            clock.return_value = (2,"bad")
            self.assertIn("เวลา",check())
            clock.return_value = (1,"ok")
            interrupted = Obj(**vars(self.s))
            interrupted.stop_token = "user stopped"
            with patch.object(self.svc,"inspect_state",side_effect=[self.s, interrupted]):
                self.assertIn("เปลี่ยน",check())
            self.s.details["management_review"] = True
            self.assertIn("เปลี่ยน",check())
            self.s.details.clear()
            (self.root/"route.key").write_text("new")
            self.assertIn("TEST",check())

    def test_diagnostics_without_terminal_does_not_connect_and_report_has_no_secrets(self):
        s = self.s
        s.terminal.issue = "https://example.com/private"
        with patch.object(self.svc, "clock_status", return_value=(1, "")), \
                patch.object(self.svc, "terminal_checks") as attach, patch.object(self.svc, "check_tunnel") as tunnel:
            rows = self.svc.diagnostics(self.root, self.id, "tv-test-123", 1)
        attach.assert_not_called()
        tunnel.assert_not_called()
        report = self.svc.safe_report(rows, 1, self.svc.Progress(self.root, self.id))
        self.assertIn("MT5 • ต้องแก้", report)
        for private in ("private", "tv-test-123", self.id, str(self.root)):
            self.assertNotIn(private, report)

    def test_live_tick_hedging_and_flat_checks(self):
        from demo_target import DemoTarget
        from contextlib import nullcontext
        import MetaTrader5 as api
        target = DemoTarget(1, self.root/"terminal64.exe")
        self.s.terminal.identity = target.identity
        for name, value in (("configured_target", target), ("terminal_windows", {target.terminal: 123}),
                            ("worker_lock", nullcontext())):
            self.enterContext(patch.object(self.svc, name, return_value=value))
        account = Obj(login=1, server=target.server, trade_mode=api.ACCOUNT_TRADE_MODE_DEMO,
                      margin_mode=api.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING, trade_allowed=True, trade_expert=True)
        info = Obj(path=str(self.root), connected=True, trade_allowed=True, tradeapi_disabled=True)
        for name, value in (("initialize", True), ("shutdown", None), ("account_info", account),
                            ("terminal_info", info), ("positions_get", ()), ("orders_get", ())):
            self.enterContext(patch.object(api, name, return_value=value))
        with patch.object(api, "symbol_info_tick") as tick, patch.object(self.svc.time, "sleep"), \
                patch.object(api, "order_send") as send:
            tick.side_effect = [Obj(time_msc=1), Obj(time_msc=2, bid=100, ask=101)]
            self.assertEqual(self.svc.terminal_checks(self.root, self.s), (True,True,False))
            tick.side_effect = None
            tick.return_value = Obj(time_msc=2, bid=100, ask=101)
            self.assertEqual(self.svc.terminal_checks(self.root, self.s), (False,True,False))
            account.login = 2
            with self.assertRaises(ValueError):
                self.svc.terminal_checks(self.root, self.s)
            send.assert_not_called()

    def test_empty_or_partial_success_never_reports_four(self):
        f = self.svc.FORMS
        self.stream.return_value = ["checking BUY", "passed BUY lots previewed, no new orders or deals",
                                    "checking SELL", "positions/orders open or unavailable", 1]
        done, reason = self.svc.rehearse(self.root,self.id,f,self.emit)
        self.assertEqual(done, ("BUY",))
        self.assertIn("ทุกสัญลักษณ์",reason)
        self.stream.return_value = [0]
        self.assertTrue(self.svc.rehearse(self.root,self.id,f,self.emit)[1])

    def test_rehearsal_all_or_individual(self):
        for selected in (self.svc.FORMS, *((name,) for name in self.svc.FORMS)):
            self.stream.return_value = [line for name in selected for line in
                ("checking "+name, "passed "+name+" lots previewed, no new orders or deals")] + [0]
            self.assertEqual(self.svc.rehearse(self.root,self.id,selected,self.emit), (selected,""))
        self.s.terminal.real = True
        with self.assertRaises(ValueError):
            self.svc.rehearse(self.root,self.id,self.svc.FORMS,self.emit)

    def test_demo_requires_probe_pin_and_all_four(self):
        self.s.health = "record-only"
        self.enterContext(patch.object(self.svc, "configured_target", return_value=Obj(identity=self.id)))
        self.enterContext(patch.object(self.svc, "check_tunnel", return_value="ready"))
        latest = self.enterContext(patch.object(self.svc, "latest_test", return_value=("today", "old")))
        def run():
            return self.svc.demo_once(self.root,self.id,"tv-test-123",1,self.emit)
        with self.assertRaises(ValueError):
            run()
        self.svc.Progress(self.root,self.id).save(self.svc.FORMS)
        with self.assertRaises(ValueError):
            run()
        latest.return_value = ("today", "tv-test-123")
        self.s.terminal.real = True
        with self.assertRaises(ValueError):
            run()
        self.stream.assert_not_called()
        self.s.terminal.real = False
        from planb_order_once import alert_text
        from decimal import Decimal
        text = alert_text("b"*32,"BUY",Decimal(3000),Decimal(3001),Decimal("0.01"))
        proof = "PASS 1/1: BUY 0.01 closed, positions=0 orders=0"
        self.stream.return_value = [*text.splitlines(),proof,0]
        self.assertFalse(run())
        self.stream.return_value = [1]
        with self.assertRaises(self.svc.DemoNotReady):
            run()
        self.stream.return_value = [*text.splitlines(),"COUNTDOWN 123 15","CLOSED 123",proof,0]
        self.assertTrue(run())
        self.emit.assert_any_call("message",text)
        self.assertEqual(self.stream.call_args.args[1][0], "--demo-once")


class DemoCloseTests(unittest.TestCase):
    def setUp(self):
        import windows_demo as wd
        from signals import Signal
        self.wd = wd
        self.signal = Signal("planb@"+"f"*32, "GOLD", "BUY", 1, "0.01", "2999", "3001", "3000")
        self.row = Obj(ticket=15, identifier=21, symbol="GOLD", comment=self.signal.tag,
                       type=wd.mt5.POSITION_TYPE_BUY, volume=0.01)
        self.broker = Mock()
        self.broker.account.return_value.trade_mode = wd.mt5.ACCOUNT_TRADE_MODE_DEMO
        self.enterContext(patch.object(wd, "local_target", return_value=Obj(account_type="demo",server=wd.SERVER,symbol="GOLD")))
        self.positions = self.enterContext(patch.object(wd.mt5, "positions_get", return_value=(self.row,)))
        self.enterContext(patch.object(wd.mt5, "orders_get", return_value=()))
        self.clock = self.enterContext(patch.object(wd.time,"monotonic",return_value=1))
        self.close_one = wd.close_one
        self.send = self.enterContext(patch.object(wd, "close_one"))
        self.enterContext(patch("builtins.print"))
        import secrets
        name = "Local\\NongZuus.Close."+secrets.token_hex(16)
        self.handle = wd.win32event.CreateEvent(None, True, False, name)
        self.guided = wd.GuidedClose(name)

    def tick(self):
        return self.guided.tick(self.broker, self.signal, self.row, lambda:False)

    def test_waits_exactly_15_seconds_and_never_retries(self):
        self.assertFalse(self.tick())
        self.clock.return_value = 15.99
        self.assertFalse(self.tick())
        self.clock.return_value = 16
        self.assertTrue(self.tick())
        self.wd.win32event.SetEvent(self.handle)
        self.assertFalse(self.tick())
        self.send.assert_called_once()

    def test_manual_early_close_and_timeout_are_one_action(self):
        self.tick()
        self.wd.win32event.SetEvent(self.handle)
        self.assertTrue(self.tick())
        self.clock.return_value = 20
        self.assertFalse(self.tick())
        self.send.assert_called_once()

    def test_manual_order_extra_position_wrong_volume_and_real_block_close(self):
        self.tick()
        self.clock.return_value = 20
        for rows in ((self.row,self.row), (), None):
            self.positions.return_value = rows
            with self.assertRaises(ValueError):
                self.tick()
        self.positions.return_value = (self.row,)
        for key, value in (("volume",.02), ("comment","manual"), ("symbol","EURUSD"), ("type",1)):
            with patch.object(self.row,key,value), self.assertRaises(ValueError):
                self.tick()
        self.broker.account.return_value.trade_mode = self.wd.mt5.ACCOUNT_TRADE_MODE_REAL
        with self.assertRaises(ValueError):
            self.tick()
        self.send.assert_not_called()

    def test_close_caption_exact_trade_only(self):
        self.assertTrue(self.wd.matches_close("Close #15 buy 0.01 GOLD by Market",15))
        for caption in ("Close #151 buy 0.01 GOLD by Market", "Close #15 sell 0.01 GOLD by Market",
                        "Close #15 buy 0.02 GOLD by Market", "Buy by Market", "Close #15 buy 0.01 GOLDx by Market"):
            self.assertFalse(self.wd.matches_close(caption,15))


    def test_matching_ticket_only_clicks_once(self):
        wd = self.wd
        view = Obj(handle=5, get_item=Mock(return_value=Obj(rectangle=lambda:Obj(left=0,right=80,top=20,bottom=44))))
        form = Mock()
        form.dialogs.side_effect = [[], [101]]
        with patch.object(wd,"OrderForm",return_value=form), patch.object(wd,"trade_table",return_value=view), \
                patch.object(wd,"close_button",side_effect=[20,20]), patch.object(wd,"gui") as gui:
            gui.GetClientRect.return_value = (0,0,400,100)
            gui.GetWindowText.return_value = "Position: #15 buy 0.01 GOLD"
            self.close_one(self.broker,self.signal,self.row,lambda:False)
            gui.SendMessageTimeout.assert_called_once_with(20,wd.wc.BM_CLICK,0,0,wd.wc.SMTO_ABORTIFHUNG,1500)

    def test_close_button_changed_before_dispatch(self):
        wd = self.wd
        view = Obj(handle=5, get_item=Mock(return_value=Obj(rectangle=lambda:Obj(left=0,right=80,top=20,bottom=44))))
        form = Mock()
        form.dialogs.side_effect = [[], [101]]
        with patch.object(wd,"OrderForm",return_value=form), patch.object(wd,"trade_table",return_value=view), \
                patch.object(wd,"close_button",side_effect=[20,21]), patch.object(wd,"gui") as gui:
            gui.GetClientRect.return_value = (0,0,400,100)
            gui.GetWindowText.return_value = "Position: #15 buy 0.01 GOLD"
            with self.assertRaises(ValueError):
                self.close_one(self.broker,self.signal,self.row,lambda:False)
            gui.SendMessageTimeout.assert_not_called()

    def test_demo_closed_by_broker_before_timeout(self):
        import agent_demo
        api = self.wd.mt5
        entries = (Obj(ticket=12,order=10,comment=self.signal.tag,volume=.01,entry=api.DEAL_ENTRY_IN),
                   Obj(ticket=14,order=13,volume=.01,entry=api.DEAL_ENTRY_OUT,price=3000))
        self.positions.side_effect = [(self.row,), (self.row,), ()]
        with patch.object(api,"history_deals_get",return_value=entries), patch.object(agent_demo.time,"sleep"):
            agent_demo.verify_exit(self.broker,self.signal,"order=10 deal=12 position=21 lots=0.01",
                                   lambda:False,guided=self.guided)
        self.send.assert_not_called()

    def test_offline_webhook_to_demo_round_and_exit_proof(self):
        """Real parser, WSGI receiver, SQLite claim, worker and countdown with simulated broker."""
        from datetime import datetime, timezone
        from contextlib import nullcontext
        import io
        import time
        import agent_demo as agent
        import planb_order_once as one
        import mt5_screen as screen
        import receiver
        from demo_target import DemoTarget
        from signals import Journal
        from self_service import BUY_MESSAGE
        sandbox = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (sandbox/"mt5-worker.stop").touch()
        target = DemoTarget(123,sandbox/"terminal64.exe")
        self.enterContext(patch.dict("os.environ", NONG_ZUUS_MAC="0"))
        for module in (agent, one):
            self.enterContext(patch.object(module,"STATE",sandbox))
            self.enterContext(patch.object(module,"prevent_idle_sleep",side_effect=nullcontext))
            self.enterContext(patch.object(module,"use_desktop_target",return_value=target))
        self.enterContext(patch.object(one,"TradingClock"))
        self.enterContext(patch.object(self.guided,"ready"))
        self.enterContext(patch.object(agent,"DemoTerminal",return_value=self.broker))
        self.enterContext(patch.object(screen,"DemoTerminal",return_value=self.broker))
        self.enterContext(patch.object(screen.mt5,"shutdown"))
        self.enterContext(patch.object(screen.mt5,"symbol_info",return_value=Obj(trade_tick_size=.01)))
        self.enterContext(patch.object(one,"build_opener")).return_value.open.return_value.__enter__.return_value = \
            io.BytesIO(b'{"service":"mt5-demo-receiver","result":"online","mode":"record-only","planb_order_test":1}')
        form = self.enterContext(patch.object(screen,"OrderForm")).return_value
        tick = Obj(bid=3000.0,ask=3000.1)
        self.broker.quote.return_value = tick
        self.broker.validate.return_value = tick,.01
        self.broker.confirm.return_value = "order=10 deal=12 position=21 lots=0.01"
        self.positions.return_value = ()
        api = screen.mt5
        history = self.enterContext(patch.object(api,"history_deals_get"))
        def submit(signal, before_dispatch):
            before_dispatch()
            self.row.comment = signal.tag
            self.positions.return_value = (self.row,)
            history.return_value = (
                Obj(ticket=12,order=10,comment=signal.tag,volume=.01,entry=api.DEAL_ENTRY_IN),
                Obj(ticket=14,order=13,volume=.01,entry=api.DEAL_ENTRY_OUT,price=3000))
        form.click.side_effect = submit
        def close(*args):
            self.positions.return_value = ()
            return Mock()
        self.send.side_effect = close
        def sleep(seconds):
            self.clock.return_value += seconds
        self.enterContext(patch.object(time,"sleep",side_effect=sleep))
        app = receiver.application(sandbox)
        def post(message,media):
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            body = message.replace("{{ticker}}","XAUUSD").replace("{{timenow}}",stamp).replace("{{close}}","3000").encode()
            env = {"PATH_INFO":receiver.route(sandbox),"REMOTE_ADDR":min(receiver.SENDERS),
                   "wsgi.url_scheme":"https","REQUEST_METHOD":"POST","CONTENT_TYPE":media,
                   "CONTENT_LENGTH":str(len(body)),"wsgi.input":io.BytesIO(body)}
            codes = []
            response = b"".join(app(env,lambda code,h:codes.append(code)))
            self.assertEqual(codes,["200 OK"],response)
        probe = "tv-test-000000000000000001"
        post(setup.probe_text(probe),"application/json")
        self.assertEqual(setup.latest_test(sandbox/"alerts.sqlite3",probe,0)[1],probe)
        messages = []
        def output(*args,**kwargs):
            line = " ".join(map(str,args))
            messages.append(line)
            if line.startswith("BUY SIGNAL:"):
                self.assertRegex(line,BUY_MESSAGE)
                post(line,"text/plain")
                post(line,"text/plain")
        with patch("builtins.print",side_effect=output):
            agent.run(probe,expected_identity=target.identity,guided=self.guided)
        form.click.assert_called_once()
        self.send.assert_called_once()
        self.assertIn("COUNTDOWN 15 15",messages)
        self.assertIn("COUNTDOWN 15 0",messages)
        self.assertTrue(messages[-1].startswith("PASS 1/1"))
        self.assertEqual(Journal(sandbox/"alerts.sqlite3").recent()[0]["status"],"filled")
        with self.assertRaisesRegex(ValueError,"already used"):
            agent.run(probe,expected_identity=target.identity,guided=self.guided)
