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
                       progress=dict(fresh=["system","price"], count=4, tested=True), stop_set=True,
                       bound=True, real=False, clock=[1, "verified"], configured=False, counts="",
                       events=[], last="", test="")
        p.send = Mock()
        p.waiting = False
        self.addCleanup(p.deleteLater)

    def test_health_only_replies_for_panel_owned_receiver(self):
        p = self.p
        agent = Mock()
        agent.poll.return_value = None
        p.agent, p.phase = agent, "record"
        p.reply_health(Mock(), "wrong", True)
        p.send.assert_not_called()
        p.reply_health(agent, "right", True)
        p.send.assert_called_once_with("record_health_reply", nonce="right", ok=True)
        agent.poll.return_value = 1
        p.reply_health(agent, "dead", True)
        p.send.assert_called_with("record_health_reply", nonce="dead", ok=False)
        p.agent = None

    def test_no_green_check_for_failed_clock_ngrok_or_old_probe(self):
        p = self.p
        p.state.update(clock=[2,"เวลาไม่ตรง"], progress=dict(times={"checked":12,"ngrok":12,"test":12},
                       count=4, fresh=["system"], tested=False))
        p.render()
        for i in (0,4,5):
            self.assertNotEqual(p.wizard.numbers[i].text(), "✓")
        self.assertFalse(p.start.isEnabled())
        p.phase, p.test_id = "record", "active"
        p.state.update(clock=[1,"ok"], configured=True, connected=True, test_id="old", test="10:00")
        p.render()
        self.assertEqual(p.wizard.numbers[4].text(), "✓")
        self.assertNotEqual(p.wizard.numbers[5].text(), "✓")
        p.state.update(test_id="active")
        p.state["progress"]["tested"] = True
        p.render()
        self.assertEqual(p.wizard.numbers[5].text(), "✓")
        self.assertTrue(p.demo_start.isEnabled())
        p.state.update(connected=False)
        p.render()
        self.assertNotIn("รับ TEST รอบนี้แล้ว", p.proof.text())
        self.assertFalse(p.demo_start.isEnabled())

    def test_retrying_keeps_round_visible_but_disables_actions(self):
        p = self.p
        p.phase, p.test_id = "record","current"
        p.state.update(test_id="current",test="12:00",configured=True,retrying=True,connected=False)
        p.render()
        self.assertFalse(any(x.isEnabled() for x in (p.message,p.probe,p.copy,p.demo_start)))
        self.assertTrue(p.end_test.isEnabled())
        self.assertIn("HTTPS",p.proof.text())
        p.state.update(retrying=False,connected=True)
        p.render()
        self.assertTrue(p.demo_start.isEnabled())
        p.phase, p.test_id = "idle",""
        p.state["progress"].update(cli=123,times={"test":123})
        p.render()
        self.assertIn("CLI",p.proof.text())
        self.assertTrue(p.start.isEnabled())
        self.assertFalse(p.demo_start.isEnabled())
        self.assertNotEqual(p.wizard.numbers[5].text(),"✓")

    def test_first_start_requires_forms_and_test(self):
        p = self.p
        p.state.update(configured=True)
        for fresh,count,tested,real,action in [
                (["system"],3,True,False,"ไปซ้อม"),
                (["system"],4,False,False,"ไปที่ TradingView"), (["system"],0,False,True,"ไปที่ TradingView")]:
            p.state.update(progress=dict(fresh=fresh,count=count,tested=tested), real=real)
            p.render()
            self.assertEqual(p.resolve.text(), action)
            self.assertFalse(p.start.isEnabled())
            with patch("panel.tunnel.launch") as launch:
                p.begin_session(True)
                launch.assert_not_called()
        p.state["progress"]["tested"] = True
        p.render()
        self.assertTrue(p.start.isEnabled())
        self.assertFalse(p.preview.isEnabled())
        self.assertTrue(p.alert.isHidden())
        p.state.update(stop_set=False)
        p.render()
        self.assertFalse(p.record.isEnabled())
        self.assertFalse(p.start.isEnabled())

    def test_daily_start_without_recent_diagnostics_or_new_probe(self):
        p = self.p
        p.state.update(configured=True, progress=dict(fresh=[], forms=["BUY","SELL","BUY STOP","SELL STOP"], count=4, tested=True, tested_at=10))
        p.render()
        self.assertTrue(p.start.isEnabled())
        self.assertFalse(p.demo_start.isEnabled())
        self.assertTrue(p.wizard.rows[3].isHidden())
        p.wizard.more.click()
        self.assertFalse(p.wizard.rows[3].isHidden())
        self.assertIn("✓", p.forms[0].text())
        with patch("panel.packages_ok", return_value=False), patch("panel.tunnel.launch") as launch:
            p.start.click()
            launch.assert_not_called()
        with patch("panel.tunnel.launch"), patch("panel.subprocess.Popen"), patch("panel.question") as ask:
            p.start.click()
            ask.assert_not_called()
            p.send.assert_called_once_with("receive")
            self.assertEqual(p.intent, "key")
            self.assertFalse(p.test_id)

    def test_open_and_refresh_only_request_status(self):
        self.p.render()
        self.p.tick()
        self.p.send.assert_called_once_with("status")
        self.assertFalse(self.p.start.isEnabled())
        self.assertTrue(self.p.preview.isEnabled())

    def test_verification_requires_fresh_status_before_start(self):
        p = self.p
        for actual in ("different", "verified"):
            p.state.update(identity="", issue="ตรวจบัญชี", needs_verification=True, configured=True)
            p.render()
            self.assertFalse(p.start.isEnabled())
            p.resolve.click()
            p.send.assert_called_with("verify_active")
            self.reply("verify_active", dict(identity="verified", allowed=False))
            self.assertFalse(p.start.isEnabled())
            self.reply("status", dict(p.state, identity=actual, issue="", needs_verification=False, real=True))
            self.assertEqual(p.start.isEnabled(), actual == "verified")
            self.assertFalse(p.manage.isEnabled())
            self.assertTrue(p.wizard.rows[3].isHidden())
            self.assertTrue(p.wizard.rows[6].isHidden())

    def show_review(self, **changes):
        p = self.p
        p.state.update(mode="review", configured=True,
                       session_review=dict(token="current", reason="ขาดการติดต่อกับบอท", blocked=""))
        p.state.update(changes)
        p.render()
        return p

    def test_review_verifies_account_then_waits_for_stopped_snapshot(self):
        p = self.show_review(identity="", needs_verification=True, issue="ตรวจประเภทบัญชี",
                             session_review=dict(token="", reason="", blocked="ตรวจบัญชีเดิม"))
        self.assertIn("บัญชีเดิม", p.issue.text())
        self.assertFalse(p.review.isEnabled() or p.start.isEnabled())
        p.resolve.click()
        p.send.assert_called_once_with("verify_active")
        self.reply("verify_active", dict(identity="key", allowed=True))
        self.assertFalse(p.review.isEnabled())
        self.reply("status", dict(p.state, identity="key", issue="", needs_verification=False,
                                  session_review=dict(token="current", reason="ขาดการติดต่อกับบอท", blocked="")))
        self.assertEqual(p.issue.text(), "ขาดการติดต่อกับบอท")
        self.assertTrue(p.review.isEnabled())
        self.assertTrue(p.start.isHidden())
        self.assertFalse(any(b.isEnabled() for b in (p.start, p.preview, *p.forms, p.record, p.manage,
                                                      p.fallback, p.token, p.wizard.skip, p.demo_start)))
        p.send.reset_mock()
        with patch("panel.tunnel.launch") as launch, patch("panel.question", return_value=True) as ask:
            p.review.click()
            p.review.click()
            message = ask.call_args.args[2]
            for word in ("Trade", "History", "บัญชีเดิม", "บอทยังหยุดอยู่", "ขาดการติดต่อกับบอท"):
                self.assertIn(word, message)
            self.assertNotIn("current", message)
            p.send.assert_called_once_with("review_session", identity="key", token="current", confirmed=True)
            self.reply("review_session", "บันทึกแล้ว")
            p.send.assert_called_with("status")
            self.assertFalse(p.review.isEnabled() or p.start.isEnabled() or p.record.isEnabled())
            self.reply("status", dict(p.state, mode="stopped", session_review=None))
            self.assertTrue(p.review.isHidden())
            self.assertTrue(p.start.isEnabled() and p.record.isEnabled())
            self.assertFalse(p.manage.isChecked() or p.fallback.isChecked())
            launch.assert_not_called()
        self.assertEqual([c.args[0] for c in p.send.call_args_list], ["review_session", "status"])

    def test_management_before_session_review_even_if_setup_incomplete(self):
        action = dict(receipt=1, label="CANCEL")
        p = self.show_review(management_review=action, configured=False, clock=None, progress={})
        self.assertEqual(p.review.text(), "ตรวจผลจัดการไม้")
        with patch("panel.question", return_value=True):
            p.review.click()
            p.send.assert_called_once_with("review_management", identity="key", review=action)
            self.reply("review_management", "บันทึกแล้ว")
            self.reply("status", dict(p.state, management_review=None))
            self.assertEqual(p.review.text(), "ตรวจรอบก่อน")
            self.assertFalse(p.start.isEnabled())
            p.review.click()
            p.send.assert_called_with("review_session", identity="key", token="current", confirmed=True)

    def test_review_cancel_and_stale_dialog_never_acknowledge(self):
        p = self.show_review()
        with patch("panel.question", return_value=False):
            p.review.click()
        for change in (dict(mode="stopped"), dict(stop_set=False), dict(identity="other"),
                       dict(health="record-only"), dict(active=True), dict(issue="ตรวจ MT5"),
                       dict(management_review=dict(receipt=1, label="CANCEL")),
                       dict(session_review=dict(token="new", reason="เปลี่ยนรอบ", blocked="")),
                       dict(session_review=dict(token="current", reason="", blocked="ยังไม่ทราบผล"))):
            with self.subTest(change=change), patch.dict(p.state):
                def changed(*args):
                    p.state.update(change)
                    return True
                with patch("panel.question", side_effect=changed) as ask:
                    p.review.click()
                    ask.assert_called_once()
                p.send.assert_not_called()

    def test_blocked_review_cannot_start_setup_or_acknowledge(self):
        p = self.show_review(session_review=dict(token="", reason="ขาดการติดต่อ", blocked="ตรวจบัญชีเดิมใน MT5"))
        self.assertIn("ตรวจบัญชีเดิม", p.issue.text())
        self.assertIn("ขาดการติดต่อ", p.results.text())
        self.assertFalse(p.review.isEnabled())
        for changes in (dict(session_review=None), dict(stop_set=False), dict(health="record-only"),
                        dict(identity=""), dict(needs_verification=True, issue="ตรวจบัญชี", active=True)):
            with self.subTest(changes=changes), patch.dict(p.state), patch("panel.tunnel.launch") as launch:
                self.show_review(**changes)
                self.assertFalse(p.start.isEnabled() or p.review.isEnabled())
                if not p.safe_idle():
                    self.assertFalse(p.bind.isEnabled())
                    p.bind_demo()
                p.begin_session(True)
                p.begin_session(False)
                p.rehearse()
                p.review_previous()
                launch.assert_not_called()
                p.send.assert_not_called()

    def test_stale_start_and_link_are_blocked_when_review_appears(self):
        p = self.p
        p.state.update(configured=True)
        p.render()
        self.assertTrue(p.start.isEnabled() and p.preview.isEnabled() and p.record.isEnabled())
        p.state.update(mode="review")
        with patch("panel.tunnel.launch") as launch:
            p.start.click()
            p.record.click()
            p.preview.click()
            launch.assert_not_called()
        p.send.assert_not_called()
        p.phase, p.intent = "linking", "key"
        self.reply("link", True)
        p.send.assert_called_once_with("stop")

    def test_unconfirmed_receipt_keeps_review_and_never_retries(self):
        p = self.show_review()
        with patch("panel.question", return_value=True):
            p.review.click()
        self.reply("review_session", error="MT5 ยังยืนยันผลไม่ได้")
        self.assertEqual(p.note.text(), "MT5 ยังยืนยันผลไม่ได้")
        self.reply("status", dict(p.state))
        p.tick()
        self.assertTrue(p.review.isEnabled())
        self.assertFalse(p.start.isEnabled() or p.record.isEnabled() or p.preview.isEnabled())
        self.assertEqual([c.args[0] for c in p.send.call_args_list], ["review_session", "status"])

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

    def test_update_while_running_or_receiving_is_blocked(self):
        from update_kit import Update
        p = self.p
        p.update_result("available", Update("90.0.0", "Mac", None, None))
        with patch("panel.question", return_value=False) as ask:
            for changes in (dict(mode="running", health="demo"), dict(mode="running"), dict(mode="unknown"),
                            dict(mode="stopped", health="record-only"), dict(health="record-only"),
                            dict(health="unknown"), dict(stop_set=False), dict(active=True),
                            dict(challenge="pending"), dict(connected=True)):
                with self.subTest(changes=changes), patch.dict(p.state):
                    self.show_review(**changes)
                    self.assertFalse(p.download.isEnabled())
                    self.assertIn("ngrok", p.update_hint.text())
                    p.download_update()
                    ask.assert_not_called()
            p.render()
            self.assertTrue(p.download.isEnabled())
            self.assertTrue(p.update_hint.isHidden())
            p.download_update()
            ask.assert_called_once()
            self.assertNotIn("ตรวจรายการค้าง", ask.call_args.args[2])
            self.assertFalse(p.installing)

    def test_check_and_install_update_during_review_preserves_pending_checks(self):
        from copy import deepcopy
        from update_kit import Update
        release = Update("90.0.0", "Mac", None, None)
        p = self.show_review(identity="", needs_verification=True, issue="ตรวจประเภทบัญชี",
                             session_review=dict(token="", reason="", blocked="ตรวจบัญชีเดิม"))
        p.tabs.setCurrentWidget(p.update_page)
        before = deepcopy(p.state)
        with (patch("panel.threading.Thread") as thread, patch("panel.updates.check", return_value=("available", release)),
              patch("panel.question", return_value=True) as ask, patch("panel.updates.install_update") as install,
              patch("panel.QApplication.quit") as quit_app, patch("panel.tunnel.launch") as launch):
            self.assertTrue(p.download.isHidden())
            p.check.click()
            thread.return_value.start.assert_called_once()
            thread.call_args.kwargs["target"]()
            self.assertFalse(p.download.isHidden())
            self.assertTrue(p.download.isEnabled())
            self.assertEqual(p.download.text(), "อัปเดตและเปิดใหม่")
            self.assertFalse(p.update_hint.isHidden())
            self.assertIn("MT5 จะยังอยู่", p.update_hint.text())
            self.assertFalse(p.start.isEnabled() or p.record.isEnabled() or p.review.isEnabled())
            p.download.click()
            p.download.click()
            ask.assert_called_once()
            self.assertIn("ยังต้องตรวจรายการค้างใน MT5", ask.call_args.args[2])
            self.assertTrue(p.installing)
            self.assertEqual(thread.return_value.start.call_count, 2)
            thread.call_args.kwargs["target"]()
            install.assert_called_once_with(release)
            quit_app.assert_called_once()
            launch.assert_not_called()
        self.assertEqual(p.state, before)
        p.send.assert_not_called()

    def test_pending_management_update_cancel_and_recheck_before_install(self):
        from update_kit import Update
        p = self.show_review(mode="stopped", session_review=None, management_review=dict(receipt=1, label="CANCEL"))
        p.update_result("available", Update("90.0.0", "Mac", None, None))

        def receiver_started(*args):
            p.state["health"] = "record-only"
            return True

        with patch("panel.threading.Thread") as thread:
            with patch("panel.question", return_value=False) as ask:
                p.download.click()
                ask.assert_called_once()
                self.assertIn("ยังต้องตรวจรายการค้างใน MT5", ask.call_args.args[2])
            for phase, agent in (("reviewing", None), ("idle", Mock())):
                with patch.object(p, "phase", phase), patch.object(p, "agent", agent):
                    p.render()
                    self.assertFalse(p.download.isEnabled())
            p.render()
            self.assertTrue(p.download.isEnabled())
            with patch("panel.question", side_effect=receiver_started) as ask:
                p.download.click()
                ask.assert_called_once()
            thread.assert_not_called()
        self.assertFalse(p.installing)
        self.assertEqual(p.state["management_review"], dict(receipt=1, label="CANCEL"))
        p.send.assert_not_called()

    def test_review_blocks_legacy_disk_installer_even_after_download(self):
        from updates import Asset
        p = self.p
        p.update_result("available", Asset("90.0.0", "test.dmg", "", 1, ""))
        self.assertTrue(p.download.isEnabled())
        self.show_review()
        self.assertFalse(p.download.isEnabled())
        self.assertIn("ดิสก์", p.update_hint.text())
        with (patch("panel.threading.Thread") as thread, patch("panel.question") as ask,
              patch("panel.QDesktopServices.openUrl") as open_url):
            p.download_update()
            p.download_result("test.dmg")
            thread.assert_not_called()
            ask.assert_not_called()
            open_url.assert_not_called()

    def test_v2_tabs_and_account_control(self):
        p = self.p
        p.render()
        self.assertEqual([p.tabs.tabText(i) for i in range(4)], ["เริ่มที่นี่", "บัญชี MT5", "TradingView", "อัปเดต"])
        self.assertEqual(p.bind.text(), "ตรวจสอบบัญชี MT5")
        self.assertFalse(p.manage.isEnabled())
        p.bind_demo()
        p.send.assert_called_once_with("account", identity="key")
        self.assertFalse(p.start.isEnabled())

    def test_release_check_preserves_tradingview_tab(self):
        p = self.p
        for release, label in ((None, "อัปเดต"), (Mock(version="2.1.0"), "อัปเดต • 2.1.0"),
                               (None, "อัปเดต")):
            p.tabs.setCurrentWidget(p.tv_page)
            p.update_result("ตรวจรุ่นแล้ว", release)
            self.assertEqual(p.tabs.tabText(p.tabs.indexOf(p.tv_page)), "TradingView")
            self.assertEqual(p.tabs.tabText(p.tabs.indexOf(p.update_page)), label)
            self.assertEqual(p.tabs.currentWidget(), p.tv_page)

    def test_permission_for_one_launch_only(self):
        p = self.p
        p.state["configured"] = True
        p.state["progress"] = dict(fresh=["system","BUY","SELL","BUY STOP","SELL STOP"],count=4,tested=True)
        p.api_identity, p.api_ready = "key", True
        p.render()
        p.manage.setChecked(True)
        p.fallback.setChecked(True)
        with patch("panel.tunnel.launch"), patch("panel.subprocess.Popen"):
            p.start.click()
        self.assertTrue(p.next_manage)
        self.assertTrue(p.next_fallback)
        self.assertFalse(p.fallback.isChecked())
        self.assertFalse(p.manage.isChecked())
        self.assertFalse(p.manage.isEnabled())

    def test_planb_urls_are_separate_and_only_available_in_record_mode(self):
        p = self.p
        p.phase, p.test_id = "record", "current"
        p.state.update(test_id=p.test_id, connected=True)
        p.render()
        self.assertFalse(p.streams.isHidden())
        self.assertFalse(p.stream_hint.isHidden())
        self.assertFalse(p.streams.isChecked())
        with patch("panel.QApplication.clipboard") as clip:
            p.copy.click()
            p.send.assert_called_with("copy")
            self.reply("copy", "https://test.invalid/tv/example")
            clip.return_value.setText.assert_called_once_with("https://test.invalid/tv/example")
            self.assertIn("PlanB", p.note.text())
        p.streams.click()
        with patch("panel.QApplication.clipboard") as clip:
            for version in ("v2","v3"):
                action = "copy_" + version
                getattr(p, action).click()
                p.send.assert_called_with(action)
                url = "https://test.invalid/tv/example/" + version
                self.reply(action, url)
                clip.return_value.setText.assert_called_with(url)
                self.assertIn("V." + version[1], p.note.text())
        p.phase = "idle"
        p.render()
        self.assertTrue(p.streams.isHidden())
        self.assertFalse(p.copy_v2.isEnabled() or p.copy_v3.isEnabled())

    def test_copy_test_requires_quote_for_current_round(self):
        import json
        p = self.p
        p.phase,p.test_id,p.link_identity = "record","current","key"
        p.state.update(test_id=p.test_id, connected=True)
        p.render()
        data = dict(event="TEST",signal_id="current",sent_at="{{timenow}}",
                    entry="3000.15",sl="2994.00",tp="3006.15")
        with patch("panel.QApplication.clipboard") as clip:
            p.message.click()
            p.send.assert_called_once_with("quote_test",identity="key",test_id="current")
            clip.return_value.setText.assert_not_called()
            self.reply("quote_test",data)
            self.assertEqual(json.loads(clip.return_value.setText.call_args.args[0]),data)
            p.test_id = "next"
            self.reply("quote_test",data)
            clip.return_value.setText.assert_called_once()

    def test_confirmation_failure_before_reservation_keeps_probe(self):
        p = self.p
        import time
        p.phase,p.test_id="demo","current"
        p.last = p.last_response = time.time()
        self.reply("demo_once",{"pending": True})
        self.assertEqual((p.phase,p.test_id),("record","current"))
        self.assertFalse(p.buy_copy.isEnabled())

    def test_stale_test_and_wrong_identity(self):
        p = self.p
        p.phase = "record"
        p.test_id = "tv-test-42"
        p.state.update(connected=True, test_id="tv-test-41", test="11:59:00")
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


    def load_rows(self):
        p = self.p
        p.state.update(configured=True, stop_set=True)
        p.render()
        table = p.picker
        p.wizard.account()
        self.assertTrue(table.busy)
        rows = [dict(label="เดโม ••••1234", source="ใช้งานอยู่", suffix="1234", token="", collision=False),
                dict(label="ยังไม่ทราบประเภท ••••8888", source="Navigator", suffix="8888",
                     token="choice", collision=False),
                dict(label="บัญชีจริง ••••7777", source="ตั้งค่าไว้", suffix="7777", token="", collision=True),
                dict(label="ไม่ทราบ ••••7777", source="ประวัติ MT5", suffix="7777", token="", collision=True)]
        table.loaded(dict(request=table.serial, result=dict(identity="key", rows=rows, complete=True, opened=True)))
        return table

    def reply(self, action, result=None, *, error=None):
        import json
        self.p.proc = Mock()
        self.p.proc.canReadLine.side_effect = [True, False]
        reply = dict(error=error) if error else dict(result=result)
        self.p.proc.readLine.return_value = json.dumps(dict(action=action, **reply)).encode()
        self.p.read()

    def test_default_filter_search_collision_refresh_and_cancel(self):
        p = self.p
        t = self.load_rows()
        self.assertEqual(t.grid.rowCount(), 2)
        t.search.setText("77")
        self.assertIn("ไม่พบเลขท้าย", t.hint.text())
        t.include.click()
        self.assertEqual(t.grid.rowCount(), 2)
        t.grid.selectRow(0)
        self.assertFalse(t.switch.isEnabled())
        self.assertIn("เลขท้ายซ้ำ", t.hint.text())
        t.search.setText("88")
        t.grid.selectRow(0)
        with patch("panel.question", return_value=False) as ask:
            t.switch.click()
        self.assertIn("CastleMarket-Server", ask.call_args.args[2])
        self.assertEqual(p.send.call_count, 1)
        serial = t.serial
        t.refresh.click()
        t.loaded(dict(request=serial, result={"rows":[]}))
        self.assertTrue(t.busy)
        self.assertFalse(t.switch.isEnabled())
        self.assertIsNone(t.selected())

    def test_delayed_switch_no_double_submit_recheck_and_history(self):
        p = self.p
        t = self.load_rows()
        p.api_identity, p.api_ready = "key", True
        p.render()
        p.manage.setChecked(True)
        p.results.setText("old history")
        t.grid.selectRow(1)
        with patch("panel.question", return_value=True):
            t.switch.click()
            t.switch.click()
        p.send.assert_called_with("switch_account", token="choice", confirmed=True)
        self.assertEqual(p.send.call_count, 2)
        self.assertFalse(p.start.isEnabled() or p.manage.isChecked() or p.history.isEnabled())
        self.assertFalse(p.results.text() or p.api_identity or p.challenge)
        self.reply("switch_account", "ok")
        self.reply("status", dict(identity="new", real=False, issue="", mode="stopped", account="new",
                                  health="offline", stop_set=True, configured=True, bound=True,
                                  progress=dict(fresh=["system","price"], count=4, tested=True),
                                  counts="", events=[], last="", test="", clock=[1,"ok"]))
        self.assertFalse(p.start.isEnabled())
        p.bind.click()
        self.reply("account", False)
        self.assertTrue(p.start.isEnabled())
        self.assertFalse(p.manage.isEnabled())

    def test_source_changed_in_dialog_and_review_lock(self):
        t = self.load_rows()
        t.grid.selectRow(1)
        p = self.p
        def change(*args):
            p.state["identity"] = "other"
            return True
        with patch("panel.question", side_effect=change):
            t.switch.click()
        self.assertEqual(p.send.call_count, 1)
        p.state.update(identity="key", management_review={"id": 1})
        p.render()
        self.assertFalse(t.switch.isEnabled())
        self.assertFalse(p.preview.isEnabled())

    def test_manual_change_during_live_confirmation_stops(self):
        p = self.p
        p.phase, p.intent, p.challenge = "arming", "key", "pending"
        self.reply("status", dict(p.state, identity="other", active=True))
        self.assertEqual(p.phase, "stopping")
        self.assertFalse(p.challenge)
        p.send.assert_called_once_with("stop")

    def test_refresh_and_switch_are_disabled_during_receive_or_preview(self):
        p = self.p
        t = self.load_rows()
        t.grid.selectRow(1)
        for phase in ("record", "preview", "binding", "arming", "trading", "reviewing"):
            p.phase = phase
            p.render()
            self.assertFalse(t.switch.isEnabled() or t.refresh.isEnabled())
        p.send.assert_called_once()

    def test_small_screen_controls_remain_reachable(self):
        p = self.p
        t = self.load_rows()
        p.resize(620, 650)
        p.show()
        self.app.processEvents()
        self.assertLessEqual(p.height(), 650)
        from PySide6.QtWidgets import QScrollArea
        scroll = p.findChild(QScrollArea)
        scroll.ensureWidgetVisible(t.switch)
        self.assertTrue(t.switch.isVisible() and p.start.isVisible())
        p.hide()


    def test_wizard_partial_steps_skip_and_cancel_start(self):
        p = self.p
        p.state.update(configured=True, progress=dict(times=dict(skip=123), count=1, fresh=["BUY"]))
        p.render()
        self.assertEqual(len(p.wizard.history),7)
        self.assertIn("ข้าม",p.wizard.history[-1][1].text())
        self.assertIn("✓",p.forms[0].text())
        p.wizard.skip.click()
        p.send.assert_called_once_with("skip_demo",identity="key")
        with patch("panel.question",return_value=False), patch("panel.tunnel.launch") as launch:
            p.begin_session(True)
            launch.assert_not_called()

    def test_demo_controls_bound_to_round(self):
        p = self.p
        p.phase = "demo"
        p.wizard.key, p.wizard.identity = "round","key"
        p.state.update(demo=dict(key="other",phase="waiting",message="wrong"))
        p.render()
        self.assertFalse(p.buy_copy.isEnabled() or p.start.isEnabled() or p.preview.isEnabled())
        p.state["demo"].update(key="round")
        p.render()
        self.assertTrue(p.buy_copy.isEnabled() and p.cancel_demo.isEnabled() and p.stop.isEnabled())
        p.state["demo"].update(phase="countdown",left=14)
        p.render()
        self.assertFalse(p.cancel_demo.isEnabled() or p.stop.isEnabled())
        self.assertIn("14",p.proof.text())
        p.close_demo.click()
        p.send.assert_called_once_with("close_demo",key="round",identity="key")

    def test_chart_followup_is_separate_from_entry_and_clears_on_account_change(self):
        p = self.p
        p.render_latest(dict(identity="key", entry="SELL STOP\nไม่เข้าไม้", chart_notice="กราฟแจ้ง FILLED"))
        self.assertIn("FILLED", p.chart_notice.text())
        self.assertFalse(p.chart_notice.isHidden())
        self.assertIn("ไม่เข้าไม้", p.entry_message.text())
        p.render_latest(dict(identity="", issue="changed"))
        self.assertTrue(p.chart_notice.isHidden())
        self.assertFalse(p.chart_notice.text())

    def test_results_separate_history_system_and_entry(self):
        p = self.p
        p.state.update(last="older",entry="18/12 12:00:10  SELL 0.01 ล็อต\nไม่เข้าไม้ • ราคาเกินเกณฑ์\nเสียเปรียบ 201/200 จุด • เกิน 1 จุด",system_issue="tunnel")
        p.render()
        self.assertEqual(p.results.text(), "tunnel")
        self.assertFalse(p.latest.isHidden())
        self.assertIn("SELL", p.entry_title.text())
        self.assertIn("ไม่เข้าไม้", p.entry_message.text())
        self.assertIn("201/200", p.entry_message.text())
        self.assertNotIn("older", p.entry_message.text())
        p.state.update(entry="ยังไม่มีสัญญาณเข้าไม้ในรอบนี้")
        p.render()
        self.assertIn("ยังไม่มีสัญญาณ",p.entry_message.text())
        self.assertNotIn("SELL",p.entry_title.text())
        p.state.update(identity="",issue="changed")
        p.render()
        self.assertTrue(p.latest.isHidden())
        self.assertFalse(p.entry_message.text())

    def test_history_tabs_and_late_response(self):
        p = self.p
        p.state.update(entry="last",last="prior",events=["history"])
        p.render()
        p.show_history()
        dlg = p.history_dialog
        self.assertEqual(p.send.call_args.kwargs["period"], "day")
        stale = p.report_serial
        dlg.tabs.setCurrentIndex(1)
        self.assertEqual(p.send.call_args.kwargs["period"], "week")
        dlg.prev.click()
        self.assertEqual(p.send.call_args.kwargs["offset"],1)
        dlg.display(dict(request=stale,result=dict(body="wrong")))
        self.assertNotIn("wrong",dlg.body.toPlainText())
        dlg.display(dict(request=p.report_serial,result=dict(title="week",totals="3",body="why")))
        self.assertEqual(dlg.body.toPlainText(),"why")
        self.assertEqual(dlg.totals.text(),"3")
        dlg.next.click()
        self.assertEqual(p.send.call_args.kwargs["offset"],0)
        dlg.tabs.setCurrentIndex(2)
        self.assertIn("prior",dlg.body.toPlainText())
        self.assertIn("history",dlg.body.toPlainText())
        p.state.update(identity="changed")
        p.render()
        self.assertIsNone(p.history_dialog)
        self.assertTrue(all(c.args[0]=="report" for c in p.send.call_args_list))

    def test_report_ignores_late_response_and_excludes_identity(self):
        from PySide6.QtWidgets import QPushButton
        p = self.p
        p.phase, p.wizard.previous = "diagnosing","idle"
        msg = dict(request=1,result=dict(identity="key",checked=12,rows=[["Mac","ผ่าน","พร้อม","update"]]))
        p.wizard.report(msg)
        self.assertEqual(p.phase,"diagnosing")
        p.wizard.generation=1
        p.wizard.report(msg)
        dialog=p.wizard.report_dialog
        copy=next(b for b in dialog.findChildren(QPushButton) if "คัดลอก" in b.text())
        with patch("setup_guide.QApplication.clipboard") as clipboard:
            copy.click()
            text=clipboard.return_value.setText.call_args.args[0]
            self.assertNotIn("key",text)
            self.assertIn("พร้อม",text)
            self.assertIn(p.build, text)
        close = next(b for b in dialog.findChildren(QPushButton) if b.text() == "ปิดรายงาน")
        self.assertTrue(close.isDefault())
        close.click()
        self.assertIsNone(p.wizard.report_dialog)


if __name__ == "__main__":
    unittest.main()
