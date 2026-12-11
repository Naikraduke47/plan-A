import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import mt5_screen as screen
from signals import Signal


class TerminalReadyTests(unittest.TestCase):
    def test_large_contract_volume_readback_matches_exact_units_and_symbol(self):
        for label in ("1250.5 GOLD", "1,250.5 GOLD", "1 250.5 GOLD"):
            self.assertEqual(screen.summary_volume(label, "GOLD"), screen.dec("1250.5"))
        for label in ("1,25 GOLD", "1 25.5 GOLD", "1,250.5 XAUUSD"):
            self.assertIsNone(screen.summary_volume(label, "GOLD"))

    def test_volume_uses_symbol_minimum_maximum_and_step(self):
        info = SimpleNamespace(volume_min=0.05, volume_max=2.55, volume_step=0.05)
        for lots in ("0.05", "0.30", "2.55"):
            screen.validate_volume(info, screen.dec(lots))
        for lots in ("0", "0.01", "0.28", "2.60"):
            with self.subTest(lots=lots), self.assertRaisesRegex(ValueError, "invalid broker volume"):
                screen.validate_volume(info, screen.dec(lots))

    def test_minimized_chart_restored_only_if_target_is_still_valid(self):
        form = object.__new__(screen.OrderForm)
        form.main, form.pid = 12, 34
        form.dialogs = Mock(return_value=[])
        form.correct_title = Mock(side_effect=[True, False])
        with (patch.object(screen.win32gui, "IsWindow", return_value=True),
              patch.object(screen, "owner_pid", return_value=form.pid),
              patch.object(screen.win32gui, "IsWindowEnabled", return_value=True),
              patch.object(screen.win32gui, "IsIconic", side_effect=[True, False]),
              patch.object(screen.win32gui, "ShowWindow") as restore):
            with self.assertRaisesRegex(ValueError, "chart/account changed"):
                form.prepare_window()
            restore.assert_called_once_with(form.main, screen.win32con.SW_RESTORE)

    def test_closed_terminal_reopens_at_pinned_path_and_rechecks_account(self):
        broker = object.__new__(screen.DemoTerminal)
        broker.account = Mock(side_effect=ValueError("wrong account"))
        target = SimpleNamespace(terminal=Path("terminal64.exe"))
        signal = Signal("test", "GOLD", "SELL", time.time(), "0.07", "3010", "2990")
        with (patch.object(screen, "local_target", return_value=target),
              patch.object(screen.mt5, "terminal_info", side_effect=[None, SimpleNamespace(connected=True)]),
              patch.object(screen.mt5, "shutdown") as disconnect,
              patch.object(screen.mt5, "initialize", return_value=True) as initialize):
            with self.assertRaisesRegex(ValueError, "wrong account"):
                broker.validate(signal, wait=5)
            disconnect.assert_called_once()
            initialize.assert_called_once_with(path=str(target.terminal), timeout=8000)
            broker.account.assert_called_once()
