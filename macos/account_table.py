"""Native, masked account view. No logins, paths or credentials in Qt."""
from PySide6.QtCore import Qt, QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)


class AccountTable(QWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.serial = 0
        self.busy = False
        self.data = {}
        self.visible_rows = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.heading = QLabel("บัญชีที่พบใน MT5 (0)")
        bar.addWidget(self.heading, 1)
        bar.addWidget(QLabel("เลขท้าย"))
        self.search = QLineEdit()
        self.search.setAccessibleName("ค้นหาด้วยเลขท้าย")
        self.search.setMaximumWidth(85)
        self.search.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{0,4}"), self))
        self.search.setClearButtonEnabled(True)
        bar.addWidget(self.search)
        self.refresh = QPushButton("รีเฟรช")
        bar.addWidget(self.refresh)
        layout.addLayout(bar)
        self.grid = QTableWidget(0, 2)
        self.grid.setHorizontalHeaderLabels(["บัญชี", "ที่มา"])
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.grid.verticalHeader().hide()
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.grid.setFixedHeight(126)
        self.grid.setShowGrid(False)
        self.grid.setAlternatingRowColors(True)
        self.grid.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.grid.verticalHeader().setDefaultSectionSize(31)
        self.hint_style = "color:#4d6977; font-size:13px;"
        self.search.setPlaceholderText("ค้นหา")
        self.grid.setStyleSheet("QTableWidget {background:white; gridline-color:#dde5ea;"
                                "selection-background-color:#106853; selection-color:white}")
        layout.addWidget(self.grid)
        row = QHBoxLayout()
        self.include = QCheckBox("แสดงบัญชีที่บันทึกไว้ด้วย")
        self.switch = QPushButton("สลับบัญชีที่เลือก")
        row.addWidget(self.include, 1)
        row.addWidget(self.switch)
        layout.addLayout(row)
        self.hint = QLabel()
        self.hint.setTextFormat(Qt.PlainText)
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(self.hint_style)
        layout.addWidget(self.hint)
        self.refresh.clicked.connect(self.scan)
        self.switch.clicked.connect(panel.confirm_switch)
        self.search.textChanged.connect(self.populate)
        self.include.toggled.connect(self.populate)
        self.grid.itemSelectionChanged.connect(self.controls)
        self.switch.setEnabled(False)
        self.refresh.setEnabled(False)

    def reset(self):
        self.serial += 1
        self.busy = False
        self.data = {}
        self.hint.clear()
        self.populate()

    def scan(self):
        s = self.panel.state
        if (self.busy or self.panel.phase != "idle" or s.get("health") != "offline"
                or self.panel.tabs.currentWidget() != self.panel.account_page):
            return
        self.reset()
        self.search.clear()
        self.busy = True
        self.heading.setText("กำลังค้นหาบัญชี…")
        self.controls()
        self.panel.send("list_accounts", request=self.serial)

    def loaded(self, msg):
        if msg.get("request") != self.serial or not self.busy:
            return
        self.busy = False
        self.data = msg.get("result") or {}
        self.populate()
        if msg.get("error"):
            self.hint.setText(msg["error"])
            self.hint.show()

    def populate(self):
        query = self.search.text()
        self.visible_rows = [r for r in self.data.get("rows", [])
                             if (self.include.isChecked() or r["source"] in ("ใช้งานอยู่", "Navigator"))
                             and r["suffix"].endswith(query)]
        self.grid.clearSelection()
        self.grid.setRowCount(len(self.visible_rows))
        for i, r in enumerate(self.visible_rows):
            for j, text in enumerate((r["label"], r["source"])):
                if j == 1:
                    text = {"Navigator":"รายชื่อใน MT5", "ใช้งานอยู่":"●  บัญชีปัจจุบัน"}.get(text,text)
                cell = QTableWidgetItem(text)
                if r["source"] == "ใช้งานอยู่":
                    font = cell.font()
                    font.setBold(True)
                    cell.setFont(font)
                self.grid.setItem(i, j, cell)
        self.heading.setText(f"บัญชีที่พบใน MT5 ({len(self.visible_rows)})")
        self.controls()

    def selected(self):
        indices = self.grid.selectionModel().selectedRows()
        if indices and indices[0].row() < len(self.visible_rows):
            return self.visible_rows[indices[0].row()]

    def controls(self):
        s = self.panel.state
        self.setVisible(True)
        idle = self.panel.phase == "idle" and s.get("health") == "offline" and not self.busy
        self.refresh.setEnabled(idle)
        self.include.setEnabled(idle)
        self.search.setEnabled(idle)
        self.grid.setEnabled(idle)
        row = self.selected()
        ready = (idle and s.get("mode") == "stopped" and s.get("stop_set")
                 and not s.get("management_review") and not s.get("issue")
                 and s.get("identity") and s["identity"] == self.data.get("identity"))
        self.switch.setEnabled(bool(ready and row and row["token"]))
        if not self.data:
            return
        if self.data.get("issue"):
            message = self.data["issue"]
        elif not self.data["opened"]:
            message = "เปิด MT5 ตัวที่ผูกไว้ แล้วกดรีเฟรช"
        elif not self.data["complete"]:
            message = "อ่านรายการไม่ครบ เปิด Navigator หรือสลับใน MT5 แล้วกดรีเฟรช"
        elif row and row["collision"]:
            message = "เลขท้ายซ้ำกัน กรุณาสลับใน MT5 แล้วกดรีเฟรช"
        elif not self.visible_rows and self.search.text():
            message = "ไม่พบเลขท้ายที่ค้นหา"
        elif self.include.isChecked():
            message = "ประวัติอาจมีบัญชีที่ลบแล้ว หากไม่มีรหัสที่บันทึกไว้ให้ล็อกอินใน MT5 เอง"
        else:
            message = "เลือกบัญชีที่ต้องการ แล้วกดสลับบัญชี"
        self.hint.setText("" if message == s.get("issue") else message)
        self.hint.setVisible(bool(self.hint.text()))
        self.hint.setToolTip("ตรวจเมื่อ " + self.data.get("checked",""))
