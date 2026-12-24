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
from distribution import ICON, build_id, revision
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QDialog, QPlainTextEdit, QTabBar, QApplication, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QCheckBox, QScrollArea, QTabWidget, QPushButton, QVBoxLayout, QWidget)
from runtime import ENV, ROOT, command, wine_env
import tunnel
from account_table import AccountTable
from setup_guide import Guide, FORMS, packages_ok
from readiness import next_step

LABELS = {"stopped": "หยุดอยู่", "starting": "กำลังเริ่ม", "running": "กำลังทำงาน",
          "confirming": "รอยืนยันบัญชีจริง", "clock-paused": "พักเพื่อตรวจเวลา", "review": "ตรวจประวัติ MT5"}


def review_required(state):
    return bool(state.get("mode") == "review" or state.get("management_review") or state.get("session_review"))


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


class Notice(QLabel):
    def setText(self, value):
        super().setText(value)
        self.setVisible(bool(value))

    def clear(self):
        self.setText("")


class ReportDialog(QDialog):
    """Non-modal so the main Stop button stays available."""
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.identity = panel.state["identity"]
        self.offset = 0
        self.setWindowTitle("ประวัติและสรุปสัญญาณ")
        self.resize(560, min(590, self.screen().availableGeometry().height() - 55))
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 14)
        box.setSpacing(10)
        box.addWidget(label(panel.state["account"] + "   ·   GOLD", "font-weight:700;"))
        self.tabs = QTabBar()
        self.tabs.setExpanding(True)
        for name in ("รายวัน", "รายสัปดาห์", "ประวัติล่าสุด"):
            self.tabs.addTab(name)
        box.addWidget(self.tabs)
        self.nav = QWidget()
        row = QHBoxLayout(self.nav)
        row.setContentsMargins(0, 0, 0, 0)
        self.prev, self.next = QPushButton("ก่อนหน้า"), QPushButton("ถัดไป")
        self.period = label("", "font-weight:600;")
        self.period.setAlignment(Qt.AlignCenter)
        row.addWidget(self.prev)
        row.addWidget(self.period, 1)
        row.addWidget(self.next)
        box.addWidget(self.nav)
        self.totals = label("", "background:#e1f3ef; color:#095e51; font-weight:600; padding:10px; border-radius:8px;")
        box.addWidget(self.totals)
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setStyleSheet("background:white; padding:8px; border:1px solid #d5e2e7; border-radius:8px;")
        box.addWidget(self.body, 1)
        actions = QHBoxLayout()
        for name, callback in (("คัดลอกข้อความขอความช่วยเหลือ", self.copy_help),
                               ("รีเฟรช", self.refresh), ("ปิด", self.close)):
            btn = QPushButton(name)
            btn.clicked.connect(callback)
            actions.addWidget(btn)
        box.addLayout(actions)
        self.prev.clicked.connect(lambda: self.move(1))
        self.next.clicked.connect(lambda: self.move(-1))
        self.tabs.currentChanged.connect(self.reset)

    def reset(self):
        self.offset = 0
        self.refresh()

    def move(self, delta):
        self.offset = max(0, min(5200, self.offset + delta))
        self.refresh()

    def copy_help(self):
        p = self.panel
        if p.state.get("identity") == self.identity:
            QApplication.clipboard().setText(f"Mac {updates.VERSION} ({p.build})\n" + p.state["help"])

    def refresh(self):
        p = self.panel
        s = p.state
        p.report_serial += 1
        idx = self.tabs.currentIndex()
        self.nav.setVisible(idx != 2)
        self.totals.setVisible(idx != 2)
        if idx == 2:
            history = [s.get("entry"), s.get("entry_prices"), s.get("system_issue")]
            if s.get("last") and not s.get("same_order"):
                history.append("ไม้สำเร็จล่าสุด • " + s["last"])
            self.body.setPlainText("\n".join(filter(None, history)) + "\n\n" + "\n\n".join(s["events"]))
            return
        self.period.setText("กำลังอ่านประวัติ…")
        self.totals.setText("")
        self.body.clear()
        self.next.setEnabled(self.offset > 0)
        self.prev.setEnabled(self.offset < 5200)
        if not self.identity or self.identity != s.get("identity") or s.get("issue"):
            self.period.setText("ตรวจสอบบัญชี MT5 ก่อนดูสรุป")
            return
        p.send("report", identity=self.identity, period=("day","week")[idx],
               offset=self.offset, request=p.report_serial)

    def display(self, msg):
        if (self.panel.report_serial != msg.get("request") or self.tabs.currentIndex() == 2
                or self.identity != self.panel.state.get("identity")):
            return
        report = msg.get("result") or {}
        self.period.setText(report.get("title", "อ่านสรุปไม่ได้"))
        self.totals.setText(report.get("totals", "ตรวจบัญชีและกดรีเฟรชอีกครั้ง"))
        self.body.setPlainText(report.get("body", ""))


class Panel(QWidget):
    verified = Signal(object, str, str)
    health_result = Signal(object, str, bool)
    update_ready = Signal(str, object)
    downloaded = Signal(object)


    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"NONG ZUUS   •   {updates.VERSION}")
        self.setMinimumWidth(568)
        self.setObjectName("panel")
        self.setStyleSheet("""
            QWidget { color:#173746; font-size:14px; }
            QWidget#panel, QDialog { background:#f4f7f8; }
            QLabel, QCheckBox { background:transparent; }
            QScrollArea, QScrollArea > QWidget > QWidget { background:transparent; border:0; }
            QTabWidget::pane { background:white; border:1px solid #dce5e7; border-radius:14px; }
            QTabBar::tab { border:none; background:transparent; padding:8px 17px; margin-bottom:6px; color:#526877; }
            QTabBar::tab:selected { background:#deefec; color:#07695c; border-radius:9px; font-weight:600; }
            QPushButton { padding:7px 12px; background:white; border:1px solid #d6e1e5; border-radius:9px; }
            QPushButton:hover, QPushButton:focus { background:#ecf7f4; border-color:#238475; color:#086658; }
            QPushButton:pressed { background:#d3efea; }
            QPushButton:disabled { color:#7d8d96; background:#e9eef1; border-color:#e9eef1; }
            QPushButton#start:enabled, QPushButton#review:enabled, QPushButton#bind:enabled, QPushButton#record:enabled,
            QPushButton#check:enabled, QPushButton#download:enabled, QPushButton#resolve:enabled { background:#086d60; color:white; border-color:#086d60; font-weight:600; }
            QPushButton#stop:enabled, QPushButton#end_test:enabled { background:#aa382e; color:white; }
            QPushButton#link, QPushButton#guide, QPushButton#history, QPushButton#inspect_button {
                color:#326174; background:transparent; border:none; padding:5px 7px; font-size:13px; }
            QPushButton#link:hover, QPushButton#guide:hover, QPushButton#history:hover,
            QPushButton#inspect_button:hover { background:#e3eeef; }
            QPushButton#link:disabled, QPushButton#history:disabled, QPushButton#inspect_button:disabled {color:#87949b;}
            QPushButton#step { text-align:left; padding:8px 6px; border:none; background:transparent; }
            QPushButton#step:hover, QPushButton#step:focus { background:#eff8f6; }
            QLineEdit { background:#f7f9fa; border:1px solid #dae4e6; border-radius:8px; padding:5px 9px; }
            QLineEdit:focus { border-color:#10816f; }
            QTableWidget { background:white; alternate-background-color:#f6f9f9; border:1px solid #e1e9eb; border-radius:8px; }
            QHeaderView::section { background:#eff4f5; border:0; padding:5px; font-size:13px; font-weight:500; color:#466473; }
            QTableWidget::item { padding:4px; }
            QScrollBar:vertical {width:8px; background:transparent;}
            QScrollBar::handle:vertical {background:#b5c8d0; min-height:26px; border-radius:4px;}
            QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 17, 22, 13)
        layout.setSpacing(9)
        top = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(QIcon(str(ROOT / "macos" / ICON)).pixmap(42,42))
        top.addWidget(logo)
        top.addSpacing(4)
        text = QVBoxLayout()
        text.setSpacing(0)
        self.head = label("กำลังตรวจเครื่อง…", "font-weight:700; font-size:22px;")
        self.account = label("", "color:#516c79; font-size:13px;")
        text.addWidget(self.head)
        text.addWidget(self.account)
        top.addLayout(text, 1)
        self.link_state = label("", "background:#e6edef; color:#456270; border-radius:10px; padding:6px 11px; font-size:13px;")
        top.addWidget(self.link_state)
        layout.addLayout(top)
        self.alert = QWidget()
        self.alert.setObjectName("alert")
        self.alert.setStyleSheet("QWidget#alert {background:#fff1d9; border-radius:10px;}")
        line = QHBoxLayout(self.alert)
        line.setContentsMargins(14,8,9,8)
        self.issue = label("", "color:#854616;")
        line.addWidget(self.issue,1)
        self.resolve = QPushButton()
        self.resolve.setObjectName("resolve")
        self.resolve.clicked.connect(self.resolve_issue)
        line.addWidget(self.resolve)
        layout.addWidget(self.alert)
        self.note = Notice("", self)
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:#8d4827; font-size:13px;")
        self.note.hide()
        self.results = label("", "font-size:13px; color:#254b59;")
        layout.addWidget(self.note)
        layout.addWidget(self.results)
        self.latest = QWidget()
        self.latest.setObjectName("latest")
        card = QVBoxLayout(self.latest)
        card.setContentsMargins(13, 9, 13, 10)
        card.setSpacing(3)
        self.entry_title = label("", "color:#455d68; font-size:13px;")
        self.entry_message = label()
        card.addWidget(self.entry_title)
        card.addWidget(self.entry_message)
        self.chart_notice = label("", "color:#854616; background:#fff1d9; padding:5px; font-size:13px;")
        card.addWidget(self.chart_notice)
        self.latest.hide()
        layout.addWidget(self.latest)
        self.report_serial = 0
        self.info = label("", "color:#4c6471; font-size:13px;")
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setExpanding(True)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(170)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(self.tabs)
        self.tabs.currentChanged.connect(lambda _: scroll.verticalScrollBar().setValue(0))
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

        def heading(box, title, hint=""):
            box.addWidget(label(title, "font-weight:600; font-size:17px;"))
            if hint:
                box.addWidget(label(hint, "font-size:13px; color:#56707d;"))

        def disclosure(box, caption):
            btn = QPushButton("＋  " + caption)
            btn.setObjectName("link")
            btn.setCheckable(True)
            box.addWidget(btn, 0, Qt.AlignLeft)
            drawer = QWidget()
            details = QVBoxLayout(drawer)
            details.setContentsMargins(0, 0, 0, 0)
            drawer.hide()
            btn.toggled.connect(drawer.setVisible)
            btn.toggled.connect(lambda on:btn.setText(("−  " if on else "＋  ") + caption))
            box.addWidget(drawer)
            return btn, details

        account = tab("บัญชี MT5")
        self.account_page = self.tabs.widget(0)
        self.picker = AccountTable(self)
        account.addWidget(self.picker)
        self.wizard = Guide(self, question)
        self.tabs.insertTab(0, self.wizard, "เริ่มที่นี่")
        self.tabs.setCurrentIndex(0)
        self.tabs.currentChanged.connect(lambda _:self.picker.scan() if self.tabs.currentWidget() == self.account_page else None)
        buttons(account, ("bind", "ผูกเดโม", self.bind_demo),
                ("mt5", "เปิด MT5", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile("/Applications/MetaTrader 5.app"))))
        self.practice, forms_box = disclosure(account, "ซ้อมกรอกคำสั่งในบัญชีทดลอง")
        buttons(forms_box, ("preview", "ซ้อม 4 ฟอร์ม", lambda:self.rehearse()))
        buttons(forms_box, *((f"form{i}", form, lambda _, name=form:self.rehearse(name.lower().replace(" ","-")))
                           for i, form in enumerate(FORMS)))
        self.forms = [getattr(self, f"form{i}") for i in range(4)]
        self.options, details = disclosure(account, "ตั้งค่าการจัดการออเดอร์")
        self.manage = QCheckBox("อนุญาต CANCEL และ BREAKEVEN สำหรับรอบถัดไป")
        self.manage.toggled.connect(self.render)
        details.addWidget(self.manage)
        self.fallback = QCheckBox("Virtual Stop + FILLED Recovery • เดโมรอบถัดไป")
        self.fallback.toggled.connect(self.render)
        details.addWidget(self.fallback)
        details.addWidget(label("อนุญาตให้เปิด Market แทน Stop ที่วางไม่ได้เพราะราคา เฉพาะเดโมและก่อนหมดแท่ง M3"))
        self.api = label("", "color:#506978; font-size:13px;")
        details.addWidget(self.api)
        details.addWidget(label("ใช้สัญญาณยกเลิกคำสั่งหรือเลื่อนจุดตัดขาดทุนไปที่ราคาทุน เฉพาะรายการที่บอทตรวจสอบได้"))
        account.addStretch()

        tv = tab("TradingView")
        self.tv_page = self.tabs.widget(2)
        heading(tv, "รับสัญญาณจาก TradingView", "การทดสอบข้อความจะไม่ส่งคำสั่งซื้อขาย")
        buttons(tv, ("chrome", "เปิดกราฟใน Chrome", self.open_chart),
                ("token", "ตั้งค่าการเชื่อมต่อ", self.set_token))
        buttons(tv, ("record", "รับเพื่อบันทึก", lambda: self.begin_session(False)))
        self.proof = label("", "color:#355a69; background:#eff6f6; padding:12px; border-radius:9px;")
        tv.addWidget(self.proof)
        buttons(tv, ("copy", "คัดลอก Webhook", lambda: self.send("copy")),
                ("message", "คัดลอกข้อความ TEST", self.copy_test), ("probe", "ตรวจผล TEST", self.check_test))
        self.alert_tip = label("ราคา Entry, TP และ SL มาจาก MT5 • เลือก Once only และ Webhook เท่านั้น",
                               "font-size:13px; color:#516b79;")
        tv.addWidget(self.alert_tip)
        self.stream_hint = label("PlanB V.2 และ V.3 ใช้ URL เดียวเมื่อส่งชื่อรุ่น • Market ที่ไม่มีเวลาส่งจะใช้เวลารับ จึงตรวจความล่าช้าก่อนถึงเครื่องไม่ได้")
        tv.addWidget(self.stream_hint)
        self.streams, stream_box = disclosure(tv, "ตัวเลือกสำหรับ Indicator เดิมที่ไม่ส่งชื่อรุ่น")
        stream_box.addWidget(label("ไม่ต้องแก้โค้ด • คัดลอก URL ให้ตรงรุ่น ใช้เพียงหนึ่ง Alert ต่อรุ่น"))
        buttons(stream_box, ("copy_v2", "คัดลอก Webhook V.2", lambda: self.send("copy_v2")),
                ("copy_v3", "คัดลอก Webhook V.3", lambda: self.send("copy_v3")))
        buttons(tv, ("end_test", "ปิดตัวรับทดสอบ", self.halt))
        self.demo_warning = label("ขั้นนี้ส่งคำสั่งซื้อทองคำ 0.01 ล็อตในบัญชีทดลอง ตรวจผลเปิดและปิดใน MT5",
                                  "color:#8c4c1d;")
        tv.addWidget(self.demo_warning)
        buttons(tv, ("demo_start", "ยืนยันเดโม BUY 0.01", self.wizard.demo_start),
                ("buy_copy", "คัดลอก BUY SIGNAL", self.wizard.copy_buy))
        buttons(tv, ("cancel_demo", "ยกเลิกการรอ", lambda:self.wizard.control("cancel_demo")),
                ("close_demo", "เสร็จสิ้นและปิดไม้ทดสอบ", lambda:self.wizard.control("close_demo")))
        tv.addStretch()

        version = tab("อัปเดต")
        self.update_page = self.tabs.widget(3)
        self.build = f"{build_id(ROOT)}   •   Git {revision(ROOT)}"
        heading(version, "เวอร์ชันที่ติดตั้ง", f"NONG ZUUS สำหรับ Mac   •   {updates.VERSION}   •   รหัสชุด {self.build}")
        self.release_status = label("กำลังตรวจรุ่นใหม่…")
        version.addWidget(self.release_status)
        buttons(version, ("check", "ตรวจรุ่นใหม่", self.check_updates),
                ("download", "ดาวน์โหลด", self.download_update),
                ("releases", "ดูรุ่นที่เผยแพร่", lambda: QDesktopServices.openUrl(QUrl(updates.PAGE))))
        self.update_hint = label("", "color:#516b79;")
        version.addWidget(self.update_hint)
        heading(version, "รายละเอียดระบบ")
        version.addWidget(self.info)
        version.addWidget(label("แสดงเฉพาะรุ่น Mac ที่เผยแพร่บน GitHub", "font-size:13px; color:#516b79;"))
        version.addStretch()
        self.available_release = None
        self.updating = self.installing = False
        self.update_ready.connect(self.update_result)
        self.downloaded.connect(self.download_result)
        self.test_id = self.api_identity = ""
        self.quote_pending = False
        self.api_ready = None
        self.next_manage = False
        self.next_fallback = False
        self.request_identity = ""
        self.verified_pending = None
        self.session_row = QHBoxLayout()
        self.session_row.setSpacing(8)
        for name, caption, callback in (
                ("inspect_button","ตรวจระบบ", self.wizard.inspect),
                ("history","ประวัติ / สรุป",self.show_history),
                ("guide","คู่มือ",lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(ROOT / "macos/README.md")))),
                ("start","เริ่มทำงาน",lambda:self.begin_session(True)),
                ("review","ตรวจรอบก่อน",self.review_previous),
                ("stop","หยุดทำงาน",self.request_stop)):
            btn = QPushButton(caption)
            btn.setObjectName(name)
            btn.clicked.connect(callback)
            if name == "start":
                self.session_row.addStretch()
            if name in ("start","review","stop"):
                btn.setMinimumSize(139,39)
            self.session_row.addWidget(btn)
            setattr(self,name,btn)
        self.history.setToolTip("สรุปรายวัน รายสัปดาห์ ประวัติ และขอความช่วยเหลือ")
        layout.addLayout(self.session_row)
        warning = label("หยุดบอทแล้ว ออเดอร์เดิมและคำสั่งรอราคายังมีผล   •   ตรวจใน MT5 ที่แท็บ Trade",
                        "font-size:12px; color:#536779;")
        warning.setAlignment(Qt.AlignCenter)
        layout.addWidget(warning)
        self.resize(640, min(748, self.screen().availableGeometry().height() - 58))
        self.proc = self.agent = self.awake = None
        self.state = {}
        self.verified.connect(self.link)
        self.health_result.connect(self.reply_health)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.spawn()

    def open_chart(self):
        if subprocess.run(["/usr/bin/open", "-b", "com.google.Chrome",
                           "https://www.tradingview.com/chart/"]).returncode:
            self.note.setText("เปิด Google Chrome ไม่ได้ กรุณาตรวจการติดตั้ง")

    def copy_test(self):
        if self.phase == "record" and self.test_id and not self.quote_pending and self.state.get("connected"):
            self.quote_pending = True
            self.note.setText("กำลังอ่านราคา GOLD ใหม่จาก MT5…")
            self.render()
            self.send("quote_test", identity=self.state["identity"], test_id=self.test_id)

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
        self.download.setText("อัปเดตและเปิดใหม่" if isinstance(release, updates.update_kit.Update) else "ดาวน์โหลด")
        self.release_status.setText(message)
        label = f"อัปเดต • {release.version}" if release else "อัปเดต"
        self.tabs.setTabText(self.tabs.indexOf(self.update_page), label)
        self.render()

    def safe_update(self):
        # An app update leaves pending reviews intact. Only the signed in-app
        # installer can run during review, never the legacy disk installer.
        return (self.safe_idle() and self.agent is None and not self.state.get("connected")
                and (not review_required(self.state) or isinstance(self.available_release, updates.update_kit.Update)))

    def download_update(self):
        if not self.available_release or self.updating or not self.safe_update():
            return
        asset = self.available_release
        if isinstance(asset, updates.update_kit.Update):
            message = f"ติดตั้งรุ่น {asset.version} และเปิดแอปใหม่หรือไม่?\nเก็บการตั้งค่าและประวัติเดิม บอทจะหยุดอยู่"
            if review_required(self.state):
                message += "\nหลังเปิดใหม่ ยังต้องตรวจรายการค้างใน MT5 ก่อนเริ่มบอท"
            if not question(self, "อัปเดต NONG ZUUS", message):
                return
            if self.available_release != asset or self.updating or not self.safe_update():
                return
            self.installing = True
            self.setEnabled(False)
        self.updating = True
        self.release_status.setText("กำลังตรวจไฟล์และติดตั้งรุ่นใหม่ อาจใช้เวลาสักครู่…")
        self.render()
        def run():
            try:
                if isinstance(asset, updates.update_kit.Update):
                    updates.install_update(asset)
                    path = True
                else:
                    path = updates.download(asset, Path.home() / "Downloads" / "NONG ZUUS" / asset.version)
            except Exception:
                path = None
            self.downloaded.emit(path)
        threading.Thread(target=run, daemon=True).start()

    def download_result(self, path):
        self.updating = self.installing = False
        self.setEnabled(True)
        if path is True:
            QApplication.quit()
            return
        self.render()
        if not path:
            self.release_status.setText("อัปเดตไม่สำเร็จ ยังใช้รุ่นเดิมอยู่ ปิดตัวรับและ ngrok แล้วตรวจเครือข่ายและพื้นที่ว่างก่อนลองใหม่")
            return
        self.release_status.setText("ตรวจไฟล์แล้ว • บันทึกใน Downloads/NONG ZUUS")
        if self.safe_update() and question(
                self, "อัปเดต NONG ZUUS", f"ออกจากแอปแล้วเปิดดิสก์ติดตั้งรุ่น {self.available_release.version} หรือไม่?"):
            if self.safe_update():
                if QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                    self.close()

    def spawn(self):
        self.phase = "idle"
        self.intent = self.challenge = self.address = ""
        self.test_id = self.api_identity = ""
        self.quote_pending = False
        self.api_ready = None
        self.next_manage = False
        self.next_fallback = False
        self.fallback.setChecked(False)
        self.manage.setChecked(False)
        self.waiting = False
        self.state = {}
        self.picker.reset()
        self.last = time.time()
        self.last_response = self.last
        self.verified_pending = None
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

    def check_health(self, nonce):
        agent, address = self.agent, self.address
        if agent is None or self.phase not in ("record", "demo"):
            self.reply_health(agent, nonce, False)
            return

        def check():
            self.health_result.emit(agent, nonce, tunnel.record_health(agent, address))

        threading.Thread(target=check, daemon=True).start()

    def reply_health(self, agent, nonce, ok):
        if agent is self.agent and self.phase in ("record", "demo"):
            self.send("record_health_reply", nonce=nonce, ok=bool(ok and agent and agent.poll() is None))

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
            if action == "report":
                if self.history_dialog:
                    self.history_dialog.display(msg)
                continue
            if action == "record_health":
                self.check_health(msg["nonce"])
                continue
            if action == "status":
                self.waiting = False
                self.last_response = time.time()
            if action == "quote_test":
                self.quote_pending = False
                data = msg.get("result") or {}
                if self.phase == "record":
                    if (not msg.get("error") and data.get("event") == "TEST" and self.test_id
                            and self.test_id == data.get("signal_id") == self.state.get("test_id")
                            and self.state.get("connected") and self.state.get("identity") == self.link_identity):
                        QApplication.clipboard().setText(json.dumps(data, separators=(",", ":")))
                        self.note.setText(f"คัดลอก TEST จาก MT5 แล้ว • Entry {data['entry']}   TP {data['tp']}   SL {data['sl']}")
                    else:
                        self.note.setText("ยังไม่ได้คัดลอก • ตรวจบัญชี การเชื่อมต่อ และราคา GOLD ใหม่ใน MT5")
                self.render()
                continue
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
                if self.phase == "refreshing_review":
                    self.phase = "idle"
                if self.phase in ("linking", "record") and review_required(result):
                    self.problem("หยุดรับสัญญาณเพื่อตรวจรอบก่อนใน MT5")
                    continue
                if self.phase == "demo":
                    self.wizard.finish(result.get("demo") or {})
                if self.phase == "record" and self.test_id != result.get("test_id"):
                    self.note.setText(result.get("test_error") or "รอบ TEST เปลี่ยน • เปิดตัวรับใหม่")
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
                        self.fallback.setChecked(False)
                        self.manage.setChecked(False)
                        if self.phase == "idle":
                            self.note.clear()
                    self.picker.scan()
                if self.api_identity != result["identity"] or result["issue"]:
                    self.api_identity, self.api_ready = "", None
                    self.manage.setChecked(False)
                if self.verified_pending and self.phase == "binding":
                    pending, self.verified_pending = self.verified_pending, None
                    self.phase = "idle"
                    if result["identity"] and pending["identity"] == result["identity"] and not result["issue"]:
                        self.check_required = False
                        self.api_identity = result["identity"]
                        self.api_ready = pending["allowed"]
                    else:
                        self.check_required = True
                        self.note.setText("บัญชีเปลี่ยน กรุณาตรวจอีกครั้ง")
                    self.picker.scan()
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
                if isinstance(result, dict) and result.get("pending"):
                    self.phase = "record"
                    self.note.setText("ยังไม่เริ่มเดโม • รอ HTTPS พร้อมแล้วกดยืนยันอีกครั้ง ไม่ต้องส่ง TEST ซ้ำ")
                    self.render()
                    self.tick()
                    continue
                self.wizard.key = result
                self.tabs.setCurrentWidget(self.tv_page)
                self.test_id = ""
                self.tick()
            elif action == "skip_demo":
                self.note.setText(result)
                if self.phase == "record":
                    self.halt()
                self.tabs.setCurrentIndex(0)
            elif action == "verify_active":
                self.verified_pending = result
                self.send("status")
            elif action == "account":
                self.phase = "idle"
                if self.request_identity != self.state.get("identity"):
                    self.problem("บัญชีเปลี่ยน กดตรวจสอบบัญชี MT5 อีกครั้ง")
                    continue
                self.check_required = False
                self.api_identity = self.request_identity
                self.api_ready = result
                self.note.setText("ตรวจบัญชีแล้ว")
                self.tick()
            elif action in ("review_management", "review_session"):
                # The reply only acknowledges the review. Wait for a new snapshot
                # before offering any action, including another outstanding review.
                self.phase = "refreshing_review"
                self.note.setText(result)
                self.tick()
            elif action in ("preview", "bind"):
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
                if self.phase != "linking" or review_required(self.state):
                    self.problem("ตรวจสถานะบอทและรอบก่อนใน MT5")
                    continue
                if self.intent:
                    self.send("start", identity=self.intent, manage=self.next_manage, fallback=self.next_fallback)
                else:
                    self.test_id = result
                    self.phase = "record"
                    self.note.setText("ตรวจ HTTPS ผ่านแล้ว คัดลอก Webhook ไปยัง TradingView เพื่อส่ง TEST")
            elif action == "start":
                self.phase = "arming"
            elif action in ("copy", "copy_v2", "copy_v3") and self.phase == "record":
                QApplication.clipboard().setText(result)
                target = "TEST และ PlanB" if action == "copy" else "PlanB V." + action[-1]
                self.note.setText(f"คัดลอก URL สำหรับ {target} แล้ว • วางในช่อง Webhook ของ TradingView เท่านั้น")
            self.render()

    def safe_idle(self):
        s = self.state
        return bool(self.phase == "idle" and s.get("mode") in ("stopped", "review")
                    and s.get("stop_set") and s.get("health") == "offline"
                    and not s.get("active") and not s.get("challenge"))

    def review_request(self):
        s = self.state
        if (not self.safe_idle() or not s.get("bound") or not s.get("identity") or s.get("issue")
                or s.get("needs_verification") or self.check_required):
            return None
        if s.get("management_review"):
            return "review_management", dict(identity=s["identity"], review=dict(s["management_review"]))
        previous = s.get("session_review") or {}
        if s["mode"] == "review" and previous.get("token") and not previous.get("blocked"):
            return "review_session", dict(identity=s["identity"], token=previous["token"], confirmed=True)

    def review_previous(self):
        request = self.review_request()
        if not request:
            return
        action, args = request
        mode = self.state["mode"]
        if action == "review_management":
            title, reason = "ตรวจผลจัดการไม้", args["review"]["label"]
        else:
            title, reason = "ตรวจรอบก่อน", self.state["session_review"]["reason"]
        if not question(self, title, f"{self.state['account']}\n{reason}\n\n"
                        "ตรวจรายการใน Trade และ History ของบัญชีเดิมใน MT5 แล้วใช่ไหม?\n"
                        "ยืนยันเพื่อบันทึกผลตรวจ บอทยังหยุดอยู่และจะไม่ส่งคำสั่ง"):
            return
        if mode != self.state.get("mode") or request != self.review_request():
            self.note.setText("บัญชีหรือรอบเปลี่ยนไป กรุณาตรวจ MT5 อีกครั้ง")
            return
        self.phase = "reviewing"
        self.note.clear()
        self.render()
        self.send(action, **args)

    def render(self):
        s = self.state
        idle = self.phase == "idle" and bool(s) and s.get("health") == "offline"
        running = self.phase in ("arming", "trading")
        review = review_required(s)
        ready = self.safe_idle() and not review
        if review:
            self.manage.setChecked(False)
            self.fallback.setChecked(False)
        self.picker.controls()
        self.mt5.setEnabled(idle)
        self.guide.setEnabled(True)
        self.history.setEnabled(bool(s) and self.phase not in ("stopping","error","switching"))
        if self.history_dialog and (not self.history.isEnabled() or self.history_dialog.identity != s.get("identity")
                                    or (s.get("issue") and self.history_dialog.identity)):
            self.history_dialog.reject()
        self.render_latest(s if self.phase not in ("switching","error","arming","linking") else {})
        self.token.setEnabled(ready)
        self.bind.setEnabled(bool(self.safe_idle() and (s.get("bound") or not review)))
        self.bind.setText("ตรวจสอบบัญชี MT5" if s.get("bound") else "ผูกเดโม")
        self.manage.setEnabled(bool(ready and not s["issue"] and self.api_ready
                                     and self.api_identity == s["identity"]))
        self.fallback.setEnabled(bool(ready and s["identity"] and not s["issue"] and not s["real"]))
        self.api.setText("สิทธิ์ MT5 API พร้อมสำหรับบัญชีนี้" if self.api_ready else
                         "MT5 API ไม่อนุญาตให้จัดการอัตโนมัติ • แอปไม่ได้เปลี่ยนสิทธิ์" if self.api_ready is False
                         else "กดตรวจสอบบัญชี MT5 เพื่อดูสิทธิ์จัดการผ่าน API")
        self.chrome.setEnabled(True)
        self.check.setEnabled(not self.updating)
        can_update = self.safe_update()
        self.download.setEnabled(bool(can_update and not self.updating and self.available_release))
        hint = ""
        if self.available_release and not self.updating:
            if review and not isinstance(self.available_release, updates.update_kit.Update):
                hint = "ตรวจรายการค้างใน MT5 ให้ครบก่อนใช้ตัวติดตั้งแบบดิสก์"
            elif not can_update:
                hint = "รอให้งานปัจจุบันเสร็จ หยุดบอท และปิดตัวรับกับ ngrok ก่อนอัปเดต"
            elif review:
                hint = "อัปเดตได้ทันที รายการที่รอตรวจใน MT5 จะยังอยู่หลังเปิดแอปใหม่"
        self.update_hint.setText(hint)
        self.update_hint.setVisible(bool(hint))
        self.releases.setEnabled(True)
        recording = self.phase == "record" and bool(self.test_id) and not review
        retrying = bool(s.get("retrying"))
        self.message.setEnabled(recording and not retrying and not self.quote_pending and bool(s.get("connected")))
        self.probe.setEnabled(recording and not retrying)
        self.end_test.setEnabled(self.phase == "record")
        if review:
            self.proof.setText("ตรวจรอบก่อนใน MT5 ให้เรียบร้อยก่อนรับสัญญาณ")
        elif recording and retrying:
            self.proof.setText("กำลังตรวจ HTTPS อีกครั้ง • รอเชื่อมต่อก่อนส่ง ห้ามส่ง Alert ซ้ำ")
        elif recording:
            stamp = s.get("test") if s.get("connected") and self.test_id == s.get("test_id") else ""
            self.proof.setText((f"รับ TEST รอบนี้แล้ว {stamp} • ตรวจเทียบกับประวัติแจ้งเตือนใน TradingView" if stamp
                                else "รอข้อความทดสอบ • ตรวจ URL และข้อความใน TradingView") + "\n" + self.test_id)
        else:
            tested = s.get("progress", {}).get("tested") and s.get("configured")
            self.record.setText("ทดสอบอีกครั้ง • รับเพื่อบันทึก" if tested else "รับเพื่อบันทึก")
            self.proof.setText("รับ TEST ผ่าน CLI ตรงกับบัญชีและ Webhook นี้แล้ว • การซ้อมเดโมต้องรับ TEST ใหม่"
                               if tested and s["progress"].get("cli") else
                               "ผ่าน TEST แล้ว • กดเริ่มทำงานได้โดยไม่ต้องทดสอบซ้ำ" if tested
                               else "กดรับเพื่อบันทึก แล้วคัดลอก URL และข้อความแยกกัน • ไม่ส่งออเดอร์")
        self.preview.setEnabled(bool(ready and not s["issue"] and not s["real"]))
        self.record.setEnabled(bool(ready and s.get("identity") and not s.get("issue") and not self.check_required))
        self.stream_hint.setVisible(recording)
        self.streams.setVisible(recording)
        if not recording:
            self.streams.setChecked(False)
        for button in (self.copy, self.copy_v2, self.copy_v3):
            button.setEnabled(recording and not retrying)
        pending = next_step(s.get("progress", {}), s.get("real"), s.get("configured"))
        self.review.setText("ตรวจผลจัดการไม้" if s.get("management_review") else "ตรวจรอบก่อน")
        self.review.setEnabled(bool(self.review_request()))
        self.start.setEnabled(bool(ready and not s["issue"] and s["identity"] and not pending
                                   and not self.check_required and s["configured"] and s["clock"] and s["clock"][0] == 1))
        self.stop.setEnabled(self.phase in ("linking", "record", "arming", "trading") or (self.phase=="diagnosing" and self.agent is not None))
        self.wizard.render()
        if review:
            self.wizard.intro.setText("ตรวจรายการใน MT5")
            self.wizard.summary.setText("1. ตรวจว่า MT5 แสดงบัญชีที่ใช้ในรอบก่อน\n"
                                        "2. ดูสถานะที่เปิดอยู่และคำสั่งรอในแท็บ Trade\n"
                                        "3. เทียบผลคำสั่งกับแท็บ History หากยังไม่แน่ใจ ห้ามส่งซ้ำ\n\n"
                                        f"เมื่อตรวจครบแล้ว กด “{self.review.text()}” ด้านล่าง บอทจะยังหยุดอยู่")
            for widget in (*self.wizard.rows, self.wizard.saved, self.wizard.more, self.wizard.skip, self.wizard.caption):
                widget.hide()
            for button, _ in self.wizard.history:
                button.setEnabled(False)
            self.wizard.skip.setEnabled(False)
            self.demo_start.setEnabled(False)
        headings = {"diagnosing":"กำลังตรวจระบบ…", "demo":"ทดสอบเดโมหนึ่งไม้","switching":"กำลังสลับบัญชีใน MT5…", "linking":"กำลังตรวจ HTTPS…", "record":"บันทึกอย่างเดียว", "arming":"ตรวจบัญชีก่อนเริ่ม",
                    "reviewing":"กำลังบันทึกผลตรวจ…", "refreshing_review":"กำลังตรวจสถานะล่าสุด…",
                    "binding":"กำลังตรวจบัญชี MT5…" if s.get("bound") else "กำลังผูกบัญชีเดโม…", "preview":"กำลังซ้อม ไม่ส่งคำสั่ง", "stopping":"กำลังหยุด…",
                    "error":"ตรวจการเชื่อมต่อไม่ได้"}
        self.head.setText(headings.get(self.phase, LABELS.get(s.get("mode"), "กำลังตรวจเครื่อง…")))
        self.stop.setVisible(self.stop.isEnabled() or self.phase in ("stopping","trading","arming","record","linking"))
        self.start.setVisible(self.stop.isHidden() and not review)
        self.review.setVisible(self.stop.isHidden() and review)
        self.download.setVisible(bool(self.available_release))
        self.practice.setEnabled(not review)
        self.practice.setVisible(bool(s.get("identity") and not s.get("real") and not review))
        self.options.setText(("−  " if self.options.isChecked() else "＋  ") +
                             ("จัดการออเดอร์อัตโนมัติรอบถัดไป" if self.manage.isChecked() else "ตั้งค่าการจัดการออเดอร์"))
        demo = self.phase == "demo"
        self.record.setVisible(not (recording or demo))
        for button in (self.message,self.copy,self.probe,self.end_test):
            button.setVisible(recording)
        self.alert_tip.setVisible(recording or demo)
        self.demo_warning.setVisible(self.demo_start.isEnabled() or demo)
        self.demo_start.setVisible(self.demo_start.isEnabled())
        self.buy_copy.setVisible(self.buy_copy.isEnabled())
        self.cancel_demo.setVisible(self.cancel_demo.isEnabled())
        self.close_demo.setVisible(self.close_demo.isEnabled())
        if not s:
            self.results.clear()
            self.results.hide()
            self.link_state.hide()
            self.alert.hide()
            self.info.clear()
            if self.phase != "switching":
                self.account.clear()
            return
        self.account.setText("รอตรวจบัญชี MT5" if s.get("needs_verification") else
                             s["account"] + ("   ·   GOLD" if s["identity"] else ""))
        self.account.setStyleSheet("font-weight:600; color:#a3372b;" if s["real"] else "color:#486474;")
        check = s["clock"][1] if s["clock"] else "กำลังตรวจเวลา…"
        connection = ("กำลังเชื่อมต่อใหม่" if retrying else "เชื่อมแล้ว" if s.get("connected") else
                      "กำลังตรวจ" if self.phase in ("record","trading","demo","linking") else
                      "ปิดอยู่" if s["configured"] else "ยังไม่ได้ตั้งค่า")
        self.link_state.setText("รับสัญญาณ  ·  " + connection)
        self.link_state.show()
        management = "เปิด" if running and self.next_manage else "เปิดรอบถัดไป" if self.manage.isChecked() else "ปิด"
        extra = "เปิด" if s.get("fallback") else "เปิดรอบถัดไป" if self.fallback.isChecked() else "ปิด"
        self.info.setText(f"CastleMarket-Server   ·   GOLD   ·   Hedging\n{check}\nWebhook {connection}\nCANCEL / BREAKEVEN   {management}"
                          + (f"\nVirtual Stop + FILLED Recovery   {extra}" if not s["real"] else ""))
        issue = s.get("issue") or ""
        action = ""
        previous = s.get("session_review") or {}
        if review and self.phase == "idle" and not self.safe_idle():
            issue = "ยังยืนยันการหยุดไม่ได้ กรุณาตรวจสถานะบอทและปิดตัวรับสัญญาณ"
        elif idle and review and s.get("bound") and s.get("needs_verification"):
            issue, action = "มีรอบก่อนที่ต้องตรวจ กรุณายืนยันประเภทบัญชีเดิมใน MT5", "ตรวจสอบบัญชี MT5"
        elif idle and s.get("bound") and s.get("needs_verification"):
            issue, action = "พบ MT5 แล้ว กรุณายืนยันประเภทบัญชีก่อนใช้งาน", "ตรวจสอบบัญชี MT5"
        elif idle and issue.startswith("เปิด MT5 ตัวที่ใช้ติดตั้ง"):
            issue, action = "เปิด MT5 แล้วเข้าสู่ระบบด้วยบัญชีของคุณ", "เปิด MT5"
        elif idle and review and not issue:
            if self.check_required and s["identity"]:
                issue, action = "ยืนยันบัญชีเดิมใน MT5 เพื่อตรวจรอบก่อน", "ตรวจสอบบัญชี MT5"
            elif s.get("management_review"):
                issue = "ตรวจผลจัดการไม้ใน Trade และ History ของบัญชีเดิม"
            elif previous.get("blocked"):
                issue = previous["blocked"]
            elif self.review.isEnabled():
                issue = previous.get("reason") or "ตรวจ Trade และ History ของรอบก่อนใน MT5"
            else:
                issue = "ยังตรวจรอบก่อนไม่ได้ กรุณาตรวจบัญชีเดิมใน MT5"
        elif idle and not s["bound"]:
            issue = issue or "เลือกบัญชีทดลองเพื่อตั้งค่าครั้งแรก"
            action = "ไปที่บัญชี MT5"
        elif idle and not issue:
            if self.check_required and s["identity"]:
                issue, action = "บัญชีเปลี่ยน กรุณาตรวจสอบก่อนเริ่ม", "ตรวจสอบบัญชี MT5"
            elif not s.get("clock") or s["clock"][0] != 1:
                issue, action = check, "ตรวจระบบ"
            elif pending:
                issue, action = pending
            elif s.get("mode") != "stopped" or not s.get("stop_set"):
                issue, action = "ตรวจสถานะหยุดของบอทก่อนเริ่ม", "ตรวจระบบ"
        self.issue.setText(issue)
        self.resolve.setText(action)
        self.resolve.setVisible(bool(action))
        self.alert.setVisible(bool(issue))
        self.note.setVisible(bool(self.note.text() and self.note.text() not in (issue,s.get("issue"),s.get("system_issue"))))
        extra = previous.get("reason") or s.get("system_issue")
        if extra in (issue, s.get("issue"), check):
            extra = ""
        # The desktop snapshot can predate the guided demo. Do not show stale zeroes during a trade.
        counts = "" if demo else s["counts"]
        self.results.setText("\n".join(filter(None, [counts, extra])))
        self.results.setVisible(bool(self.results.text()))
        if running and s["real"]:
            self.note.setText("บัญชีเงินจริง • ตรวจขนาดล็อตและรายการใน MT5")

    def resolve_issue(self):
        if self.phase != "idle" or self.state.get("health") != "offline":
            return
        button = {"เปิด MT5":self.mt5, "ตรวจสอบบัญชี MT5":self.bind, "ตรวจระบบ":self.inspect_button}.get(self.resolve.text())
        if button:
            button.click()
        elif self.resolve.text() == "ไปที่บัญชี MT5":
            self.wizard.account()
        elif self.resolve.text() == "ไปซ้อม":
            self.wizard.practice()
        elif self.resolve.text() == "ไปที่ TradingView":
            self.wizard.tv()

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
        self.next_fallback = False
        self.fallback.setChecked(False)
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
        if not self.safe_idle() or (review_required(self.state) and not self.state.get("bound")):
            return
        if self.state.get("bound") and self.state.get("needs_verification"):
            self.manage.setChecked(False)
            self.api_ready = None
            self.note.clear()
            self.check_required = True
            self.verified_pending = None
            self.phase = "binding"
            self.render()
            self.send("verify_active")
            return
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
        if not self.preview.isEnabled() or not self.safe_idle() or review_required(self.state):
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
        if not self.safe_idle() or review_required(self.state):
            return
        if trade and not self.start.isEnabled():
            return
        if trade and next_step(self.state.get("progress", {}), self.state["real"], self.state["configured"]):
            self.render()
            return
        if not trade and not self.record.isEnabled():
            return
        self.link_identity = self.state["identity"]
        self.intent = self.state["identity"] if trade else ""
        self.next_manage = bool(trade and self.manage.isChecked() and self.manage.isEnabled()
                                and self.api_identity == self.intent)
        self.next_fallback = bool(trade and self.fallback.isChecked() and self.fallback.isEnabled()
                                  and not self.state["real"])
        self.fallback.setChecked(False)
        self.manage.setChecked(False)
        if trade and not packages_ok():
            self.note.setText("ตรวจส่วนประกอบ Mac ไม่ผ่าน • กดตรวจระบบเพื่อดูรายละเอียด")
            self.render()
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
        if review_required(self.state) or self.link_identity != self.state.get("identity") or self.state.get("issue"):
            self.problem("บัญชีเปลี่ยน กรุณาตรวจสอบใหม่")
            return
        self.send("link", public=url, save=not self.intent, identity=self.link_identity)

    def confirm_real(self):
        challenge = self.challenge
        if not challenge or self.phase != "arming":
            return
        dialog = QMessageBox(QMessageBox.Warning, "ยืนยันบัญชีเงินจริง",
                             f"{self.state['account']}  /  CastleMarket-Server  /  GOLD\n"
                             "บอทจะส่งออเดอร์อัตโนมัติและอาจทำให้สูญเสียเงินได้\n"
                             "Market ที่ระบุรุ่นแต่ไม่มีเวลาส่งใช้เวลารับ ตรวจความล่าช้าต้นทางไม่ได้\n"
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

    def render_latest(self, s):
        entry = s.get("entry", "") if s.get("identity") and not s.get("issue") else ""
        self.latest.setVisible(bool(entry))
        notice = s.get("chart_notice", "") if entry else ""
        self.chart_notice.setText(notice.replace("\n", " • "))
        self.chart_notice.setVisible(bool(notice))
        if not entry:
            self.entry_title.clear()
            self.entry_message.clear()
            return
        title, *details = entry.splitlines()
        result = " • ".join(details) if details else title
        if not details:
            title = ""
        if result.startswith(("ไม่เข้าไม้", "ยังยืนยันไม่ได้", "ผลยังไม่ยืนยัน", "อ่านประวัติไม่ได้")):
            bg, ink = "#fff0e5", "#943e15"
        elif result.startswith("เข้าไม้แล้ว"):
            bg, ink = "#dff4eb", "#08644d"
        else:
            bg, ink = "#e6eef3", "#345369"
        self.latest.setStyleSheet(f"QWidget#latest {{background:{bg}; border-radius:10px;}}")
        self.entry_title.setText("สัญญาณล่าสุดของบอท" + ("    ·    " + title if title else ""))
        self.entry_message.setText(result)
        self.entry_message.setStyleSheet(f"color:{ink}; font-weight:600;")
        self.entry_message.setToolTip(s.get("entry_prices", ""))

    def show_history(self):
        if not self.state:
            return
        if self.history_dialog:
            self.history_dialog.raise_()
            return
        dialog = ReportDialog(self)
        self.history_dialog = dialog
        dialog.finished.connect(self.close_history)
        dialog.show()
        dialog.refresh()

    def close_history(self):
        dialog, self.history_dialog = self.history_dialog, None
        if dialog:
            dialog.deleteLater()

    def problem(self, message):
        self.note.setText(message)
        if self.phase in ("preview", "binding", "reviewing", "refreshing_review", "idle"):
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
        self.quote_pending = False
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
        if self.installing:
            event.ignore()
            return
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
    if "--after-update" in sys.argv:
        wine_env()
    restart = updates.update_kit.ready()
    global_guard = (SUPPORT / "panel.lock").open("a")
    guard = (ENV / "panel.lock").open("a")
    try:
        deadline = time.monotonic() + 60 if restart else 0
        while True:
            try:
                fcntl.flock(global_guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.15)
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
