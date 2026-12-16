"""Run from either platform. Isolate receiver state before importing the shared code."""
from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mt5-screen-trader"))
    with TemporaryDirectory() as home, patch.dict(os.environ, LOCALAPPDATA=home):
        tests = unittest.defaultTestLoader.loadTestsFromNames(
            ["test_portable_policy","test_planb","test_planb_examples","test_releases"])
        return 0 if unittest.TextTestRunner(verbosity=1).run(tests).wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
