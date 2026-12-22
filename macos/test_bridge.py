from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace

import bridge
from bridge import Bridge


class SessionTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.multiple(bridge, STATE=directory, STOP=directory / "stop",
                                         SESSION=directory / "session", URL=directory / "url"))
        bridge.STOP.touch()
        self.b = object.__new__(Bridge)
        self.b.worker = self.b.demo = None
        self.enterContext(patch("bridge.setup.prestart"))
        self.b.closed = bridge.threading.Event()
        self.b.check_required = False
        self.check = self.enterContext(patch("bridge.check_account", return_value=True))
        self.b.clock = (1, "verified")
        self.b.serving = Mock()
        self.b.address = "https://test.invalid"
        self.b.approval = self.b.challenge = ""
        self.enterContext(patch("bridge.receiver.receiver_public_url", return_value=self.b.address))
        self.enterContext(patch("bridge.receiver.route", return_value="/tv/test"))
        self.launch = self.enterContext(patch("bridge.mt5_worker.run_desktop"))
        self.enterContext(patch.dict("os.environ"))

    def test_never_save_new_route_at_start_or_replace_existing_url(self):
        with self.assertRaises(ValueError):
            self.b.link(self.b.address, False)
        self.b.link(self.b.address, True)
        bridge.URL.write_text("old")
        with self.assertRaises(ValueError):
            self.b.link(self.b.address, True)
        self.assertEqual(bridge.URL.read_text(), "old")
        self.launch.assert_not_called()

    def test_wrong_account_and_unverified_clock_block_start(self):
        self.b.link(self.b.address, True)
        terminal = SimpleNamespace(identity="demo", issue="")
        status = SimpleNamespace(details={}, health="record-only", configured=True, terminal=terminal)
        with patch("bridge.bot_status.inspect_state", return_value=status):
            with self.assertRaises(ValueError):
                self.b.start("other")
            self.b.clock = None
            with self.assertRaises(ValueError):
                self.b.start("demo")
            self.launch.assert_not_called()
            self.b.clock = (1, "verified")
            self.b.start("demo")
            self.b.worker.join(3)
            self.assertTrue(bridge.STOP.is_file())
            self.launch.assert_called_once()
            self.assertIs(self.launch.call_args.kwargs["manage"], False)

    def test_demo_only_market_fallback_flag(self):
        self.b.link(self.b.address, True)
        terminal = SimpleNamespace(identity="demo", issue="", real=True)
        status = SimpleNamespace(details={}, health="record-only", configured=True, terminal=terminal)
        with patch("bridge.bot_status.inspect_state", return_value=status):
            with self.assertRaises(ValueError):
                self.b.handle(dict(action="start", identity="demo", fallback=True))
            terminal.real = False
            with self.assertRaises(ValueError):
                self.b.handle(dict(action="start", identity="demo", fallback="1"))
            self.launch.assert_not_called()
            self.b.handle(dict(action="start", identity="demo", fallback=True))
            self.b.worker.join(3)
            self.assertIs(self.launch.call_args.kwargs["fallback"], True)

    def test_explicit_api_check_and_flag(self):
        self.b.link(self.b.address, True)
        terminal = SimpleNamespace(identity="demo", issue="")
        status = SimpleNamespace(details={}, health="record-only", configured=True, terminal=terminal)
        with patch("bridge.bot_status.inspect_state", return_value=status), patch("bridge.check_account") as check:
            check.return_value = False
            for flag in ("1", 1, None, True):
                with self.assertRaises(ValueError):
                    self.b.handle(dict(action="start", identity="demo", manage=flag))
            self.launch.assert_not_called()
            check.return_value = True
            self.b.handle(dict(action="start", identity="demo", manage=True))
            self.b.worker.join(3)
            check.assert_called_with("demo")
            self.assertIs(self.launch.call_args.kwargs["manage"], True)

    def test_stale_or_canceled_live_prompt_cannot_be_reused(self):
        stop = Mock()
        stop.exists.return_value = False
        b = self.b
        def reply():
            b.handle(dict(action="approve", challenge=b.challenge))
        with patch("bridge.time.sleep"):
            self.assertTrue(b.confirm(None, stop, reply))
            self.assertFalse(b.approval or b.challenge)
            with self.assertRaises(ValueError):
                b.handle(dict(action="approve", challenge="old"))
            stop.exists.return_value = True
            self.assertFalse(b.confirm(None, stop, reply))

    def test_switch_requires_fresh_account_check_before_start(self):
        self.b.link(self.b.address, True)
        self.b.check_required = True
        status = SimpleNamespace(health="record-only", configured=True, details={},
                                 terminal=SimpleNamespace(identity="new", issue=""))
        with patch("bridge.bot_status.inspect_state", return_value=status), self.assertRaises(ValueError):
            self.b.start("new")
        self.launch.assert_not_called()
        self.b.serving = None
        self.check.return_value = False
        self.assertFalse(self.b.handle(dict(action="account", identity="new")))
        self.assertFalse(self.b.check_required)
        self.check.assert_called_once_with("new")

    def test_reject_rebinding_existing_demo(self):
        with patch("first_run_ui.terminal_windows",return_value={"terminal":1}), \
                patch("bridge.first_run.needs_setup",return_value=False), \
                patch("bridge.first_run.save_confirmed_demo") as save, self.assertRaises(ValueError):
            self.b.serving = None
            self.b.handle(dict(action="bind"))
        save.assert_not_called()

    def test_live_confirmation_times_out(self):
        stop = Mock()
        stop.exists.return_value = False
        with patch("bridge.time.monotonic", side_effect=[0, 91]):
            self.assertFalse(self.b.confirm(None, stop, Mock()))
        self.assertFalse(self.b.approval or self.b.challenge)

    def test_loss_of_parent_stops_worker(self):
        self.b.worker = Mock()
        self.b.last_poll = 0
        with patch("bridge.STOP") as stop, patch("bridge.bot_status.clock_status", return_value=(1,"ok")), \
                patch("bridge.time.sleep", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.b.monitor()
            stop.touch.assert_called_once()


class DemoCleanupTests(unittest.TestCase):
    def test_installation_close_only_accepts_expected_volume_on_demo(self):
        import demo_trade as trade
        account = SimpleNamespace(account_type="demo", symbol="GOLD", server="CastleMarket-Server")
        broker = Mock()
        broker.account.return_value.trade_mode = trade.mt5.ACCOUNT_TRADE_MODE_DEMO
        signal = SimpleNamespace(signal_id="planb@test", symbol="GOLD", side="BUY", lots="0.01")
        with patch.object(trade, "local_target", return_value=account), \
                patch.object(trade, "open_row", side_effect=InterruptedError) as open_row, \
                patch.object(trade, "send") as click:
            with self.assertRaises(InterruptedError):
                trade.close_demo(broker, signal, SimpleNamespace(ticket=123), lambda: False)
            signal.lots = "0.03"
            with self.assertRaisesRegex(ValueError, "not an acceptance"):
                trade.close_demo(broker, signal, SimpleNamespace(ticket=123), lambda: False)
            open_row.assert_called_once()
            click.assert_not_called()

    def test_matching_close_label_required(self):
        from demo_trade import matches_close
        label = "Close #123 buy 0.02 GOLD by Market"
        self.assertTrue(matches_close(label, 123, "BUY", "0.02"))
        for source, change in [("123","1234"),("buy","sell"),("Close","Open"),("0.02","0.01"),("GOLD","SILVER")]:
            self.assertFalse(matches_close(label.replace(source, change), 123, "BUY", "0.02"))

    def test_real_or_unrelated_ticket_cannot_reach_button(self):
        import demo_trade as trade
        account = SimpleNamespace(account_type="real", symbol="GOLD", server="CastleMarket-Server")
        with patch.object(trade,"local_target",return_value=account), patch.object(trade,"send") as click:
            with self.assertRaises(ValueError):
                trade.close_demo(Mock(), Mock(), Mock(), lambda:False)
            account.account_type = "demo"
            broker = Mock()
            broker.account.return_value.trade_mode = trade.mt5.ACCOUNT_TRADE_MODE_DEMO
            with self.assertRaises(ValueError):
                trade.close_demo(broker, SimpleNamespace(signal_id="other"), Mock(), lambda:False)
            click.assert_not_called()


class DoneReceiptTests(unittest.TestCase):
    def test_pending_done_requires_matching_ticket_and_ok(self):
        import mt5_screen as screen
        for number, label, done in [(123, "OK", "Done"), (1234, "OK", "Done"),
                                    (123, "Delete", "Done"), (123, "OK", "Waiting")]:
            with self.subTest(number=number, label=label, done=done):
                form = object.__new__(screen.OrderForm)
                form.dialog, form.main, form.pid = 2, 1, 300
                form.order_title = "Order: GOLD - GOLD"
                form.dialogs = lambda:[2]
                form.correct_title = lambda _:True
                with patch.object(screen, "owner_pid", return_value=300), \
                        patch.object(screen, "win32gui") as gui, \
                        patch.object(screen.time, "monotonic", side_effect=[0,1]):
                    gui.IsWindow.side_effect = [True,False]
                    gui.GetWindow.return_value = 1
                    gui.GetWindowText.side_effect = {2:form.order_title,3:f"#{number} buy stop 0.01 GOLD\n{done}",
                                                     4:label}.__getitem__
                    gui.GetClassName.side_effect = {3:"Static", 4:"Button"}.__getitem__
                    gui.GetDlgCtrlID.side_effect = {3:10396, 4:10394}.__getitem__
                    gui.EnumChildWindows.side_effect = lambda h,cb,d:[cb(3,d),cb(4,d)]
                    form.close_receipt(123)
                    self.assertEqual(gui.SendMessageTimeout.call_count, int((number,label,done)==(123,"OK","Done")))


class PreviewSafety(unittest.TestCase):
    def test_option_held_does_not_open_order(self):
        import wine_controls as controls
        with patch("wine_controls.win32api.GetAsyncKeyState", return_value=-32768), \
                patch("wine_controls.send") as click:
            with self.assertRaisesRegex(ValueError, "Option"):
                controls.Control(1).descendants(title="New Order", control_type="MenuItem")
            click.assert_not_called()

    def test_wrong_control_id_cannot_be_clicked(self):
        import wine_controls as controls
        with patch.object(controls.gui, "GetDlgCtrlID", return_value=10408), \
                patch.object(controls, "read_text", return_value="Market Execution"), \
                patch.object(controls, "send") as send:
            with self.assertRaises(ValueError):
                controls.Control(1).invoke()
            send.assert_not_called()

    def test_stale_tick_closed_symbol_and_near_expiry(self):
        import mt5_screen as screen
        import planb_demo_check as pending
        broker = object.__new__(screen.DemoTerminal)
        broker.symbol = "GOLD"
        broker.last_change, broker.last_tick = 0, 42
        tick = SimpleNamespace(bid=3000, ask=3001, time_msc=42)
        with patch.object(screen.mt5, "symbol_info_tick", return_value=tick), \
                patch.object(screen.mt5, "order_send", side_effect=AssertionError("trade")) as submit, \
                patch.object(screen.mt5, "symbol_info") as info, patch.object(broker,"account"):
            with self.assertRaisesRegex(ValueError, "no recent"):
                broker.quote(0)
            info.return_value = SimpleNamespace(trade_mode=screen.mt5.SYMBOL_TRADE_MODE_DISABLED,
                                               point=.01, trade_tick_size=.01, trade_stops_level=1)
            with self.assertRaisesRegex(ValueError, "not tradable"):
                broker.validate(Mock(symbol="GOLD", side="BUY"))
            with patch.object(broker, "quote", return_value=tick), patch("time.time", return_value=179):
                with self.assertRaisesRegex(ValueError, "M3"):
                    pending.sample_pending(broker, "BUY")
            submit.assert_not_called()
