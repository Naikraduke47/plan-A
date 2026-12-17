"""Check the Mac launcher without starting Wine, MT5 or a receiver."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import demo


class DemoLauncherTests(unittest.TestCase):
    def test_forwards_exactly_the_requested_mode(self):
        support = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("install.SUPPORT", support))
        for flag in ("--demo-once", "--demo-orders"):
            with self.subTest(flag=flag), patch("sys.argv", ["demo.py", flag, "--test-id", "probe"]), \
                    patch.object(demo, "wine_env", return_value={}), \
                    patch.object(demo.subprocess, "call", return_value=1) as call:
                self.assertEqual(demo.main(), 1)
                self.assertEqual(call.call_args.args[0][-5:], ["-m", "agent_demo", flag, "--test-id", "probe"])

    def test_missing_or_ambiguous_mode_never_launches(self):
        for flags in ([], ["--demo-once", "--demo-orders"]):
            with self.subTest(flags=flags), patch("sys.argv", ["demo.py", *flags, "--test-id", "probe"]), \
                    patch("sys.stderr"), patch.object(demo.subprocess, "call") as call:
                with self.assertRaises(SystemExit):
                    demo.main()
                call.assert_not_called()
