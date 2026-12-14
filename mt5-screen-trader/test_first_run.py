import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import MetaTrader5 as mt5

from demo_target import DemoTarget, read_target
from first_run import bind_open_demo, inspect_demo_account, needs_setup, save_confirmed_demo


class FirstRunTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.terminal = self.folder / "terminal64.exe"
        self.terminal.touch()
        self.profile = self.folder / "demo-target.json"
        self.starter = Path(__file__).with_name("demo-target.example.json").read_bytes()
        self.target = DemoTarget(12345678, self.terminal, "CastleMarket-Server")
        self.enterContext(patch("first_run.runtime_directory", return_value=self.folder))

    def test_missing_and_installer_template_enter_setup(self):
        self.assertTrue(needs_setup(self.folder))
        self.profile.write_bytes(self.starter)
        self.assertTrue(needs_setup(self.folder))

    def test_agent_binds_one_open_demo_without_changing_existing_profile(self):
        with patch("first_run_ui.terminal_windows", return_value={self.terminal:1}) as windows, \
                patch("first_run.inspect_demo_account", return_value=self.target) as inspect:
            self.assertEqual(bind_open_demo(), "bound")
            saved = self.profile.read_bytes()
            self.assertEqual(bind_open_demo(), "verified")
            inspect.return_value = DemoTarget(2222, self.terminal)
            with self.assertRaises(ValueError):
                bind_open_demo()
            windows.return_value = {self.terminal:1, self.folder / "other":2}
            with self.assertRaises(ValueError):
                bind_open_demo()
            self.assertEqual(self.profile.read_bytes(), saved)

    def test_invalid_existing_profile_is_preserved(self):
        for content in ("{", '{"login": 123}', '{"login": false, "terminal": "somewhere"}'):
            with self.subTest(content=content):
                self.profile.write_text(content)
                with self.assertRaises(ValueError):
                    needs_setup(self.folder)
                self.assertEqual(self.profile.read_text(), content)

    def test_explicit_profile_takes_precedence(self):
        settings = {"login": 4567, "server": "CastleMarket-Server", "terminal": str(self.terminal),
                    "account_type": "real", "symbol": "GOLD", "max_lot": "0.02"}
        explicit = self.folder / "trade-target.json"
        explicit.write_text(json.dumps(settings))
        self.profile.write_bytes(self.starter)
        self.assertFalse(needs_setup(self.folder))
        explicit.write_text("{}")
        with self.assertRaises(ValueError):
            needs_setup(self.folder)

    def test_only_confirmed_demo_is_persisted(self):
        self.profile.write_bytes(self.starter)
        with patch("first_run.inspect_demo_account", return_value=self.target):
            save_confirmed_demo(self.target)
        self.assertEqual(read_target(self.profile), self.target)
        self.assertFalse(needs_setup(self.folder))
        self.assertEqual(set(json.loads(self.profile.read_bytes())), {"login", "terminal", "server"})

    def test_switched_account_or_new_external_binding_is_preserved(self):
        self.profile.write_bytes(self.starter)
        other = DemoTarget(87654321, self.terminal, self.target.server)
        with patch("first_run.inspect_demo_account", return_value=other), self.assertRaises(ValueError):
            save_confirmed_demo(self.target)
        self.assertEqual(self.profile.read_bytes(), self.starter)
        with patch("first_run.inspect_demo_account", return_value=other):
            save_confirmed_demo(other)
        with patch("first_run.inspect_demo_account", return_value=self.target), self.assertRaises(ValueError):
            save_confirmed_demo(self.target)
        self.assertEqual(read_target(self.profile), other)

    def test_only_connected_supported_demo_in_selected_terminal_is_accepted(self):
        account = SimpleNamespace(login=self.target.login, server=self.target.server, trade_allowed=True,
                                  trade_mode=mt5.ACCOUNT_TRADE_MODE_DEMO, margin_mode=mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)
        info = SimpleNamespace(path=str(self.folder), connected=True)
        initialize = self.enterContext(patch.object(mt5, "initialize", return_value=True))
        self.enterContext(patch.object(mt5, "account_info", return_value=account))
        self.enterContext(patch.object(mt5, "terminal_info", return_value=info))
        shutdown = self.enterContext(patch.object(mt5, "shutdown"))
        self.assertEqual(inspect_demo_account(self.terminal), self.target)
        initialize.assert_called_once_with(path=str(self.terminal), timeout=8000)
        for obj, key, value in [(account, "trade_mode", mt5.ACCOUNT_TRADE_MODE_REAL),
                                (account, "server", "Wrong-Server"), (account, "login", 0),
                                (account, "margin_mode", mt5.ACCOUNT_MARGIN_MODE_RETAIL_NETTING),
                                (account, "trade_allowed", False), (info, "connected", False),
                                (info, "path", str(self.folder / "other"))]:
            with self.subTest(key=key), patch.object(obj, key, value), self.assertRaises(ValueError):
                inspect_demo_account(self.terminal)
        self.assertEqual(shutdown.call_count, 8)
