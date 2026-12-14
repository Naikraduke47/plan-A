"""Exercise the real Start shortcut script with an isolated runtime and helper programs."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
import uuid
import venv


@unittest.skipUnless(os.name == "nt", "Desktop controls require Windows PowerShell")
class FirstStartButtonTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.runtime = self.root / "MT5ScreenTrader"
        self.state = self.runtime / "receiver"
        self.state.mkdir(parents=True)
        venv.EnvBuilder(with_pip=False).create(self.runtime / "venv")
        self.button = self.root / "bot-control.ps1"
        source = Path(__file__).with_name(self.button.name).read_text(encoding="utf-8-sig")
        # Share no mutex with the owner's real Start and Stop buttons during the test.
        private_namespace = "Local\\ButtonTest-" + uuid.uuid4().hex + "-"
        self.button.write_text(source.replace("Local\\MT5ScreenTrader-", private_namespace), encoding="utf-8-sig")
        (self.root / "first_run.py").write_text(
            "import os, sys\n"
            "from pathlib import Path\n"
            "with (Path(__file__).parent / 'calls').open('a') as log: print(sys.argv[1], file=log)\n"
            "print({'status': 'unconfigured', 'setup': os.environ['SETUP_RESULT']}[sys.argv[1]])\n",
            encoding="utf-8",
        )

    def run_button(self, outcome):
        stop = self.state / "mt5-worker.stop"
        stop.write_text("stopped", encoding="ascii")
        session = self.state / "desktop-session.txt"
        previous_session = session.read_bytes() if session.exists() else None
        engine = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        result = subprocess.run(
            [engine, "-NoProfile", "-NonInteractive", "-File", self.button, "-Action", "Start", "-Quiet"],
            env={**os.environ, "LOCALAPPDATA": str(self.root), "SETUP_RESULT": outcome},
            cwd=self.root, capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["status", "setup"])
        self.assertEqual(stop.read_text(), "stopped")
        self.assertEqual(session.read_bytes() if session.exists() else None, previous_session)
        self.assertFalse((self.state / "alerts.sqlite3").exists())

    def test_cancel_without_webhook_keeps_fresh_install_stopped(self):
        self.run_button("cancelled")

    def test_newer_stop_request_prevents_delayed_start(self):
        (self.state / "desktop-last-stop.txt").write_text("b" * 32)
        engine = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        result = subprocess.run(
            [engine, "-NoProfile", "-NonInteractive", "-File", self.button, "-Action", "Start", "-Quiet"],
            env={**os.environ, "LOCALAPPDATA": str(self.root), "NONG_ZUUS_EXPECTED_STOP": "a" * 32},
            cwd=self.root, capture_output=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "calls").exists())

    def test_confirmation_from_prior_failed_start_ends_before_trading(self):
        # The previous version left a review session when its account template was still blank.
        (self.state / "desktop-session.txt").write_text("a" * 32, encoding="ascii")
        (self.root / "mt5_worker.py").write_text(
            "import sys\n"
            "assert sys.argv[1] == 'desktop-status'\n"
            "print('{\"state\":\"review\"}')\n",
            encoding="utf-8",
        )
        self.run_button("bound")
