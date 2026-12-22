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


def packages_ok():
    try:
        lines = (ROOT / "macos/requirements.txt").read_text().splitlines()
        pins = [line.split("==") for line in lines if line and not line.startswith("#")]
        return bool(pins) and all(metadata.version(name) == version for name, version in pins)
    except Exception:
        return False


def native_checks():
    try:
        token = bool(tunnel.Keyring().get_password(tunnel.SERVICE, tunnel.ACCOUNT)
                     or os.environ.get("NGROK_AUTHTOKEN")
                     or (Path.home()/"Library/Application Support/ngrok/ngrok.yml").is_file())
    except Exception:
        token = False
    return dict(mac=packages_ok(), version=updates.VERSION, token=token, ngrok=os.access(ENV/"ngrok",os.X_OK))


class Guide(QWidget):
    checked = Signal(int, dict)

    def __init__(self, panel, question):
        super().__init__()
        self.p, self.question = panel, question
        self.generation = 0
        self.history = []
        self.key = self.identity = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(17, 13, 17, 12)
        layout.setSpacing(3)
        self.intro = QLabel("เริ่มใช้งานบัญชีทดลอง")
        self.intro.setStyleSheet("font-size:18px; font-weight:600;")
        layout.addWidget(self.intro)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("color:#52707a; font-size:13px; padding-bottom:5px;")
        layout.addWidget(self.summary)
        self.saved = QLabel()
        self.saved.setWordWrap(True)
        self.saved.setStyleSheet("color:#087968; background:#eff6f6; padding:14px; border-radius:9px;")
        layout.addWidget(self.saved)
        self.more = QPushButton("ตั้งค่าและทดสอบเพิ่มเติม")
        self.more.setCheckable(True)
        self.more.setObjectName("link")
        self.more.toggled.connect(self.render)
        layout.addWidget(self.more)
        self.steps = [
            ("ตรวจระบบและเวลา", "system", self.inspect),
            ("เลือกบัญชีทดลองใน MT5", "bound", self.account),
            ("ตรวจบัญชีและราคาทองคำ", "price", self.inspect),
            ("ซ้อมกรอกคำสั่งโดยไม่ส่ง", "forms", self.practice),
            ("เชื่อมต่อ TradingView", "connected", self.tv),
            ("ทดสอบรับข้อความ", "test", self.tv),
            ("ทดลองซื้อ 0.01 ล็อตในเดโม", "demo", self.tv)]
        self.rows = []
        self.numbers = []
        for i, (name, _, callback) in enumerate(self.steps,1):
            row = QWidget()
            bar = QHBoxLayout(row)
            bar.setContentsMargins(0, 1, 0, 1)
            number = QLabel(str(i))
            number.setAlignment(Qt.AlignCenter)
            number.setFixedSize(25,25)
            self.numbers.append(number)
            bar.addWidget(number)
            button = QPushButton(name)
            button.setObjectName("step")
            button.clicked.connect(callback)
            status = QLabel()
            bar.addWidget(button, 1)
            bar.addWidget(status)
            arrow = QLabel("›")
            arrow.setStyleSheet("color:#769299; font-size:19px; padding:0 4px;")
            bar.addWidget(arrow)
            self.history.append((button,status))
            self.rows.append(row)
            layout.addWidget(row)
        self.skip = QPushButton("ข้ามเดโมและกลับสถานะหยุด")
        self.skip.setObjectName("link")
        self.skip.clicked.connect(self.skip_demo)
        layout.addWidget(self.skip, 0, Qt.AlignLeft)
        self.caption = QLabel()
        self.caption.setWordWrap(True)
        self.caption.setStyleSheet("color:#607987; font-size:12px;")
        layout.addWidget(self.caption)
        layout.addStretch()
        self.checked.connect(self.send_checks)

    def account(self):
        self.p.tabs.setCurrentWidget(self.p.account_page)

    def practice(self):
        self.account()
        self.p.practice.setChecked(True)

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
        p.tick()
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
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        box.addWidget(table)
        for i, (name, level, detail, page) in enumerate(rows):
            for j, t in enumerate((name,level,detail)):
                item = QTableWidgetItem(t)
                item.setToolTip(t)
                table.setItem(i,j,item)
            if level == "ผ่าน":
                continue
            go = QPushButton("ไปดู")
            go.setAutoDefault(False)
            go.clicked.connect(lambda _,dest=page: self.fix(dialog,dest))
            table.setCellWidget(i,3,go)
        table.verticalHeader().setDefaultSectionSize(40)
        copy = QPushButton("คัดลอกรายงาน")
        text = "\n".join(["NONG ZUUS Mac " + updates.VERSION + " • " + p.build + " • " + stamp(result["checked"]),
                         *(" • ".join(r[:3]) for r in rows)])
        copy.clicked.connect(lambda:QApplication.clipboard().setText(text))
        copy.setAutoDefault(False)
        close = QPushButton("ปิดรายงาน")
        close.setDefault(True)
        close.clicked.connect(dialog.accept)
        actions = QHBoxLayout()
        actions.addWidget(copy)
        actions.addWidget(close)
        box.addLayout(actions)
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
            prices = "   ".join(d["message"].splitlines()[1:4])
            self.p.note.setText("คัดลอก BUY SIGNAL จาก MT5 แล้ว • " + prices)

    def render(self):
        p, s = self.p, self.p.state
        h = s.get("progress",{})
        times = h.get("times",{})
        available = bool(s) and p.phase in ("idle","record")
        real = bool(s.get("real"))
        self.intro.setText("ใช้งานบัญชีจริง" if real else
                           "เริ่มใช้งานบัญชีทดลอง" if s.get("identity") else "เตรียมความพร้อม")
        self.summary.setText("การเริ่มบอทอาจส่งคำสั่งด้วยเงินจริง ต้องยืนยันด้วยตัวเองทุกครั้ง" if real else
                             "น้องซุสรับสัญญาณจาก TradingView แล้วส่งคำสั่งผ่าน MT5 เมื่อคุณเริ่มบอท")
        self.caption.setVisible(True)
        self.caption.setText("ทดสอบเดโมหนึ่งไม้ได้ตามต้องการ • ต้องใช้ TEST ใหม่เฉพาะรอบทดสอบเดโม" if not real
                             else "ตรวจระบบและ TEST สำหรับบัญชีนี้ • ซ้อมคำสั่งได้เฉพาะบัญชีทดลอง")
        clock_ok = bool(s.get("clock") and s["clock"][0] == 1)
        verified = bool(s.get("identity") and not s.get("issue") and not p.check_required)
        current_test = bool(verified and p.phase == "record" and p.test_id and p.test_id == s.get("test_id")
                            and s.get("test") and s.get("connected"))
        saved = bool(verified and s.get("configured") and h.get("tested") and (real or h.get("count") == 4))
        daily = saved and p.phase == "idle" and s.get("mode") == "stopped"
        self.more.setVisible(daily)
        self.saved.setVisible(daily)
        compact = daily and not self.more.isChecked()
        self.more.setText("ตั้งค่าและทดสอบเพิ่มเติม" if compact else "ซ่อนขั้นตอนตั้งค่า")
        if daily:
            self.intro.setText("บัญชีเงินจริง" if real else "บัญชีทดลอง")
            self.saved.setText(("บัญชีจริงต้องยืนยันทุกครั้ง" if real else "✓  ซ้อมคำสั่งผ่านครบ 4 แบบ") +
                               "\n✓  เคยรับ TEST จาก TradingView ผ่าน Webhook นี้แล้ว")
            self.summary.setText("กดเริ่มทำงานเพื่อตรวจบัญชี เวลา ราคา GOLD และการเชื่อมต่ออัตโนมัติ" +
                                 (" • บัญชีนี้ใช้เงินจริง" if real else ""))
        if compact:
            self.skip.hide()
            self.caption.hide()
        fresh = h.get("fresh", ())
        self.skip.setVisible(bool(not real and s.get("identity") and (p.phase == "record" or not times.get("demo") and not times.get("skip"))))
        self.history[1][0].setText("เลือกบัญชีทดลองใน MT5" if not real and s.get("identity") else "เลือกบัญชีใน MT5")
        for i, ((button, status), (_, key, _)) in enumerate(zip(self.history,self.steps)):
            self.rows[i].setVisible(not compact and (not real or key not in ("forms","demo")))
            button.setEnabled(available)
            skipped = key == "demo" and times.get("skip",0) > times.get("demo",0)
            done = False
            text = ""
            if key == "system":
                done = verified and clock_ok and "system" in fresh
                if s.get("clock") and s["clock"][0] != 1:
                    text = "ตรวจเวลา"
                elif not done:
                    text = "ตรวจเมื่อกดเริ่ม"
            elif key == "bound":
                done = verified and s.get("bound")
            elif key == "price":
                done = verified and clock_ok and "price" in fresh
                if not done:
                    text = "ตรวจเมื่อกดเริ่ม"
            elif key == "forms":
                done = verified and h.get("count") == 4
                text = f"{h.get('count',0)}/4"
            elif key == "connected":
                done = bool(s.get("connected") and s.get("configured"))
                text = "กำลังตรวจซ้ำ" if s.get("retrying") else "เชื่อมแล้ว" if done else "ตั้งค่าแล้ว • ปิดอยู่" if s.get("configured") else "รอตั้งค่า"
            elif key == "test":
                done = current_test
                if current_test:
                    text = "รับรอบนี้แล้ว"
                elif p.phase == "record":
                    text = "รอ TEST รอบนี้"
                elif saved:
                    text = "ผ่านเมื่อ " + stamp(h.get("tested_at") or times.get("test"))
                elif h.get("cli"):
                    text = "ผ่าน CLI • " + stamp(h["cli"])
                elif not h.get("tested") and h.get("previous"):
                    text = "ประวัติเครื่อง • " + stamp(h["previous"])
                elif times.get(key):
                    text = ("ครั้งก่อน " if h.get("tested") else "ต้องทดสอบใหม่ • ") + stamp(times[key])
            elif key == "demo":
                text = ("ข้าม • " + stamp(times["skip"]) if skipped else
                        "เคยผ่าน " + stamp(times[key]) if times.get(key) else "เลือกทำได้")
            if done and not text and times.get(key):
                text = stamp(times[key])
            status.setText(text)
            status.setStyleSheet("font-size:13px; color:" + ("#087968" if done else "#647b88"))
            self.numbers[i].setText("✓" if done else str(i+1 if not real or i<3 else i))
            self.numbers[i].setStyleSheet("border-radius:12px; font-size:13px; font-weight:600;" +
                ("color:#086d60; background:#dff4ee;" if done else "color:#506a76; background:#edf3f5;"))
        self.skip.setEnabled(bool(available and s.get("identity") and not s.get("real")))
        p.inspect_button.setEnabled(available)
        for button, form in zip(p.forms, FORMS):
            thai = {"BUY":"ซื้อ", "SELL":"ขาย", "BUY STOP":"รอซื้อ", "SELL STOP":"รอขาย"}
            button.setText(thai[form] + (" ✓" if form in h.get("forms", fresh) else ""))
            button.setToolTip(stamp(times.get(form)))
            button.setEnabled(p.preview.isEnabled())
        p.preview.setText(f"ซ้อม 4 ฟอร์ม ({h.get('count',0)}/4)")
        p.demo_start.setEnabled(bool(p.phase=="record" and s.get("test") and p.test_id
                                     and current_test and clock_ok and h.get("tested") and not s.get("real")
                                     and not s.get("issue") and h.get("count")==4))
        d = s.get("demo") or {}
        phase = d.get("phase") if p.phase=="demo" and self.key and d.get("key")==self.key else None
        p.buy_copy.setEnabled(phase=="waiting" and bool(d.get("message")) and not s.get("retrying"))
        p.cancel_demo.setEnabled(phase in ("waiting","preparing"))
        if p.phase == "demo":
            p.stop.setEnabled(p.cancel_demo.isEnabled())
        p.close_demo.setEnabled(phase=="countdown" and not d.get("early"))
        if phase:
            p.proof.setText(dict(waiting=("กำลังตรวจ HTTPS ซ้ำ • ยังไม่ส่ง Alert" if s.get("retrying") else
                                          "รอ BUY SIGNAL ไม่เกิน 420 วินาที • Webhook เท่านั้น"),
                                verifying="กำลังตรวจสถานะใน MT5", countdown=f"เริ่มปิดใน {d.get('left')} วินาที",
                                closing="สั่งปิดแล้ว • กำลังตรวจ History", canceling="กำลังยกเลิกการรอ").get(phase,"กำลังตรวจเดโม…"))

    def finish(self, result):
        if self.p.phase!="demo" or not self.key or result.get("key") != self.key:
            return
        texts = {"passed":"CLOSED • PASS 1/1 • ยืนยันปิดเดโม 0.01 ครบแล้ว",
                 "canceled":"ยกเลิกการรอแล้ว • ตรวจ Trade และ History ก่อนทำต่อ",
                 "disconnected":"ตรวจ HTTPS ไม่ผ่านก่อนเปิดฟอร์ม • ไม่ได้ส่งไม้ ตรวจ Trade และ History ห้ามส่งซ้ำ",
                 "review":"ยังไม่ยืนยันผลเดโม • ตรวจ Trade และ History ทันที ห้ามส่งซ้ำ"}
        if result.get("phase") in texts:
            self.p.note.setText(texts[result["phase"]])
            self.key = ""
            self.p.tabs.setCurrentIndex(0)
            self.p.halt()
