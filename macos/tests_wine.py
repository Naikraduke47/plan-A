"""Run in the embedded Python via macos/check.py. No production profile or order submission."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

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
    with TemporaryDirectory() as temp:
        os.environ["LOCALAPPDATA"] = temp
        tests = unittest.TestSuite()
        for path in Path("mt5-screen-trader").glob("test_*.py"):
            # The embedded interpreter has no Tk for the Windows setup dialogs.
            if path.stem not in {"test_first_run_button", "test_setup_panel"}:
                tests.addTests(portable(unittest.defaultTestLoader.loadTestsFromName(path.stem)))
        tests.addTests(unittest.defaultTestLoader.loadTestsFromNames(["test_bridge", "test_mac_accounts"]))
        result = unittest.TextTestRunner().run(tests)
        return int(not result.wasSuccessful())


if __name__ == "__main__":
    sys.exit(main())
