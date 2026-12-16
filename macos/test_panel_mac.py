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

    def test_v2_tabs_and_account_control(self):
        p = self.p
        p.render()
        self.assertEqual([p.tabs.tabText(i) for i in range(3)], ["บัญชี MT5", "TradingView", "อัปเดต"])
        self.assertEqual(p.bind.text(), "ตรวจสอบบัญชี MT5")
        self.assertFalse(p.manage.isEnabled())
        p.bind_demo()
        p.send.assert_called_once_with("account", identity="key")
        self.assertFalse(p.start.isEnabled())

    def test_permission_for_one_launch_only(self):
        p = self.p
        p.state["configured"] = True
        p.api_identity, p.api_ready = "key", True
        p.render()
        p.manage.setChecked(True)
        with patch("panel.tunnel.launch"), patch("panel.subprocess.Popen"):
            p.start.click()
        self.assertTrue(p.next_manage)
        self.assertFalse(p.manage.isChecked())
        self.assertFalse(p.manage.isEnabled())

    def test_stale_test_and_wrong_identity(self):
        p = self.p
        p.phase = "record"
        p.test_id = "tv-test-42"
        p.state.update(test_id="tv-test-41", test="11:59:00")
        p.render()
        self.assertNotIn("รับ TEST รอบนี้แล้ว", p.proof.text())
        p.state.update(test_id=p.test_id)
        p.render()
        self.assertIn("รับ TEST รอบนี้แล้ว", p.proof.text())
        p.phase = "idle"
        p.api_identity, p.api_ready = "old", True
        p.render()
        self.assertFalse(p.manage.isEnabled())
        self.assertFalse(p.message.isEnabled())

    def test_stopping_receiver_clears_test_hint(self):
        p = self.p
        p.phase = "record"
        p.note.setText("วางใน Message • เลือก Once only")
        p.proc = Mock()
        p.halt()
        self.assertEqual(p.note.text(), "")
        self.assertFalse(p.copy.isEnabled())
        self.assertFalse(p.message.isEnabled())

    def test_disconnection_stops(self):
        p = self.p
        p.phase = "trading"
        p.last_response = 0
        p.proc = Mock()
        p.tick()
        p.send.assert_called_once_with("stop")
        self.assertEqual(p.phase, "stopping")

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
