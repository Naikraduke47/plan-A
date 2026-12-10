import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import first_run_ui as ui


class FirstRunDialogs(unittest.TestCase):
    def setUp(self):
        self.terminal = Path("C:/MT5/terminal64.exe")
        self.target = SimpleNamespace(login=12345678, server="InterStellarFinancial-Demo")
        self.enterContext(patch.object(ui, "choose_terminal", return_value=self.terminal))
        self.open = self.enterContext(patch.object(ui, "open_terminal"))
        self.message = self.enterContext(patch.object(ui, "message"))
        self.inspect = self.enterContext(patch.object(ui, "inspect_demo_account", return_value=self.target))
        self.save = self.enterContext(patch.object(ui, "save_confirmed_demo"))

    def test_cancel_during_login_only_opens_terminal(self):
        self.message.return_value = ui.wc.IDCANCEL
        self.assertFalse(ui.run_setup())
        self.open.assert_called_once_with(self.terminal)
        self.inspect.assert_not_called()
        self.save.assert_not_called()

    def test_confirmation_requires_yes_and_shows_only_account_suffix(self):
        self.message.side_effect = [ui.wc.IDYES, ui.wc.IDNO, ui.wc.IDYES, ui.wc.IDCANCEL]
        self.assertFalse(ui.run_setup())
        prompt = self.message.call_args_list[1].args[0]
        self.assertIn("****5678", prompt)
        self.assertIn(self.target.server, prompt)
        self.assertNotIn(str(self.target.login), prompt)
        self.save.assert_not_called()

    def test_retry_after_disconnected_account_then_confirm(self):
        self.inspect.side_effect = [ValueError("disconnected"), self.target]
        self.message.side_effect = [ui.wc.IDYES, ui.wc.IDRETRY, ui.wc.IDYES, ui.wc.IDYES]
        self.assertTrue(ui.run_setup())
        self.save.assert_called_once_with(self.target)

    def test_browse_another_installation(self):
        other = Path("D:/Broker MT5/terminal64.exe")
        self.message.side_effect = [ui.wc.IDNO, ui.wc.IDYES, ui.wc.IDYES]
        with patch.object(ui, "browse_terminal", return_value=other):
            self.assertTrue(ui.run_setup())
        self.inspect.assert_called_once_with(other)


class FirstRunWindows(unittest.TestCase):
    def test_detect_one_installation_but_ask_when_several_exist(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "MT5 Broker A" / "terminal64.exe"
            first.parent.mkdir()
            first.touch()
            with (patch.object(ui, "terminal_windows", return_value={}),
                  patch.dict(ui.os.environ, ProgramFiles=directory, ProgramW6432=directory),
                  patch.object(ui, "browse_terminal", return_value=None) as browse):
                self.assertEqual(ui.choose_terminal(), first)
                browse.assert_not_called()
                second = root / "MT5 Broker B" / "terminal64.exe"
                second.parent.mkdir()
                second.touch()
                self.assertIsNone(ui.choose_terminal())
                browse.assert_called_once_with(root)

    def test_closed_terminal_opens_the_selected_executable(self):
        terminal = Path("C:/Broker MT5/terminal64.exe")
        with (patch.object(ui, "terminal_windows", return_value={}),
              patch.object(ui.subprocess, "Popen") as launch):
            ui.open_terminal(terminal)
        launch.assert_called_once_with([str(terminal)], cwd=terminal.parent)

    def test_minimized_existing_window_is_restored_without_starting_another(self):
        terminal = Path("C:/MT5/terminal64.exe")
        with (patch.object(ui, "terminal_windows", return_value={terminal: 10}),
              patch.object(ui.win32gui, "IsIconic", return_value=True),
              patch.object(ui.win32gui, "ShowWindow") as show,
              patch.object(ui.win32gui, "GetWindow", return_value=11),
              patch.object(ui.win32gui, "SetForegroundWindow") as focus,
              patch.object(ui.subprocess, "Popen") as launch):
            ui.open_terminal(terminal)
        show.assert_called_once_with(10, ui.wc.SW_RESTORE)
        focus.assert_called_once_with(11)
        launch.assert_not_called()
