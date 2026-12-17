import json
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from demo_target import DemoTarget, SERVER, read_target, read_trade_target
import preview_orders as preview


class CastleProfiles(unittest.TestCase):
    def test_both_installations_and_no_broker_fallback(self):
        with TemporaryDirectory() as tmp:
            profile = Path(tmp) / "profile.json"
            for folder in ("MetaTrader 5", "Castle Market MT5"):
                exe = Path(tmp) / folder / "terminal64.exe"
                exe.parent.mkdir()
                exe.touch()
                data = dict(login=12, terminal=str(exe), server=SERVER)
                profile.write_text(json.dumps(data))
                self.assertEqual(read_target(profile).terminal, exe)
                for server in ("InterStellarFinancial-Demo", "CastleMarket-Server2", "Different"):
                    profile.write_text(json.dumps(dict(data, server=server)))
                    with self.assertRaises(ValueError):
                        read_target(profile)
                    for kind in ("demo", "real"):
                        profile.write_text(json.dumps(dict(data, account_type=kind, symbol="GOLD", server=server)))
                        with self.assertRaises(ValueError):
                            read_trade_target(profile)
                profile.write_text(json.dumps(dict(data, account_type="real", symbol="XAUUSD")))
                with self.assertRaises(ValueError):
                    read_trade_target(profile)


class Rehearsal(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "mt5-worker.stop").touch()
        self.enterContext(patch.object(preview, "STATE", root))
        self.target = self.enterContext(patch.object(preview, "use_desktop_target",
                                        return_value=DemoTarget(1, root / "terminal64.exe")))
        self.enterContext(patch.object(preview, "TradingClock"))
        self.enterContext(patch.object(preview, "worker_lock", return_value=nullcontext()))
        self.enterContext(patch.object(preview.time, "sleep"))
        self.terminal = self.enterContext(patch.object(preview, "DemoTerminal"))
        self.api = self.enterContext(patch.object(preview, "mt5"))
        for name in ("orders_get", "positions_get", "history_orders_get", "history_deals_get"):
            getattr(self.api, name).return_value = ()
        self.api.order_check.return_value.retcode = 0
        self.form = self.enterContext(patch.object(preview, "StopForm")).return_value
        self.enterContext(patch.object(preview, "sample_pending", return_value=(
            dict(entry="3010", sl="3000", tp="3020", expires_thai="12:00:00"), 1)))
        self.enterContext(patch.object(preview, "pending_request", return_value=dict(expiration=123)))
        self.market = self.enterContext(patch("check_demo.check", return_value={"BUY": "lots=0.02", "SELL": "lots=0.01"}))

    def tearDown(self):
        self.api.order_send.assert_not_called()
        self.form.click.assert_not_called()
        self.form.submit.assert_not_called()

    def test_four_previews_and_close(self):
        preview.run("all")
        self.assertEqual([c.args[1] for c in self.market.call_args_list], [("BUY",), ("SELL",)])
        self.assertEqual([c.args[0].side for c in self.form.setup_stop.call_args_list], ["BUY", "SELL"])
        self.assertEqual(self.form.cancel.call_count, 2)
        self.assertEqual(self.form.verify_stop.call_count, 4)

    def test_single_form_and_changed_account(self):
        with self.assertRaisesRegex(ValueError, "account changed"):
            preview.run("sell-stop", "changed")
        self.terminal.assert_not_called()
        preview.run("sell-stop", self.target.return_value.identity)
        self.market.assert_not_called()
        self.assertEqual(self.form.setup_stop.call_args.args[0].side, "SELL")
        self.form.cancel.assert_called_once()

    def test_reject_real_before_connect(self):
        self.target.return_value = DemoTarget(12, Path("terminal64.exe"), account_type="real")
        with self.assertRaises(ValueError):
            preview.run("all")
        self.terminal.assert_not_called()

    def test_broker_rejects_before_form(self):
        self.api.order_check.return_value.retcode = 1
        with self.assertRaises(ValueError):
            preview.run("pending")
        self.form.open.assert_not_called()

    def test_readback_failure_closes_form(self):
        self.form.verify_stop.side_effect = ValueError("mismatch")
        with self.assertRaisesRegex(ValueError, "mismatch"):
            preview.run("pending")
        self.form.cancel.assert_called_once()

    def test_history_change_stops_other_side(self):
        self.api.history_deals_get.side_effect = [(), (SimpleNamespace(ticket=55),)]
        with self.assertRaisesRegex(ValueError, "history changed"):
            preview.run("pending")
        self.form.open.assert_called_once()
