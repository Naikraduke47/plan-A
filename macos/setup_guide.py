"""Qt installation guide. Privileged operations belong to the Wine bridge."""
from importlib import metadata
import os
from pathlib import Path
import threading
import time

from PySide6.QtCore import Signal, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                               QLabel, QDialog, QTableWidget, QTableWidgetItem, QHeaderView)
import tunnel
import updates
from runtime import ENV, ROOT

FORMS = ("BUY","SELL","BUY STOP","SELL STOP")


def stamp(t):
    return time.strftime("%d/%m %H:%M", time.localtime(t)) if t else "รอ"


def native_checks():
    try:
        packages = all(metadata.version(name) == version for name,version in
                       (line.split("==") for line in (ROOT/"macos/requirements.txt").read_text().splitlines()
                        if "==" in line))
    except Exception:
        packages = False
    try:
        token = bool(tunnel.Keyring().get_password(tunnel.SERVICE, tunnel.ACCOUNT)
                     or os.environ.get("NGROK_AUTHTOKEN")
                     or (Path.home()/"Library/Application Support/ngrok/ngrok.yml").is_file())
    except Exception:
        token = False
    return dict(mac=packages, version=updates.VERSION, token=token, ngrok=os.access(ENV/"ngrok",os.X_OK))


class Guide(QWidget):
    checked = Signal(int, dict)

    def __init__(self, panel, question):
        super().__init__()
        self.p, self.question = panel, question
        self.generation = 0
        self.history = []
        self.key = self.identity = ""
        layout = QVBoxLayout(self)
        self.steps = [
            ("1  ตรวจระบบและเวลา", "checked", self.inspect),
            ("2  เปิด MT5 และผูกเดโม", "bound", self.account),
            ("3  ตรวจบัญชีและราคา GOLD", "price", self.inspect),
            ("4  ซ้อมกรอกฟอร์ม", "forms", self.account),
            ("5  ตั้งค่า ngrok", "ngrok", self.tv),
            ("6  รับและตรวจ TEST", "test", self.tv),
            ("7  ทดลอง BUY 0.01", "demo", self.tv)]
        for name, _, callback in self.steps:
            bar = QHBoxLayout()
            button = QPushButton(name)
            button.setStyleSheet("text-align:left; padding-left:12px")
            button.clicked.connect(callback)
            status = QLabel("รอ")
            bar.addWidget(button, 1)
            bar.addWidget(status)
            self.history.append((button,status))
            layout.addLayout(bar)
        self.skip = QPushButton("ข้ามเดโมและกลับสถานะหยุด")
        self.skip.clicked.connect(self.skip_demo)
        layout.addWidget(self.skip)
        note = QLabel("เวลาที่แสดงเป็นประวัติเฉพาะรุ่นและบัญชีนี้ • ต้องส่ง TEST ใหม่ทุกครั้ง")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch()
        self.checked.connect(self.send_checks)

    def account(self):
        self.p.tabs.setCurrentWidget(self.p.account_page)

    def tv(self):
        self.p.tabs.setCurrentWidget(self.p.tv_page)

    def inspect(self):
        p = self.p
        if p.phase not in ("idle","record") or not p.state:
            return
        self.generation += 1
        serial = self.generation
        self.source = p.state["identity"]
        self.previous, p.phase = p.phase, "diagnosing"
        p.note.setText("กำลังตรวจระบบและรอราคา GOLD ใหม่…")
        p.render()
        threading.Thread(target=lambda:self.checked.emit(serial,native_checks()),daemon=True).start()

    def send_checks(self, serial, data):
        if self.p.phase == "diagnosing" and serial == self.generation:
            self.p.send("diagnose", identity=self.source, native=data, request=serial)

    def report(self, msg):
        p = self.p
        if p.phase != "diagnosing" or msg.get("request") != self.generation:
            return
        p.phase = self.previous
        result = msg.get("result",{})
        if p.state.get("identity") != result.get("identity") or "error" in msg:
            p.note.setText(msg.get("error","บัญชีเปลี่ยน ให้ตรวจระบบใหม่"))
            p.render()
            return
        p.note.setText("ตรวจระบบเมื่อ " + stamp(result["checked"]))
        p.render()
        dialog = QDialog(p)
        dialog.setWindowTitle("ตรวจระบบ • " + stamp(result["checked"]))
        box = QVBoxLayout(dialog)
        # Screen only. The copied report below contains fixed labels, no account.
        account = QLabel(p.state["account"] + "  •  CastleMarket-Server" if result["identity"] else "ยังไม่ผูกบัญชี")
        account.setTextFormat(Qt.PlainText)
        box.addWidget(account)
        rows = result["rows"]
        table = QTableWidget(len(rows),4)
        table.setHorizontalHeaderLabels(["รายการ","ผล","วิธีตรวจ","ไปแก้"])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(2,QHeaderView.Stretch)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.verticalHeader().hide()
        box.addWidget(table)
        for i, (name, level, detail, page) in enumerate(rows):
            for j, t in enumerate((name,level,detail)):
                item = QTableWidgetItem(t)
                item.setToolTip(t)
                table.setItem(i,j,item)
            go = QPushButton("เปิด")
            go.clicked.connect(lambda _,dest=page: self.fix(dialog,dest))
            table.setCellWidget(i,3,go)
        table.verticalHeader().setDefaultSectionSize(40)
        copy = QPushButton("คัดลอกรายงาน")
        text = "\n".join(["NONG ZUUS Mac " + updates.VERSION + " • " + stamp(result["checked"]),
                         *(" • ".join(r[:3]) for r in rows)])
        copy.clicked.connect(lambda:QApplication.clipboard().setText(text))
        box.addWidget(copy)
        dialog.resize(620, min(660, p.screen().availableGeometry().height()-80))
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.open()
        self.report_dialog = dialog
        dialog.finished.connect(lambda _:setattr(self,"report_dialog",None))

    def fix(self, dialog, page):
        dialog.accept()
        if page == "time":
            QDesktopServices.openUrl(QUrl("x-apple.systempreferences:com.apple.Date-Time-Settings.extension"))
        elif page == "tv":
            self.tv()
        elif page == "update":
            self.p.tabs.setCurrentWidget(self.p.update_page)
        else:
            self.account()

    def skip_demo(self):
        if self.skip.isEnabled():
            self.p.send("skip_demo", identity=self.p.state["identity"])

    def demo_start(self):
        p = self.p
        identity, probe = p.state["identity"], p.test_id
        if not p.demo_start.isEnabled() or not self.question(p, "ยืนยันเดโมหนึ่งไม้",
                f"{p.state['account']} • CastleMarket-Server • GOLD M3\n"
                "ตรวจรหัส TEST ใน Alert Log และ Trade ว่างทุกสัญลักษณ์แล้วหรือไม่?\n"
                "อนุญาตให้ส่ง BUY 0.01 เดโมหนึ่งครั้งเมื่อได้รับ BUY SIGNAL รอบนี้ "
                "และเริ่มปิดอัตโนมัติหลัง 15 วินาทีหรือไม่? จะมีประวัติในเดโม"):
            return
        if not p.demo_start.isEnabled() or p.state.get("identity") != identity or p.test_id != probe:
            return
        self.identity = identity
        self.key = ""
        p.phase = "demo"
        p.note.setText("กำลังตรวจเดโม • ห้ามสร้าง Alert ก่อนข้อความพร้อม")
        p.render()
        p.send("demo_once", identity=identity, test_id=probe, confirmed=True)

    def control(self, action):
        if self.p.phase=="demo" and self.key:
            self.p.send(action, key=self.key, identity=self.identity)

    def copy_buy(self):
        d = self.p.state.get("demo") or {}
        if self.key and self.key == d.get("key") and d.get("phase") == "waiting" and self.p.phase=="demo":
            QApplication.clipboard().setText(d["message"])
            self.p.note.setText("วาง BUY SIGNAL ครั้งเดียวใน Price Alert • Once only • Webhook URL เท่านั้น")

    def render(self):
        p, s = self.p, self.p.state
        h = s.get("progress",{})
        times = h.get("times",{})
        available = bool(s) and p.phase in ("idle","record")
        for (button, status), (_, key, _) in zip(self.history,self.steps):
            button.setEnabled(available)
            text = stamp(times.get(key))
            if key == "forms":
                text = f"{h.get('count',0)}/4 ใน 24 ชม."
            if key == "demo" and times.get("skip",0) > times.get("demo",0):
                text = "ข้าม • " + stamp(times["skip"])
            status.setText(text)
        self.skip.setEnabled(bool(available and s.get("identity") and not s.get("real")))
        p.inspect_button.setEnabled(available)
        for button, form in zip(p.forms, FORMS):
            button.setText(form + (" ✓" if form in h.get("fresh",[]) else ""))
            button.setToolTip(stamp(times.get(form)))
            button.setEnabled(p.preview.isEnabled())
        p.preview.setText(f"ซ้อม 4 ฟอร์ม ({h.get('count',0)}/4)")
        p.demo_start.setEnabled(bool(p.phase=="record" and s.get("test") and p.test_id
                                     and s.get("test_id")==p.test_id and not s.get("real")
                                     and not s.get("issue") and h.get("count")==4))
        d = s.get("demo") or {}
        phase = d.get("phase") if p.phase=="demo" and self.key and d.get("key")==self.key else None
        p.buy_copy.setEnabled(phase=="waiting" and bool(d.get("message")))
        p.cancel_demo.setEnabled(phase in ("waiting","preparing"))
        if p.phase == "demo":
            p.stop.setEnabled(p.cancel_demo.isEnabled())
        p.close_demo.setEnabled(phase=="countdown" and not d.get("early"))
        if phase:
            p.proof.setText(dict(waiting="รอ BUY SIGNAL ไม่เกิน 420 วินาที • Webhook เท่านั้น",
                                verifying="กำลังตรวจสถานะใน MT5", countdown=f"เริ่มปิดใน {d.get('left')} วินาที",
                                closing="สั่งปิดแล้ว • กำลังตรวจ History", canceling="กำลังยกเลิกการรอ").get(phase,"กำลังตรวจเดโม…"))

    def finish(self, result):
        if self.p.phase!="demo" or not self.key or result.get("key") != self.key:
            return
        texts = {"passed":"CLOSED • PASS 1/1 • ยืนยันปิดเดโม 0.01 ครบแล้ว",
                 "canceled":"ยกเลิกการรอแล้ว • ตรวจ Trade และ History ก่อนทำต่อ",
                 "review":"ยังไม่ยืนยันผลเดโม • ตรวจ Trade และ History ทันที ห้ามส่งซ้ำ"}
        if result.get("phase") in texts:
            self.p.note.setText(texts[result["phase"]])
            self.key = ""
            self.p.tabs.setCurrentIndex(0)
            self.p.halt()
