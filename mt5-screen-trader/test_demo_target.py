import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from demo_target import DemoTarget, read_target
from mt5_screen import DemoTerminal, SERVER, mt5


class DemoTargetTests(unittest.TestCase):
    def test_explicit_local_file_and_positive_login(self):
        with TemporaryDirectory() as tmp:
            profile = Path(tmp) / "profile.json"
            exe = Path(tmp) / "terminal64.exe"
            exe.touch()
            for login in [0, False, "42", 42]:
                profile.write_text(json.dumps({"login": login, "terminal": str(exe)}), encoding="utf-8-sig")
                if type(login) is int and login > 0:
                    self.assertEqual(read_target(profile), DemoTarget(42, exe))
                else:
                    with self.assertRaises(ValueError):
                        read_target(profile)
            exe.unlink()
            with self.assertRaises(ValueError):
                read_target(profile)

    def test_missing_or_incomplete_profile_fails_closed(self):
        with TemporaryDirectory() as tmp:
            profile = Path(tmp) / "profile.json"
            with self.assertRaises(ValueError):
                read_target(profile)
            for bad in ["{", "null", '{"login": 42}', '{"login": 42, "terminal": "terminal64.exe"}']:
                profile.write_text(bad, encoding="utf-8")
                with self.assertRaises(ValueError):
                    read_target(profile)

    def test_ignores_other_accounts_including_live_or_wrong_terminal(self):
        broker = object.__new__(DemoTerminal)
        demo = mt5.ACCOUNT_TRADE_MODE_DEMO
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            target = DemoTarget(42, folder / "terminal64.exe")
            hedge = mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING
            for login, server, mode, margin, path, valid in [
                (42, SERVER, demo, hedge, folder, True),
                (43, SERVER, demo, hedge, folder, False),
                (42, SERVER, mt5.ACCOUNT_TRADE_MODE_REAL, hedge, folder, False),
                (42, SERVER, demo, mt5.ACCOUNT_MARGIN_MODE_RETAIL_NETTING, folder, False),
                (42, "Different-Server", demo, hedge, folder, False),
                (42, SERVER, demo, hedge, folder / "other", False),
            ]:
                account = SimpleNamespace(login=login, server=server, trade_mode=mode,
                                          margin_mode=margin, trade_allowed=True)
                terminal = SimpleNamespace(connected=True, path=str(path))
                with self.subTest(login=login, server=server, mode=mode, margin=margin, path=path), \
                     patch("mt5_screen.local_target", return_value=target), \
                     patch.object(mt5, "account_info", return_value=account), \
                     patch.object(mt5, "terminal_info", return_value=terminal):
                    if valid:
                        self.assertEqual(broker.account(), account)
                    else:
                        with self.assertRaises(ValueError):
                            broker.account()
