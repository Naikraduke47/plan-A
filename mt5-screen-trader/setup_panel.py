"""Owner-operated setup. There is no Start trading action in this window."""
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tkinter as tk
from tkinter import ttk

from bot_status import inspect_state, latest_test
from first_run import needs_setup
from demo_target import read_trade_target, read_target
from panel_state import run_control
from receiver import STATE, check_tunnel
from releases import VERSION, download

HERE = Path(__file__).resolve().parent
SHELL = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
BLUE, INK = "#006c77", "#10384b"


def chrome(url):
    for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if os.environ.get(var):
            exe = Path(os.environ[var]) / "Google/Chrome/Application/chrome.exe"
            if exe.is_file():
                subprocess.Popen([str(exe), url])
                return "เปิด Chrome แล้ว ให้เจ้าของเข้าสู่ระบบเอง"
    return "ไม่พบ Chrome ในตำแหน่งมาตรฐาน เปิดเองที่ " + url


def run_script(filename, *args):
    env = os.environ.copy()
    env["PSMODULEPATH"] = str(SHELL.parent / "Modules")
    cmd = ([SHELL, "-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-File"] if filename.endswith(".ps1")
           else [Path(sys.executable).with_name("python.exe"), "-B"])
    subprocess.run([*cmd, HERE / filename, *args], cwd=HERE, env=env, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def probe_text(test_id):
    data = json.loads((HERE / "TradingView-test.json").read_text(encoding="utf-8-sig"))
    # TradingView warns about placeholders embedded inside a longer JSON string.
    # Keep the dynamic timestamp in sent_at only, with a fresh ID per setup window.
    data["signal_id"] = test_id
    return json.dumps(data, separators=(",", ":"))


def account_controls(snapshot):
    if snapshot.rows.get("บัญชีที่ตั้งไว้", (None,))[0] == 0:
        return ("ครั้งแรกให้ล็อกอินเดโม CastleMarket-Server แบบ Hedging เปิดกราฟ GOLD และใช้เมนูภาษาอังกฤษ",
                "เปิด MT5 / เชื่อมเดโมครั้งแรก", "setup", "ยังไม่มี MT5 • เปิดหน้าดาวน์โหลด", "mt5")
    return ("หากต้องการเปลี่ยนบัญชี ให้สลับใน MT5 ตัวเดิม เปิดกราฟ GOLD แล้วกดตรวจสอบบัญชี",
            "ตรวจสอบบัญชี MT5", "account", "เปิด MT5", "open_mt5")


def task(action, test_id, release):
    s = inspect_state(STATE)
    if s.mode != "stopped" or not s.stop_set or s.health not in ("offline","record-only"):
        return "ตรวจสถานะไม่ได้ กรุณาหยุดบอทก่อน"
    if action == "stop" and s.health == "record-only":
        return run_control("Stop", s) or "ปิดตัวรับทดสอบแล้ว"
    if action == "test" and s.health == "record-only":
        row = latest_test(STATE / "alerts.sqlite3")
        if row and row[1] == test_id:
            return "รับ TEST รอบนี้แล้ว " + row[0] + " • ตรวจว่า Alert หยุดแล้วและปิดตัวรับ"
        return "ยังไม่พบ TEST รอบนี้ ตรวจ Alert Log, URL และข้อความ"
    if action == "url" and s.health == "record-only" and check_tunnel(STATE) == "ready":
        url = (STATE / "webhook-url.txt").read_text(encoding="utf-8").strip()
        key = (STATE / "route.key").read_text(encoding="ascii")
        if re.fullmatch(r"https://[a-zA-Z0-9.-]+/tv/[a-zA-Z0-9_-]{43}", url) and url.endswith("/"+key):
            return ("clipboard", url)
    if action in ("url", "test"):
        return "ตรวจตัวรับทดสอบและ URL ของ ngrok ก่อน"
    if s.health != "offline":
        return "ปิดตัวรับทดสอบก่อนทำขั้นตอนนี้"
    if action == "setup":
        if needs_setup(STATE.parent):
            run_script("first_run.py","setup")
        return "ยังไม่ได้เชื่อมเดโม" if needs_setup(STATE.parent) else "เชื่อมแล้ว • ตรวจเลขท้ายบัญชีด้านบน"
    if action == "open_mt5":
        from first_run_ui import open_terminal
        path = STATE.parent / "trade-target.json"
        target = read_trade_target(path) if path.exists() else read_target(STATE.parent / "demo-target.json")
        open_terminal(target.terminal)
        return "หลังสลับบัญชีใน MT5 ให้กดตรวจสอบบัญชี"
    if action == "preview":
        if s.terminal.issue or not s.terminal.identity or s.terminal.real:
            return "ต้องใช้บัญชีทดลองที่เปิดกราฟ GOLD เท่านั้น"
        run_script("preview_orders.py","--kind","all")
        return "ซ้อมครบทั้ง 4 ฟอร์มแล้ว ไม่มีการส่งออเดอร์"
    if action == "ngrok":
        run_script("install-agent.ps1","-Step","LinkNgrok")
        return "บันทึกข้อมูลเชื่อมต่อ ngrok บนเครื่องแล้ว"
    if action == "receive":
        extra = ["-ExistingWebhook"] if (STATE / "webhook-url.txt").exists() else []
        run_script("start-receiver.ps1","-RecordOnly",*extra)
        return "เปิดรับแบบบันทึกเท่านั้น คัดลอก URL และข้อความ TEST ทีละรายการ"
    if action == "download" and release:
        file = download(release, STATE.parent / "Updates" / release.version)
        os.startfile(file.parent)
        return "ตรวจ SHA-256 ผ่านแล้ว ปิดแอปก่อนเปิดตัวติดตั้งด้วยตนเอง"
    return "ตรวจสถานะตัวรับหรือรุ่นที่เผยแพร่อีกครั้ง"


class SetupPanel:
    def __init__(self, parent):
        self.parent = parent
        self.pending = None
        self.test_id = f"tv-test-{secrets.randbelow(10**18):018d}"
        self.window = w = tk.Toplevel(parent.root,bg="white")
        w.title("NONG ZUUS.  •  ตั้งค่า")
        w.transient(parent.root)
        w.protocol("WM_DELETE_WINDOW",self.close)
        w.grab_set()
        self.status = tk.StringVar(w,value="เลือกขั้นตอนที่ต้องการ • บอทยังหยุดอยู่")
        self.account = tk.StringVar(w)
        tk.Label(w,textvariable=self.account,bg=INK,fg="white",pady=10).pack(fill="x")
        tabs = ttk.Notebook(w)
        tabs.pack(fill="both",expand=True,padx=12,pady=10)
        def page(name):
            f = tk.Frame(tabs,bg="white",padx=14,pady=8)
            tabs.add(f,text=name)
            return f
        def note(text, value=None):
            tk.Label(f,text=text,textvariable=value,bg="white",fg=INK,justify="left",anchor="w",
                     wraplength=460,font=("Leelawadee UI",12)).pack(fill="x",pady=4)
        def button(label, key):
            widget = tk.Button(f,text=label,command=lambda:self.start(key),relief="flat",fg=BLUE,bg="#e9f5f5",
                               font=("Leelawadee UI",12,"bold"))
            widget.pack(fill="x",pady=3)
            return widget
        f = page(" 1  บัญชี MT5 ")
        self.account_hint = tk.StringVar(w)
        self.controls = self.check_after = None
        note("", self.account_hint)
        self.primary = button("", "account")
        self.secondary = button("", "open_mt5")
        note("ตรวจประเภทและเลขท้ายบัญชีด้านบนก่อนกลับไปกดเริ่มทำงาน บัญชีจริงต้องยืนยันทุกครั้ง")
        button("ซ้อม 4 ฟอร์ม • เดโมที่ไม่มีไม้ GOLD เท่านั้น","preview")
        self.manage = tk.Checkbutton(f,text="ครั้งถัดไป ให้บอทจัดการ CANCEL และ BREAKEVEN",bg="white",
                                    variable=parent.management,font=("Leelawadee UI",12))
        self.manage.pack(anchor="w")
        note("เฉพาะไม้บอทรอบนั้น ต้องมี Ref-ID, Sent-At และสิทธิ์ API ของ MT5 หากข้ามคำสั่ง ให้ตรวจและจัดการเอง")
        f = page(" 2  TradingView ")
        button("เชื่อม ngrok • เจ้าของกรอกโทเคนเอง","ngrok")
        button("เปิดตัวรับทดสอบ • บันทึกอย่างเดียว","receive")
        button("เปิด TradingView ใน Chrome","tv")
        note("สร้าง Price Alert แบบ Once only เลือก Webhook URL เอาเครื่องหมายถูกออกจาก Play sound แล้ววางข้อความใน Message")
        button("คัดลอก Webhook URL ส่วนตัว","url")
        button("คัดลอกข้อความ TEST รอบนี้","copy")
        button("ตรวจผล TEST","test")
        button("ปิดตัวรับทดสอบ","stop")
        f = page(" 3  อัปเดต ")
        note("รุ่นบนเครื่อง " + VERSION)
        note("", parent.update_text)
        button("ตรวจรุ่นใหม่จาก GitHub","update")
        button("ดาวน์โหลดรุ่นใหม่และเปิดโฟลเดอร์","download")
        note("ตรวจเมื่อเปิดแอป ดาวน์โหลดเมื่อกดเท่านั้น ตรวจ SHA-256 ก่อนบันทึก ผู้ใช้เลือกติดตั้งเอง")
        tk.Label(w,textvariable=self.status,wraplength=480,bg="white",fg=INK,
                 font=("Leelawadee UI",12),height=3).pack(fill="x")
        tk.Button(w,text="กลับหน้าหลัก",command=self.close,relief="flat",bg=INK,fg="white").pack(fill="x")
        self.refresh()

    def start(self, key):
        if self.pending:
            return
        self.check_after = None
        if key == "account":
            self.status.set("กำลังตรวจสอบบัญชี MT5…")
            self.check_after = self.parent.last_read
            self.parent.next_state = 0
            return
        if key == "update":
            self.parent.check_update()
            return
        if key == "copy":
            return self.copy(probe_text(self.test_id))
        self.status.set("กำลังตรวจสอบ…")
        if key in ("tv","mt5"):
            url = ("https://www.tradingview.com/chart/" if key == "tv"
                   else "https://www.metatrader5.com/en/download")
            self.pending = self.parent.pool.submit(chrome,url)
        else:
            self.pending = self.parent.pool.submit(task,key,self.test_id,self.parent.release)
        self.key = key

    def copy(self, text):
        self.window.clipboard_clear()
        self.window.clipboard_append(text)
        self.status.set("คัดลอกแล้ว • วางใน TradingView เท่านั้น อย่าส่ง URL ให้ผู้อื่น")

    def refresh(self):
        s = self.parent.s
        controls = account_controls(s)
        if controls != self.controls:
            self.controls = controls
            hint, main, action, other, extra = controls
            self.account_hint.set(hint)
            self.primary.configure(text=main,command=lambda:self.start(action))
            self.secondary.configure(text=other,command=lambda:self.start(extra))
        if self.check_after is not None and self.parent.last_read > self.check_after:
            self.status.set(s.terminal.issue or ("พบ" + s.terminal.account if s.terminal.identity
                                                else "ยังตรวจสอบบัญชีไม่ได้ กรุณาตรวจ MT5"))
        self.account.set(s.terminal.account + ("  •  รับ TEST" if s.health == "record-only" else ""))
        self.manage.configure(state="normal" if s.terminal.identity and not s.terminal.issue and
                              s.health == "offline" else "disabled")
        if self.pending and self.pending.done():
            future, self.pending = self.pending, None
            self.parent.next_state = 0
            if future.exception():
                self.status.set({"preview":"ซ้อมไม่ผ่าน ตรวจบัญชีเดโม กราฟ GOLD เวลา และไม้ค้าง",
                    "receive":"เชื่อมต่อไม่ผ่าน ตรวจ ngrok และ URL เดิม แล้วปิดตัวรับทดสอบ",
                    "download":"ดาวน์โหลดหรือตรวจไฟล์ไม่ผ่าน ยังไม่ได้ติดตั้ง"}.get(
                    self.key,"ทำรายการไม่สำเร็จ ตรวจสถานะแล้วลองอีกครั้ง"))
            else:
                result = future.result()
                if isinstance(result,tuple):
                    self.copy(result[1])
                else:
                    self.status.set(result)
        self.window.after(350,self.refresh)

    def close(self):
        if not self.pending:
            self.parent.next_state = 0
            self.window.destroy()
