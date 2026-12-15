"""NONG ZUUS for macOS. Opening the panel never starts a listener or the worker."""
import fcntl
import json
import os
import subprocess
import sys
import threading
import time

from PySide6.QtCore import Qt, QProcess, QProcessEnvironment, QTimer, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)
from runtime import ENV, ROOT, command, wine_env
import tunnel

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

    def __init__(self):
        super().__init__()
        self.setWindowTitle("NONG ZUUS")
        self.setMinimumWidth(490)
        self.setStyleSheet("""
            QWidget { background:#f5f7fa; color:#213750; font-size:15px; }
            QPushButton { padding:9px 14px; background:white; border:1px solid #d4dde6; border-radius:8px; }
            QPushButton:hover { border-color:#117960; }
            QPushButton:disabled { color:#8896a4; background:#e7edf2; border-color:#e7edf2; }
            QPushButton#start:enabled { background:#106853; color:white; }
            QPushButton#stop:enabled { background:#92252a; color:white; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(12)
        layout.addWidget(label("NONG ZUUS.     /     GOLD", "font-weight:700; color:#14715c;"))
        self.head = label("กำลังตรวจเครื่อง…", "font-weight:700; font-size:27px;")
        self.account = label()
        self.note = label("", "color:#8d4827;")
        self.info = label()
        self.results = label()
        for row in (self.head, self.account, self.note, self.info, self.results):
            layout.addWidget(row)
        layout.addStretch()

        def buttons(*items):
            row = QHBoxLayout()
            for name, caption, callback in items:
                button = QPushButton(caption)
                button.setObjectName(name)
                button.clicked.connect(callback)
                button.setEnabled(False)
                row.addWidget(button)
                setattr(self, name, button)
            layout.addLayout(row)

        buttons(("bind", "ผูกเดโม", self.bind_demo), ("preview", "ซ้อม 4 ฟอร์ม", self.rehearse),
                ("mt5", "เปิด MT5", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile("/Applications/MetaTrader 5.app"))))
        buttons(("token", "ตั้งค่า ngrok", self.set_token), ("record", "รับเพื่อบันทึก", lambda: self.connect(False)),
                ("copy", "คัดลอก Webhook", lambda: self.send("copy")))
        buttons(("start", "เริ่มทำงาน", lambda: self.connect(True)), ("stop", "หยุดทำงาน", self.halt))
        buttons(("history", "ประวัติและขอความช่วยเหลือ", self.show_history),
                ("guide", "คู่มือ", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(ROOT / "macos/README.md")))))
        layout.addWidget(label("การหยุดบอทจะไม่ปิดไม้เดิมหรือยกเลิก Pending ตรวจแท็บ Trade ใน MT5 เสมอ",
                               "font-size:13px; color:#536779;"))
        self.resize(535, 550)
        self.proc = self.agent = self.awake = None
        self.state = {}
        self.verified.connect(self.link)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.spawn()

    def spawn(self):
        self.phase = "idle"
        self.intent = self.challenge = self.address = ""
        self.waiting = False
        self.state = {}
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
        if not self.waiting and self.phase not in ("preview", "binding"):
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
            if "error" in msg:
                self.problem(msg["error"])
                continue
            result = msg["result"]
            if action == "status":
                self.state = result
                if self.phase in ("arming", "trading"):
                    if not result["active"]:
                        self.problem(result["failure"] or "หยุดแล้ว กรุณาตรวจสถานะใน MT5")
                        continue
                    if result["mode"] == "running":
                        self.phase = "trading"
                    if result["challenge"] and result["challenge"] != self.challenge:
                        self.challenge = result["challenge"]
                        QTimer.singleShot(0, self.confirm_real)
            elif action in ("preview", "bind"):
                self.phase = "idle"
                self.note.setText(result if action == "preview" else "ผูกบัญชีเดโมแล้ว")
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
                    self.send("start", identity=self.intent)
                else:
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
        self.mt5.setEnabled(idle)
        self.guide.setEnabled(True)
        self.history.setEnabled(bool(s))
        self.token.setEnabled(idle)
        self.bind.setEnabled(idle and not s["bound"])
        self.preview.setEnabled(idle and not s["issue"] and not s["real"])
        self.record.setEnabled(idle)
        self.copy.setEnabled(self.phase == "record")
        self.start.setEnabled(bool(idle and not s["issue"] and s["identity"] and s["configured"]
                                   and s["clock"] and s["clock"][0] == 1))
        self.stop.setEnabled(self.phase in ("linking", "record", "arming", "trading"))
        headings = {"linking":"กำลังตรวจ HTTPS…", "record":"บันทึกอย่างเดียว", "arming":"ตรวจบัญชีก่อนเริ่ม",
                    "binding":"กำลังผูกบัญชีเดโม…", "preview":"กำลังซ้อม ไม่ส่งคำสั่ง", "stopping":"กำลังหยุด…",
                    "error":"ตรวจการเชื่อมต่อไม่ได้"}
        self.head.setText(headings.get(self.phase, LABELS.get(s.get("mode"), "กำลังตรวจเครื่อง…")))
        if idle and not self.note.text() and not s["configured"]:
            self.note.setText("เริ่มจากตั้งค่า ngrok แล้วกด รับเพื่อบันทึก เพื่อเชื่อม TradingView")
        if not s:
            return
        self.account.setText(s["account"] + "    /    CastleMarket-Server\n" + (s["issue"] or "GOLD   •   Hedging"))
        check = s["clock"][1] if s["clock"] else "กำลังตรวจเวลา…"
        connection = "เชื่อมแล้ว" if self.phase in ("record","trading") else "ปิดอยู่" if s["configured"] else "ยังไม่ได้ตั้งค่า"
        self.info.setText(f"{check}     •     Webhook {connection}\nTEST ล่าสุด    {s['test'] or 'ยังไม่มีรายการ'}")
        self.results.setText("\n".join(filter(None, [s["counts"], s["last"], *(s["events"][:1])])))
        if running and s["real"]:
            self.note.setText("บัญชีเงินจริง • ตรวจขนาดล็อตและรายการใน MT5")

    def bind_demo(self):
        if question(self, "ผูกเดโม", "ผูกบัญชีเดโม Castle Market ที่เปิดใน MT5 สำหรับซ้อมฟอร์มหรือไม่?"):
            self.phase = "binding"
            self.render()
            self.send("bind")

    def rehearse(self):
        self.phase = "preview"
        self.note.setText("อย่าเปลี่ยนหน้าต่างหรือแก้ค่าในฟอร์มระหว่างซ้อม")
        self.render()
        self.send("preview")

    def set_token(self):
        token, ok = QInputDialog.getText(self, "ngrok • บันทึกใน Keychain ของ Mac",
                                         "วาง Authtoken จาก dashboard.ngrok.com", QLineEdit.Password)
        if ok:
            try:
                tunnel.save_token(token.strip())
                self.note.setText("บันทึกใน Keychain แล้ว กดรับเพื่อบันทึกเพื่อตรวจ HTTPS")
            except Exception:
                self.note.setText("บันทึกไม่ได้ ตรวจ Authtoken และสิทธิ์ Keychain")

    def connect(self, trade):
        if self.phase != "idle":
            return
        self.intent = self.state["identity"] if trade else ""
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
                             "ตรวจล็อตใน Alert ต้องยกเลิก Pending และเลื่อน SL เอง\nยืนยันเฉพาะรอบนี้ภายใน 90 วินาที",
                             QMessageBox.Yes | QMessageBox.No, self)
        dialog.setDefaultButton(QMessageBox.No)
        timer = QTimer(dialog)
        timer.timeout.connect(dialog.reject)
        timer.start(90000)
        accepted = dialog.exec() == QMessageBox.Yes
        timer.stop()
        if self.phase == "arming" and self.challenge == challenge:
            if accepted:
                self.send("approve", challenge=challenge)
            else:
                self.halt()

    def show_history(self):
        s = self.state
        dialog = QMessageBox(self)
        dialog.setWindowTitle("ประวัติในบัญชีนี้")
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText("\n".join(s["events"][:8]) or "ยังไม่มีรายการในบัญชีนี้")
        copy = dialog.addButton("คัดลอกข้อความขอความช่วยเหลือ", QMessageBox.ActionRole)
        dialog.addButton(QMessageBox.Close)
        dialog.exec()
        if dialog.clickedButton() == copy:
            QApplication.clipboard().setText(s["help"])

    def problem(self, message):
        self.note.setText(message)
        if self.phase in ("preview", "binding", "idle"):
            self.phase = "idle"
            self.render()
        else:
            self.halt()

    def release(self):
        end_process(self.agent)
        end_process(self.awake)
        self.agent = self.awake = None

    def halt(self):
        if self.phase == "stopping":
            return
        self.phase = "stopping"
        if self.note.text().startswith(("ตรวจ HTTPS ผ่าน", "คัดลอก URL", "บัญชีเงินจริง")):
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
    guard = (ENV / "panel.lock").open("a")
    try:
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
    panel.show()
    app.aboutToQuit.connect(panel.shutdown)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
