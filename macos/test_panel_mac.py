"""Native panel tests without Wine processes, accounts or tunnels."""
import unittest
from unittest.mock import Mock, patch

from panel import QApplication, Panel


class OfflinePanel(Panel):
    def spawn(self):
        pass


class PanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication([])

    def setUp(self):
        self.p = OfflinePanel()
        p = self.p
        p.timer.stop()
        p.phase = "idle"
        p.state = dict(mode="stopped", issue="", account="demo", identity="key", health="offline",
                       bound=True, real=False, clock=[1, "verified"], configured=False, counts="",
                       events=[], last="", test="")
        p.send = Mock()
        p.waiting = False
        self.addCleanup(p.deleteLater)

    def test_open_and_refresh_only_request_status(self):
        self.p.render()
        self.p.tick()
        self.p.send.assert_called_once_with("status")
        self.assertFalse(self.p.start.isEnabled())
        self.assertTrue(self.p.preview.isEnabled())

    def test_demo_preview_and_start_gates(self):
        p = self.p
        p.state.update(configured=True, real=True)
        p.render()
        self.assertFalse(p.preview.isEnabled())
        self.assertTrue(p.start.isEnabled())
        for key, value in [("issue","closed"),("clock",None),("identity",""),("health","record-only")]:
            with patch.dict(p.state, {key:value}):
                p.render()
                self.assertFalse(p.start.isEnabled())

    def test_late_https_callback_cannot_arm_after_stop(self):
        p = self.p
        p.phase, p.intent, p.agent = "linking", "key", Mock()
        p.proc = Mock()
        old = p.agent
        p.halt()
        p.link(old, "https://test.invalid", "")
        p.send.assert_called_once_with("stop")
        p.proc.closeWriteChannel.assert_called_once()


if __name__ == "__main__":
    unittest.main()
