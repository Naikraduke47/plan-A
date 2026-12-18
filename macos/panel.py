"""NONG ZUUS for macOS. Opening the panel never starts a listener or the worker."""
import fcntl
from pathlib import Path
import updates
from install import SUPPORT
import json
import os
import subprocess
import sys
import threading
import time

from PySide6.QtCore import Qt, QProcess, QProcessEnvironment, QTimer, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from distribution import ICON
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QCheckBox, QScrollArea, QTabWidget, QPushButton, QVBoxLayout, QWidget)
from runtime import ENV, ROOT, command, wine_env
import tunnel
from account_table import AccountTable
from setup_guide import Guide, FORMS

LABELS = {"stopped": "หยุดอยู่", "starting": "กำลังเริ่ม", "running": "กำลังทำงาน",
          "confirming": "รอยืนยันบัญชีจริง", "clock-paused": "พักเพื่อตรวจเวลา", "review": "ตรวจประวัติ MT5"}


def question(parent, title, body):
    return QMessageBox.question(parent, title, body, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) == QMessageBox.Yes


def label(text="", style=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setWordWrap(True)
    widget.setStyleSheet(style)
    return widget


def end_process(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


class Panel(QWidget):
    verified = Signal(object, str, str)
    update_ready = Signal(str, object)
    downloaded = Signal(object)


    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"NONG ZUUS   •   {updates.VERSION}")
        self.setMinimumWidth(580)
        self.setStyleSheet("""
            QWidget { background:#f5f7fa; color:#213750; font-size:15px; }
            QTabWidget::pane { border:1px solid #d4dde6; border-radius:9px; }
            QTabBar::tab { border:none; background:transparent; padding:8px 18px; color:#526375; }
            QTabBar::tab:selected { color:#106853; border-bottom:2px solid #106853; font-weight:600; }
            QPushButton { padding:8px 10px; background:white; border:1px solid #d4dde6; border-radius:8px; }
            QPushButton:hover { border-color:#117960; }
            QPushButton:disabled { color:#8896a4; background:#e7edf2; border-color:#e7edf2; }
            QPushButton#start:enabled { background:#106853; color:white; }
            QPushButton#stop:enabled { background:#92252a; color:white; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(9)
        layout.addWidget(label("NONG ZUUS.     /     GOLD", "font-weight:700; color:#14715c;"))
        self.head = label("กำลังตรวจเครื่อง…", "font-weight:700; font-size:27px;")
        self.account = label()
        self.note = label("", "color:#8d4827;")
        self.info = label()
        self.results = label()
        for row in (self.head, self.account, self.note, self.info, self.results):
            layout.addWidget(row)
        self.tabs = QTabWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(173)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(self.tabs)
        layout.addWidget(scroll, 1)
        self.history_dialog = None
        self.check_required = False

        def tab(name):
            page = QWidget()
            self.tabs.addTab(page, name)
            box = QVBoxLayout(page)
            box.setContentsMargins(14, 12, 14, 12)
            box.setSpacing(8)
            return box

        def buttons(box, *items):
            row = QHBoxLayout()
            for name, caption, callback in items:
                button = QPushButton(caption)
                button.setObjectName(name)
                button.clicked.connect(callback)
                button.setEnabled(False)
                row.addWidget(button)
                setattr(self, name, button)
            box.addLayout(row)

        account = tab("บัญชี MT5")
        self.account_page = self.tabs.widget(0)
        self.picker = AccountTable(self)
        account.addWidget(self.picker)
        self.wizard = Guide(self, question)
        self.tabs.insertTab(0, self.wizard, "เริ่มที่นี่")
        self.tabs.setCurrentIndex(0)
        self.tabs.currentChanged.connect(lambda _:self.picker.scan() if self.tabs.currentWidget() == self.account_page else None)
        buttons(account, ("bind", "ผูกเดโม", self.bind_demo), ("preview", "ซ้อม 4 ฟอร์ม", lambda:self.rehearse()),
                ("mt5", "เปิด MT5", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile("/Applications/MetaTrader 5.app"))))
        buttons(account, *((f"form{i}", form, lambda _, name=form:self.rehearse(name.lower().replace(" ","-")))
                           for i, form in enumerate(FORMS)))
        self.forms = [getattr(self, f"form{i}") for i in range(4)]
        self.manage = QCheckBox("ใช้ CANCEL และ BREAKEVEN เฉพาะการเริ่มครั้งถัดไป")
        self.manage.toggled.connect(self.render)
        account.addWidget(self.manage)
        self.api = label("ตรวจสอบบัญชี MT5 เพื่อดูสิทธิ์จัดการผ่าน API")
        account.addWidget(self.api)
        account.addStretch()

        tv = tab("TradingView")
        self.tv_page = self.tabs.widget(2)
        buttons(tv, ("chrome", "เปิดใน Chrome", self.open_chart), ("token", "ตั้งค่า ngrok", self.set_token),
                ("record", "รับเพื่อบันทึก", lambda: self.begin_session(False)))
        buttons(tv, ("copy", "คัดลอก Webhook", lambda: self.send("copy")),
                ("message", "คัดลอกข้อความ TEST", self.copy_test), ("probe", "ตรวจผล TEST", self.check_test))
        self.proof = label()
        tv.addWidget(self.proof)
        buttons(tv, ("end_test", "ปิดตัวรับทดสอบ", self.halt))
        buttons(tv, ("demo_start", "ยืนยันเดโม BUY 0.01", self.wizard.demo_start),
                ("buy_copy", "คัดลอก BUY SIGNAL", self.wizard.copy_buy))
        buttons(tv, ("cancel_demo", "ยกเลิกการรอ", lambda:self.wizard.control("cancel_demo")),
                ("close_demo", "เสร็จสิ้นและปิดไม้ทดสอบ", lambda:self.wizard.control("close_demo")))
        tv.addWidget(label("ตั้ง Price Alert แบบ Once only • เปิดเฉพาะ Webhook URL • ตรวจ Trade และ History ก่อนออก"))
        tv.addStretch()

        version = tab("อัปเดต")
        self.update_page = self.tabs.widget(3)
        version.addWidget(label(f"NONG ZUUS สำหรับ Mac   •   รุ่นที่ติดตั้ง {updates.VERSION}", "font-weight:600;"))
        self.release_status = label("กำลังตรวจ GitHub Releases…")
        version.addWidget(self.release_status)
        buttons(version, ("check", "ตรวจรุ่นใหม่", self.check_updates),
                ("download", "ดาวน์โหลด", self.download_update),
                ("releases", "GitHub Releases", lambda: QDesktopServices.openUrl(QUrl(updates.PAGE))))
        version.addWidget(label("ตรวจเฉพาะรุ่นเผยแพร่สำหรับ Mac • โค้ดใน main อาจใหม่กว่า Release", "font-size:13px;"))
        version.addStretch()
        self.available_release = None
        self.updating = False
        self.update_ready.connect(self.update_result)
        self.downloaded.connect(self.download_result)
        self.test_id = self.api_identity = ""
        self.api_ready = None
        self.next_manage = False
        self.request_identity = ""
        buttons(layout, ("start", "เริ่มทำงาน", lambda: self.begin_session(True)), ("stop", "หยุดทำงาน", self.request_stop))
        buttons(layout, ("inspect_button", "ตรวจระบบ", self.wizard.inspect),
                ("settings", "ตั้งค่า / เปลี่ยนบัญชี", self.wizard.account),
                ("back", "เริ่มที่นี่", lambda:self.tabs.setCurrentIndex(0)))
        buttons(layout, ("history", "ประวัติและขอความช่วยเหลือ", self.show_history),
                ("guide", "คู่มือ", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(ROOT / "macos/README.md")))))
        layout.addWidget(label("การหยุดบอทจะไม่ปิดไม้เดิมหรือยกเลิก Pending ตรวจแท็บ Trade ใน MT5 เสมอ",
                               "font-size:13px; color:#536779;"))
        self.resize(656, min(920, self.screen().availableGeometry().height() - 58))
        self.proc = self.agent = self.awake = None
        self.state = {}
        self.verified.connect(self.link)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.spawn()

    def open_chart(self):
        if subprocess.run(["/usr/bin/open", "-b", "com.google.Chrome",
                           "https://www.tradingview.com/chart/"]).returncode:
            self.note.setText("เปิด Google Chrome ไม่ได้ กรุณาตรวจการติดตั้ง")

    def copy_test(self):
        if self.phase == "record" and self.test_id:
            data = {"event": "TEST", "signal_id": self.test_id, "sent_at": "{{timenow}}"}
            QApplication.clipboard().setText(json.dumps(data, separators=(",", ":")))
            self.note.setText("วางใน Message • เลือก Once only และเปิดเฉพาะ Webhook URL แล้วตรวจผล TEST")

    def check_test(self):
        if self.phase == "record":
            self.send("status")

    def check_updates(self):
        if self.updating:
            return
        self.updating = True
        self.release_status.setText("กำลังตรวจ GitHub Releases…")
        self.render()
        def run():
            self.update_ready.emit(*updates.check())
        threading.Thread(target=run, daemon=True).start()

    def update_result(self, message, release):
        self.updating = False
        self.available_release = release
        self.release_status.setText(message)
        label = f"อัปเดต • {release.version}" if release else "อัปเดต"
        self.tabs.setTabText(self.tabs.indexOf(self.update_page), label)
        self.render()

    def download_update(self):
        if not self.available_release or self.updating or self.phase != "idle" or self.state.get("health") != "offline":
            return
        asset = self.available_release
        self.updating = True
        self.release_status.setText("กำลังตรวจขนาด SHA-256 และลายเซ็นของตัวติดตั้ง…")
        self.render()
        def run():
            try:
                path = updates.download(asset, Path.home() / "Downloads" / "NONG ZUUS" / asset.version)
            except (OSError, ValueError, subprocess.SubprocessError):
                path = None
            self.downloaded.emit(path)
        threading.Thread(target=run, daemon=True).start()

    def download_result(self, path):
        self.updating = False
        self.render()
        if not path:
            self.release_status.setText("ดาวน์โหลดหรือตรวจสอบไฟล์ไม่ผ่าน ไม่ได้เปิดตัวติดตั้ง")
            return
        self.release_status.setText("ตรวจไฟล์แล้ว • บันทึกใน Downloads/NONG ZUUS")
        if self.phase == "idle" and self.state.get("health") == "offline" and question(
                self, "อัปเดต NONG ZUUS", f"ออกจากแอปแล้วเปิดดิสก์ติดตั้งรุ่น {self.available_release.version} หรือไม่?"):
            if self.phase == "idle" and self.state.get("health") == "offline":
                if QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                    self.close()

    def spawn(self):
        self.phase = "idle"
        self.intent = self.challenge = self.address = ""
        self.test_id = self.api_identity = ""
        self.api_ready = None
        self.next_manage = False
        self.manage.setChecked(False)
        self.waiting = False
        self.state = {}
        self.picker.reset()
        self.last = time.time()
        self.last_response = self.last
        self.proc = QProcess(self)
        env = QProcessEnvironment()
        for k, v in wine_env().items():
            env.insert(k, v)
        self.proc.setProcessEnvironment(env)
        self.proc.setWorkingDirectory(str(ROOT))
        self.proc.readyReadStandardOutput.connect(self.read)
        self.proc.setStandardErrorFile(QProcess.nullDevice())
        self.proc.finished.connect(self.finished)
        self.proc.errorOccurred.connect(self.failed)
        args = command("-m", "bridge")
        self.proc.started.connect(self.tick)
        self.proc.start(args[0], args[1:])
        self.render()

    def send(self, action, **kwargs):
        data = json.dumps(dict(action=action, **kwargs)) + "\n"
        self.proc.write(data.encode("ascii"))

    def tick(self):
        now = time.time()
        if self.phase in ("stopping", "error"):
            return
        if self.phase == "demo" and self.agent and self.agent.poll() is not None and self.cancel_demo.isEnabled():
            self.wizard.control("cancel_demo")
        if self.phase in ("linking", "record", "arming", "trading"):
            if now - self.last_response > 12:
                self.problem("ไม่ได้รับสถานะล่าสุดจาก MT5 กรุณาตรวจสอบ")
                return
            if (not -1 <= now - self.last < 12 or (self.agent and self.agent.poll() is not None)
                    or (self.awake and self.awake.poll() is not None)):
                self.halt()
                self.note.setText("การเชื่อมต่อขาดหรือเครื่องพัก ตรวจ MT5 ก่อนเริ่มใหม่")
                return
        self.last = now
        if not self.waiting and self.phase not in ("preview", "binding", "switching", "reviewing"):
            self.waiting = True
            self.send("status")

    def read(self):
        while self.proc.canReadLine():
            raw = bytes(self.proc.readLine())
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if self.phase == "stopping":
                continue
            action = msg["action"]
            if action == "status":
                self.waiting = False
                self.last_response = time.time()
            if action == "diagnose":
                self.wizard.report(msg)
                continue
            if action == "list_accounts":
                self.picker.loaded(msg)
                continue
            if action == "switch_account":
                self.phase = "idle"
                self.state = {}
                self.note.setText(msg.get("error") or msg["result"])
                self.render()
                self.tick()
                continue
            if "error" in msg:
                self.problem(msg["error"])
                continue
            result = msg["result"]
            if action == "status":
                if self.phase == "switching":
                    continue
                old = self.state
                self.state = result
                if self.phase == "demo":
                    self.wizard.finish(result.get("demo") or {})
                if self.phase == "record" and self.test_id != result.get("test_id"):
                    self.note.setText("รหัส TEST หมดอายุหรือข้อมูลเปลี่ยน • เปิดตัวรับใหม่")
                    self.halt()
                    continue
                if old.get("identity") != result["identity"] and getattr(self.wizard,"report_dialog",None):
                    self.wizard.report_dialog.reject()
                if (not old or old.get("identity") != result["identity"] or result.get("stale_list")
                        or old.get("bound") != result["bound"] or old.get("health") != result["health"]):
                    self.picker.reset()
                    if self.history_dialog:
                        self.history_dialog.reject()
                    if old and old.get("identity") != result["identity"]:
                        self.check_required = True
                        self.challenge = ""
                        self.manage.setChecked(False)
                        if self.phase == "idle":
                            self.note.setText("บัญชีเปลี่ยน • กดตรวจสอบบัญชี MT5 ก่อนเริ่ม")
                    self.picker.scan()
                if self.api_identity != result["identity"] or result["issue"]:
                    self.api_identity, self.api_ready = "", None
                    self.manage.setChecked(False)
                if self.phase in ("arming", "trading") and (self.intent != result["identity"] or result["issue"]):
                    self.problem("บัญชีเปลี่ยน ตรวจ MT5 ก่อนเริ่มรอบใหม่")
                    continue
                if self.phase in ("arming", "trading"):
                    if not result["active"]:
                        self.problem(result["failure"] or "หยุดแล้ว กรุณาตรวจสถานะใน MT5")
                        continue
                    if result["mode"] == "running":
                        self.phase = "trading"
                    if result["challenge"] and result["challenge"] != self.challenge:
                        self.challenge = result["challenge"]
                        QTimer.singleShot(0, self.confirm_real)
            elif action == "demo_once":
                self.wizard.key = result
                self.tabs.setCurrentWidget(self.tv_page)
                self.test_id = ""
                self.tick()
            elif action == "skip_demo":
                self.note.setText(result)
                if self.phase == "record":
                    self.halt()
                self.tabs.setCurrentIndex(0)
            elif action == "account":
                self.phase = "idle"
                if self.request_identity != self.state.get("identity"):
                    self.problem("บัญชีเปลี่ยน กดตรวจสอบบัญชี MT5 อีกครั้ง")
                    continue
                self.check_required = False
                self.api_identity = self.request_identity
                self.api_ready = result
                self.note.setText("ตรวจบัญชีแล้ว • " + self.state["account"])
                self.tick()
            elif action in ("preview", "bind", "review_management"):
                self.phase = "idle"
                self.note.setText("ผูกบัญชีเดโมแล้ว" if action == "bind" else result)
                self.tick()
            elif action == "receive":
                agent = self.agent
                def check():
                    try:
                        self.verified.emit(agent, tunnel.verify(agent), "")
                    except Exception as exc:
                        self.verified.emit(agent, "", str(exc))
                threading.Thread(target=check, daemon=True).start()
            elif action == "link":
                if self.intent:
                    self.send("start", identity=self.intent, manage=self.next_manage)
                else:
                    self.test_id = result
                    self.phase = "record"
                    self.note.setText("ตรวจ HTTPS ผ่านแล้ว คัดลอก Webhook ไปยัง TradingView เพื่อส่ง TEST")
            elif action == "start":
                self.phase = "arming"
            elif action == "copy":
                QApplication.clipboard().setText(result)
                self.note.setText("คัดลอก URL ส่วนตัวแล้ว ใช้ในช่อง Webhook ของ TradingView เท่านั้น")
            self.render()

    def render(self):
        s = self.state
        idle = self.phase == "idle" and bool(s) and s.get("health") == "offline"
        running = self.phase in ("arming", "trading")
        self.picker.controls()
        self.settings.setEnabled(True)
        self.back.setEnabled(True)
        self.mt5.setEnabled(idle)
        self.guide.setEnabled(True)
        self.history.setEnabled(bool(s))
        self.token.setEnabled(idle)
        self.bind.setEnabled(bool(idle))
        self.bind.setText("ตรวจสอบบัญชี MT5" if s.get("bound") else "ผูกเดโม")
        self.manage.setEnabled(bool(idle and not s["issue"] and self.api_ready
                                     and self.api_identity == s["identity"]))
        self.api.setText("สิทธิ์ MT5 API พร้อมสำหรับบัญชีนี้" if self.api_ready else
                         "MT5 API ไม่อนุญาตให้จัดการอัตโนมัติ • แอปไม่ได้เปลี่ยนสิทธิ์" if self.api_ready is False
                         else "กดตรวจสอบบัญชี MT5 เพื่อดูสิทธิ์จัดการผ่าน API")
        self.chrome.setEnabled(True)
        self.check.setEnabled(not self.updating)
        self.download.setEnabled(bool(idle and not self.updating and self.available_release))
        self.releases.setEnabled(True)
        recording = self.phase == "record" and bool(self.test_id)
        self.message.setEnabled(recording)
        self.probe.setEnabled(recording)
        self.end_test.setEnabled(self.phase == "record")
        if recording:
            stamp = s.get("test") if self.test_id == s.get("test_id") else ""
            self.proof.setText((f"รับ TEST รอบนี้แล้ว {stamp} • เทียบ Alert Log ก่อนยืนยันเดโมหรือปิดตัวรับ" if stamp
                                else "รอ TEST รอบนี้ • ตรวจ URL และ Message ใน Alert Log") + "\n" + self.test_id)
        else:
            self.proof.setText("กดรับเพื่อบันทึก แล้วคัดลอก URL และข้อความแยกกัน • ไม่ส่งออเดอร์")
        self.preview.setEnabled(bool(idle and not s["issue"] and not s["real"] and
                                     not s.get("management_review") and s.get("mode") == "stopped"))
        self.record.setEnabled(idle)
        self.copy.setEnabled(self.phase == "record")
        review = s.get("management_review")
        self.start.setText("ตรวจผลจัดการไม้" if review else "เริ่มทำงาน")
        self.start.setEnabled(bool(idle and not s["issue"] and s["identity"] and
                                   (review or (not self.check_required and s.get("mode") == "stopped"
                                    and s["configured"] and s["clock"] and s["clock"][0] == 1))))
        self.stop.setEnabled(self.phase in ("linking", "record", "arming", "trading") or (self.phase=="diagnosing" and self.agent is not None))
        self.wizard.render()
        headings = {"diagnosing":"กำลังตรวจระบบ…", "demo":"ทดสอบเดโมหนึ่งไม้","switching":"กำลังสลับบัญชีใน MT5…", "linking":"กำลังตรวจ HTTPS…", "record":"บันทึกอย่างเดียว", "arming":"ตรวจบัญชีก่อนเริ่ม",
                    "binding":"กำลังตรวจบัญชี MT5…" if s.get("bound") else "กำลังผูกบัญชีเดโม…", "preview":"กำลังซ้อม ไม่ส่งคำสั่ง", "stopping":"กำลังหยุด…",
                    "error":"ตรวจการเชื่อมต่อไม่ได้"}
        self.head.setText(headings.get(self.phase, LABELS.get(s.get("mode"), "กำลังตรวจเครื่อง…")))
        if idle and not self.note.text() and not s["configured"]:
            self.note.setText("เริ่มที่นี่ • ตรวจระบบ บัญชี และซ้อมก่อนตั้งค่า ngrok")
        if not s:
            return
        self.account.setText(s["account"] + "    /    CastleMarket-Server\n" + (s["issue"] or "GOLD   •   Hedging"))
        check = s["clock"][1] if s["clock"] else "กำลังตรวจเวลา…"
        connection = "เชื่อมแล้ว" if self.phase in ("record","trading","demo") else "ปิดอยู่" if s["configured"] else "ยังไม่ได้ตั้งค่า"
        management = "เปิด" if running and self.next_manage else "เปิดรอบถัดไป" if self.manage.isChecked() else "ปิด"
        self.info.setText(f"{check}     •     Webhook {connection}\nCANCEL / BREAKEVEN   {management}")
        entry = s.get("entry","").replace("\n", " • ")
        order = s["last"].replace("\n"," • ")
        self.results.setText("\n".join(filter(None, [s["counts"], s.get("system_issue"),
            "ผลเข้าไม้ล่าสุด • " + entry if entry else "", "ไม้สำเร็จล่าสุด • " + order if order else ""])))
        if running and s["real"]:
            self.note.setText("บัญชีเงินจริง • ตรวจขนาดล็อตและรายการใน MT5")

    def confirm_switch(self):
        row = self.picker.selected()
        if not row or not self.picker.switch.isEnabled():
            return
        source = self.state["identity"]
        generation = self.picker.serial
        prompt = (f"จาก {self.state['account']}\nไปยัง {row['label']} • CastleMarket-Server\n\n"
                  "ปลายทางอาจเป็นบัญชีเงินจริง ไม้เดิมและ Pending ยังมีผล\n"
                  "บอทจะยังหยุดอยู่ การเริ่มเทรดต้องยืนยันแยกต่างหาก\n\nยืนยันสลับบัญชีใน MT5 หรือไม่?")
        if not question(self, "ยืนยันสลับบัญชี", prompt):
            return
        if (not self.picker.switch.isEnabled() or self.state.get("identity") != source
                or generation != self.picker.serial or row != self.picker.selected()):
            self.note.setText("บัญชีเปลี่ยน กรุณารีเฟรชแล้วเลือกใหม่")
            return
        self.phase = "switching"
        self.check_required = True
        self.request_identity = self.api_identity = self.challenge = self.intent = ""
        self.api_ready = None
        self.next_manage = False
        self.manage.setChecked(False)
        self.picker.reset()
        self.state = {}
        self.results.clear()
        self.account.setText("กำลังตรวจบัญชีปลายทาง")
        self.info.clear()
        self.note.clear()
        self.render()
        self.send("switch_account", token=row["token"], confirmed=True)

    def bind_demo(self):
        if self.state.get("bound"):
            if self.state["issue"] or not self.state["identity"]:
                self.note.setText(self.state["issue"] or "ตรวจสอบบัญชีใน MT5")
                return
            self.manage.setChecked(False)
            self.api_ready = None
            self.note.clear()
            self.check_required = True
            self.request_identity = self.state["identity"]
            self.phase = "binding"
            self.render()
            self.send("account", identity=self.request_identity)
            return
        if question(self, "ผูกเดโม", "ผูกบัญชีเดโม Castle Market ที่เปิดใน MT5 สำหรับซ้อมฟอร์มหรือไม่?"):
            self.phase = "binding"
            self.render()
            self.send("bind")

    def rehearse(self, kind="all"):
        if not self.preview.isEnabled():
            return
        self.phase = "preview"
        self.note.setText("อย่าเปลี่ยนหน้าต่างหรือแก้ค่าในฟอร์มระหว่างซ้อม")
        self.render()
        self.send("preview", identity=self.state["identity"], kind=kind)

    def set_token(self):
        token, ok = QInputDialog.getText(self, "ngrok • บันทึกใน Keychain ของ Mac",
                                         "วาง Authtoken จาก dashboard.ngrok.com", QLineEdit.Password)
        if ok:
            try:
                tunnel.save_token(token.strip())
                self.note.setText("บันทึกใน Keychain แล้ว กดรับเพื่อบันทึกเพื่อตรวจ HTTPS")
            except Exception:
                self.note.setText("บันทึกไม่ได้ ตรวจ Authtoken และสิทธิ์ Keychain")

    def begin_session(self, trade):
        if self.phase != "idle" or self.state.get("health") != "offline":
            return
        if trade and not self.start.isEnabled():
            return
        review = self.state.get("management_review")
        if trade and review:
            identity = self.state["identity"]
            if question(self, "ตรวจผลจัดการไม้", self.state["account"] + "\n" + review["label"] +
                        "\nตรวจ Trade และ History แล้วใช่ไหม? ยืนยันเพื่อบันทึกเท่านั้น บอทยังหยุดอยู่"):
                if self.phase == "idle" and self.state.get("identity") == identity and self.state.get("management_review") == review:
                    self.phase = "reviewing"
                    self.render()
                    self.send("review_management", identity=identity, review=review)
            return
        if trade:
            identity = self.state["identity"]
            fresh = self.state.get("progress",{}).get("fresh",[])
            if "system" not in fresh or any(f not in fresh for f in FORMS):
                if not question(self, "ตรวจความพร้อม", "ยังไม่มีผลตรวจระบบหรือผลซ้อมเดโมครบใน 24 ชั่วโมง"
                                "\nควรตรวจระบบก่อน ต้องการเริ่มต่อหรือไม่?"):
                    return
                if not self.start.isEnabled() or identity != self.state.get("identity") or self.state.get("management_review"):
                    return
        self.intent = self.state["identity"] if trade else ""
        self.next_manage = bool(trade and self.manage.isChecked() and self.manage.isEnabled()
                                and self.api_identity == self.intent)
        self.manage.setChecked(False)
        if trade and self.state["mode"] == "review" and not question(
                self, "ตรวจ MT5", "ตรวจประวัติและรายการที่ยังไม่ทราบผลใน MT5 แล้ว ต้องการเริ่มรอบใหม่หรือไม่?"):
            return
        try:
            self.agent = tunnel.launch()
            self.awake = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])
        except Exception as exc:
            end_process(self.agent)
            self.agent = None
            self.note.setText(str(exc) if isinstance(exc, RuntimeError) else "เปิด ngrok ไม่ได้ ตรวจการติดตั้ง")
            return
        self.phase = "linking"
        self.last = self.last_response = time.time()
        self.note.clear()
        self.render()
        self.send("receive")

    def link(self, agent, url, error):
        if self.phase != "linking" or self.agent is not agent:
            return
        if error:
            self.problem(error)
            return
        self.address = url
        self.send("link", public=url, save=not self.intent)

    def confirm_real(self):
        challenge = self.challenge
        if not challenge or self.phase != "arming":
            return
        dialog = QMessageBox(QMessageBox.Warning, "ยืนยันบัญชีเงินจริง",
                             f"{self.state['account']}  /  CastleMarket-Server  /  GOLD\n"
                             "บอทจะส่งออเดอร์อัตโนมัติและอาจทำให้สูญเสียเงินได้\n"
                             "แต่ละสัญญาณใหม่เปิดเพิ่มได้ แม้มีไม้บอท ไม้มือ หรือ Pending ค้างอยู่\n"
                             f"จัดการ CANCEL / BREAKEVEN {'เปิด' if self.next_manage else 'ปิด'}\n"
                             "ตรวจล็อตใน Alert แล้วยืนยันเฉพาะรอบนี้ภายใน 90 วินาที",
                             QMessageBox.Yes | QMessageBox.No, self)
        dialog.setDefaultButton(QMessageBox.No)
        timer = QTimer(dialog)
        timer.timeout.connect(dialog.reject)
        timer.start(90000)
        accepted = dialog.exec() == QMessageBox.Yes
        timer.stop()
        if self.phase == "arming" and self.challenge == challenge and self.intent == self.state.get("identity"):
            if accepted:
                self.send("approve", challenge=challenge)
            else:
                self.halt()

    def show_history(self):
        s = self.state
        dialog = QMessageBox(self)
        self.history_dialog = dialog
        dialog.setWindowTitle("ประวัติในบัญชีนี้")
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText("\n".join(filter(None, [s.get("entry"),s.get("entry_prices"),
                       s.get("system_issue"), *s["events"][:8]])) or "ยังไม่มีรายการในบัญชีนี้")
        copy = dialog.addButton("คัดลอกข้อความขอความช่วยเหลือ", QMessageBox.ActionRole)
        dialog.addButton(QMessageBox.Close)
        dialog.exec()
        self.history_dialog = None
        if dialog.clickedButton() == copy and s["identity"] == self.state.get("identity"):
            QApplication.clipboard().setText(s["help"])

    def problem(self, message):
        self.note.setText(message)
        if self.phase in ("preview", "binding", "reviewing", "idle"):
            self.phase = "idle"
            self.render()
        else:
            self.halt()

    def release(self):
        end_process(self.agent)
        end_process(self.awake)
        self.agent = self.awake = None

    def request_stop(self):
        if self.phase == "demo":
            self.wizard.control("cancel_demo")
        else:
            self.halt()

    def halt(self):
        if self.phase == "stopping":
            return
        self.wizard.generation += 1
        self.phase = "stopping"
        if self.note.text().startswith(("ตรวจ HTTPS ผ่าน", "คัดลอก URL", "วางใน Message", "บัญชีเงินจริง")):
            self.note.clear()
        self.render()
        self.send("stop")
        self.proc.closeWriteChannel()
        self.release()

    def failed(self, error):
        if error == QProcess.FailedToStart:
            self.phase = "error"
            self.note.setText("เปิด Wine ไม่ได้ กรุณาตรวจการติดตั้ง MetaTrader 5")
            self.render()

    def finished(self, code, status):
        self.release()
        self.proc.deleteLater()
        if self.phase == "stopping" and code == 0:
            self.spawn()
        else:
            self.phase = "error"
            self.note.setText("การเชื่อมต่อกับ Wine สิ้นสุด ตรวจ MT5 และเปิดแอปใหม่")
            self.render()

    def closeEvent(self, event):
        if self.phase not in ("idle", "error"):
            event.ignore()
            self.showMinimized()
        else:
            event.accept()

    def shutdown(self):
        self.timer.stop()
        if self.phase != "error":
            self.phase = "quitting"
            self.proc.finished.disconnect(self.finished)
            self.proc.closeWriteChannel()
            self.release()
            self.proc.waitForFinished(30000)


def main():
    os.umask(0o077)
    app = QApplication(sys.argv)
    app.setApplicationName("NONG ZUUS")
    app.setWindowIcon(QIcon(str(ROOT / "macos" / ICON)))
    SUPPORT.mkdir(mode=0o700, parents=True, exist_ok=True)
    global_guard = (SUPPORT / "panel.lock").open("a")
    guard = (ENV / "panel.lock").open("a")
    try:
        fcntl.flock(global_guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        QMessageBox.information(None, "NONG ZUUS", "เปิดอยู่แล้ว ดูหน้าต่าง NONG ZUUS ที่ Dock")
        return
    try:
        wine_env()
    except RuntimeError as exc:
        QMessageBox.warning(None, "NONG ZUUS", str(exc))
        return
    panel = Panel()
    if "--settings" in sys.argv:
        panel.tabs.setCurrentIndex(0)
    panel.show()
    panel.check_updates()
    app.aboutToQuit.connect(panel.shutdown)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
