"""Run in the embedded Python via macos/check.py. No production profile or order submission."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch, Mock

# These four integration tests execute PowerShell. The Mac equivalents
# are test_updates, test_panel_mac and test_bridge.
WINDOWS_ONLY = {"test_offline_shortcut_migration_preserves_unrelated_links"}


def portable(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from portable(test)
        elif test.id().split(".")[-1] not in WINDOWS_ONLY:
            yield test


def main():
    # No Tk widgets or pywinauto controls are constructed in these unit tests.
    imports = {
        "tkinter": SimpleNamespace(Frame=object, ttk=Mock(), messagebox=Mock()),
        "tkinter.scrolledtext": SimpleNamespace(ScrolledText=Mock()),
        "pywinauto.controls.common_controls": SimpleNamespace(
            ListViewWrapper=Mock(side_effect=AssertionError("native Windows UI"))),
    }
    with patch.dict(sys.modules, imports), TemporaryDirectory() as temp:
        os.environ["LOCALAPPDATA"] = temp
        import test_setup_panel
        from test_trading_clock import ClockTests
        # Test the Windows adapter with simulated inputs and the Mac adapter
        # separately. The Windows time test replaces subprocess.run.
        windows = patch.dict(os.environ, NONG_ZUUS_MAC="0")
        windows(test_setup_panel.DemoCloseTests)
        ClockTests.test_windows_sample_and_unavailable_reply = windows(
            ClockTests.test_windows_sample_and_unavailable_reply)
        tests = unittest.TestSuite()
        for path in Path("mt5-screen-trader").glob("test_*.py"):
            if path.stem != "test_first_run_button":
                tests.addTests(portable(unittest.defaultTestLoader.loadTestsFromName(path.stem)))
        tests.addTests(unittest.defaultTestLoader.loadTestsFromNames(
            ["test_bridge", "test_mac_accounts", "test_guided_mac", "test_session_review"]))
        result = unittest.TextTestRunner().run(tests)
        return int(not result.wasSuccessful())


if __name__ == "__main__":
    sys.exit(main())
