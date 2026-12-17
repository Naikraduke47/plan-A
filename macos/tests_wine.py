"""Run in the embedded Python via macos/check.py. No production profile or order submission."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch, Mock

# PowerShell, Tk and w32tm belong to the Windows frontend only.
WINDOWS_ONLY = {
    "test_switch_during_review_does_not_start_new_account",
    "test_no_order_on_shortcut_launch_or_refresh",
    "test_offline_shortcut_migration_preserves_unrelated_links",
    "test_windows_sample_and_unavailable_reply",
}


def portable(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from portable(test)
        elif test.id().split(".")[-1] not in WINDOWS_ONLY:
            yield test


def main():
    # windows_demo is imported by the Windows logic tests only. Its mocked
    # trade_table must never try to construct a real Windows UI wrapper.
    with patch.dict(sys.modules, {"pywinauto.controls.common_controls":
                    SimpleNamespace(ListViewWrapper=Mock(side_effect=AssertionError("native Windows UI")))}), TemporaryDirectory() as temp:
        os.environ["LOCALAPPDATA"] = temp
        tests = unittest.TestSuite()
        for path in Path("mt5-screen-trader").glob("test_*.py"):
            # Setup logic has no need to instantiate Tk controls. Stub imports only.
            if path.stem == "test_setup_panel":
                tk = SimpleNamespace(Frame=object, ttk=Mock(), messagebox=Mock())
                with patch.dict(sys.modules, tkinter=tk):
                    import test_setup_panel
                    # Windows-only close tests use the Windows GuidedClose protocol.
                    patch.dict(os.environ, NONG_ZUUS_MAC="0")(test_setup_panel.DemoCloseTests)
                    tests.addTests(unittest.defaultTestLoader.loadTestsFromModule(test_setup_panel))
            elif path.stem != "test_first_run_button":
                tests.addTests(portable(unittest.defaultTestLoader.loadTestsFromName(path.stem)))
        tests.addTests(unittest.defaultTestLoader.loadTestsFromNames(["test_bridge", "test_mac_accounts", "test_guided_mac"]))
        result = unittest.TextTestRunner().run(tests)
        return int(not result.wasSuccessful())


if __name__ == "__main__":
    sys.exit(main())
