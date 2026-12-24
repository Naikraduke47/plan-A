"""Owner-operated setup. There is no Start trading action in this window."""
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
import tkinter as tk
from tkinter import messagebox, ttk

from bot_status import inspect_state, latest_test
from first_run import needs_setup
from guided_setup import SetupGuide
from setup_history import test_proof
from demo_target import SERVER
from mt5_accounts import AccountError, can_switch, check_management, configured_target, discover, switch_account
from panel_state import run_control
from receiver import STATE, check_tunnel
from planb import VERSION_PATHS
from releases import VERSION, download
import update_kit
import windows_update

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
        return ("ครั้งแรกให้ล็อกอินเดโม CastleMarket-Server แบบ Hedging เปิดกราฟ GOLD และใช้เมนูไทยหรืออังกฤษ",
                "เปิด MT5 / เชื่อมเดโมครั้งแรก", "setup", "ยังไม่มี MT5 • เปิดหน้าดาวน์โหลด", "mt5")
    return ("เลือกบัญชีด้านล่างเพื่อสลับใน MT5 ตัวเดิม",
            "ตรวจสอบบัญชี MT5", "account", "เปิด MT5", "open_mt5")


def can_download(s, release):
    return bool(release and windows_update.idle(s)
                and (isinstance(release, update_kit.Update) or not windows_update.reviewing(s)))


def task(action, test_id, release, since=0, *, expected=None):
    s = inspect_state(STATE)
    if action == "download":
        if not can_download(s, release):
            return "ตรวจรุ่นใหม่ หยุดบอทและปิดตัวรับก่อนอัปเดต"
        if isinstance(release, update_kit.Update):
            windows_update.install(release, STATE)
            return True
        file = download(release, STATE.parent / "Updates" / release.version)
        os.startfile(file.parent)
        return "ตรวจ SHA-256 ผ่านแล้ว ปิดแอปก่อนเปิดตัวติดตั้งด้วยตนเอง"
    if s.mode != "stopped" or not s.stop_set or s.health not in ("offline","record-only"):
        return "ตรวจสถานะไม่ได้ กรุณาหยุดบอทก่อน"
    if action == "stop" and s.health == "record-only":
        return run_control("Stop", s) or "ปิดตัวรับทดสอบแล้ว"
    if action == "test" and s.health == "record-only":
        row = latest_test(STATE / "alerts.sqlite3", test_id, since)
        if row and row[1] == test_id:
            proof = test_proof(STATE, s.terminal.identity)
            if not proof or proof.identity != expected or s.terminal.issue or check_tunnel(STATE) != "ready":
                return "ตรวจบัญชีและ Webhook ก่อนยืนยัน TEST"
            current = inspect_state(STATE)
            after = test_proof(STATE, current.terminal.identity)
            if (not after or after.identity != expected or current.terminal.issue or not current.stop_set
                    or current.mode != "stopped" or current.health != "record-only"):
                return "บัญชีหรือ Webhook เปลี่ยน กรุณาตรวจอีกครั้ง"
            return "รับ TEST รอบนี้แล้ว " + row[0] + " • ตรวจ Alert Log ก่อนทำต่อ"
        return "ยังไม่พบ TEST รอบนี้ ตรวจ Alert Log, URL และข้อความ"
    copy_url = action in ("url", "url_v2", "url_v3")
    if copy_url and s.health == "record-only" and check_tunnel(STATE) == "ready":
        url = (STATE / "webhook-url.txt").read_text(encoding="utf-8").strip()
        key = (STATE / "route.key").read_text(encoding="ascii")
        if re.fullmatch(r"https://[a-zA-Z0-9.-]+/tv/[a-zA-Z0-9_-]{43}", url) and url.endswith("/"+key):
            suffix = "" if action == "url" else VERSION_PATHS[action.removeprefix('url_')]
            return ("clipboard", url + suffix)
    if copy_url or action == "test":
        return "ตรวจตัวรับทดสอบและ URL ของ ngrok ก่อน"
    if s.health != "offline":
        return "ปิดตัวรับทดสอบก่อนทำขั้นตอนนี้"
    if action == "setup":
        if needs_setup(STATE.parent):
            run_script("first_run.py","setup")
        return "ยังไม่ได้เชื่อมเดโม" if needs_setup(STATE.parent) else "เชื่อมแล้ว • ตรวจเลขท้ายบัญชีด้านบน"
    if action == "open_mt5":
        from first_run_ui import open_terminal
        open_terminal(configured_target(STATE).terminal)
        return "เมื่อ MT5 เปิดแล้ว ให้กดรีเฟรช"
    if action == "preview":
        if s.terminal.issue or not s.terminal.identity or s.terminal.real:
            return "ต้องใช้บัญชีทดลองที่เปิดกราฟ GOLD เท่านั้น"
        run_script("preview_orders.py","--kind","all")
        return "ซ้อมครบทั้ง 4 ฟอร์มแล้ว ไม่มีการส่งออเดอร์"
    if action == "ngrok":
        run_script("install-agent.ps1","-Step","LinkNgrok")
        return "บันทึกข้อมูลเชื่อมต่อ ngrok บนเครื่องแล้ว"
    if action == "repair":
        from mt5_worker import worker_lock
        with worker_lock(STATE):
            run_script("install-agent.ps1", "-Step", "Prepare")
        return "ตรวจและซ่อมส่วนประกอบแล้ว • ปิดและเปิดน้องซูซใหม่ก่อนตรวจระบบ"
    if action == "receive":
        extra = ["-ExistingWebhook"] if (STATE / "webhook-url.txt").exists() else []
        run_script("start-receiver.ps1","-RecordOnly",*extra)
        return "เปิดรับแบบบันทึกเท่านั้น คัดลอก URL และข้อความ TEST ทีละรายการ"
    return "ตรวจสถานะตัวรับหรือรุ่นที่เผยแพร่อีกครั้ง"


class AccountPicker(tk.Frame):
    def __init__(self, master, panel):
        super().__init__(master, bg="white")
        self.panel = panel
        self.listing = self.loading = None
        self.last_identity = None
        bar = tk.Frame(self, bg="white")
        bar.pack(fill="x", pady=(0, 4))
        self.heading = tk.StringVar(self, "บัญชีที่พบใน MT5")
        tk.Label(bar, textvariable=self.heading, font=("Leelawadee UI", 12, "bold"),
                 bg="white", fg=INK).pack(side="left")
        self.reload = tk.Button(bar, text="รีเฟรช", command=self.scan, font=("Leelawadee UI", 11, "bold"),
                                relief="flat", fg=BLUE, bg="#e9f5f5", padx=10)
        self.reload.pack(side="right")
        self.query = tk.StringVar(self)
        self.show_saved = tk.BooleanVar(self, value=False)
        ttk.Entry(bar, textvariable=self.query, width=6, font=("Segoe UI", 11)).pack(side="right", padx=6)
        tk.Label(bar, text="เลขท้าย", font=("Leelawadee UI", 11), bg="white", fg=INK).pack(side="right")
        grid = tk.Frame(self, bg="white")
        grid.pack(fill="x")
        style = ttk.Style(self)
        style.configure("Accounts.Treeview", font=("Leelawadee UI", 11), rowheight=27, foreground=INK)
        style.map("Accounts.Treeview", background=[("selected", BLUE)], foreground=[("selected", "white")])
        small = self.winfo_screenheight() / self.winfo_fpixels("1i") < 7.5
        self.table = ttk.Treeview(grid, columns=("account", "source"), show="tree", height=3 if small else 4,
                                  style="Accounts.Treeview", selectmode="browse")
        self.table.column("#0", width=0, stretch=False)
        self.table.column("account", width=230, anchor="w")
        self.table.column("source", width=135, anchor="center")
        self.table.tag_configure("active", background="#e9f5f5")
        scroll = ttk.Scrollbar(grid, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.table.pack(fill="x", expand=True)
        self.switch = tk.Button(self, text="สลับบัญชีที่เลือก", command=self.confirm, state="disabled",
                                font=("Leelawadee UI", 12, "bold"), relief="flat", bg=BLUE,
                                fg="white", disabledforeground="#bddbdf")
        self.switch.pack(fill="x", pady=(5, 0))
        self.table.bind("<<TreeviewSelect>>", lambda event: self.buttons())
        self.query.trace_add("write", lambda *_: self.populate())
        tk.Checkbutton(self, text="รวมบัญชีที่ตั้งค่าไว้และประวัติเก่า", bg="white",
                       variable=self.show_saved, command=self.populate,
                       font=("Leelawadee UI", 11)).pack(anchor="w", before=self.switch)
        self.result = tk.StringVar(self)
        tk.Label(self, textvariable=self.result, font=("Leelawadee UI", 10), fg=INK, bg="white",
                 anchor="w", justify="left", wraplength=465).pack(fill="x", before=self.switch)

    def scan(self):
        if self.loading or self.panel.pending:
            return
        self.panel.parent.next_state = 0
        self.panel.check_after = None
        self.last_identity = self.panel.parent.s.terminal.identity
        self.listing = None
        self.show_saved.set(False)
        self.query.set("")
        self.result.set("กำลังอ่านหัวหน้าต่างและ Navigator…")
        self.loading = self.panel.parent.pool.submit(discover, STATE)
        self.heading.set("กำลังค้นหาบัญชี…")
        self.buttons()

    def populate(self):
        self.table.delete(*self.table.get_children())
        query = self.query.get().strip()
        if self.listing:
            for i, row in enumerate(self.listing.rows):
                if (self.show_saved.get() or row.source in ("ใช้งานอยู่","Navigator")) and row.suffix.endswith(query):
                    self.table.insert("", "end", iid=str(i), values=("  " + row.label, row.source),
                                      tags=("active",) if row.source == "ใช้งานอยู่" else ())
        count = len(self.table.get_children())
        title = "รวมรายการเก่า" if self.show_saved.get() else "บัญชีที่พบใน MT5"
        self.heading.set(f"{title} ({count})" if count else "ไม่ตรงกับเลขท้าย" if query else "ยังไม่พบบัญชี")
        self.buttons()

    def selected(self):
        selection = self.table.selection()
        if self.listing and selection:
            return self.listing.rows[int(selection[0])]

    def buttons(self):
        busy = self.loading or self.panel.pending
        self.reload.configure(state="disabled" if busy else "normal")
        enabled = not busy and can_switch(self.panel.parent.s, self.listing, self.selected())
        self.switch.configure(state="normal" if enabled else "disabled")

    def confirm(self):
        panel, item, listing = self.panel, self.selected(), self.listing
        if self.loading or panel.pending or not can_switch(panel.parent.s, listing, item):
            return
        if sum(r.suffix == item.suffix for r in listing.rows) > 1:
            panel.status.set("เลขท้ายซ้ำกัน กรุณาเลือกบัญชีใน MT5 แล้วกดรีเฟรช")
            return
        prompt = (f"จาก {panel.parent.s.terminal.account}\nไปยัง {item.label}  •  {SERVER}\n\n"
                  "บัญชีปลายทางอาจเป็นบัญชีจริง โปรดตรวจเลขท้าย\n"
                  "ไม้เดิมและ Pending ยังมีผล บอทจะยังหยุดอยู่\n\nยืนยันสลับบัญชีใน MT5 หรือไม่?")
        if not messagebox.askokcancel("ยืนยันสลับบัญชี", prompt, parent=panel.window, default="cancel"):
            return
        if self.loading or panel.pending or listing is not self.listing or not can_switch(panel.parent.s, listing, item):
            panel.status.set("บัญชีหรือสถานะเปลี่ยนไป กรุณารีเฟรชก่อนสลับ")
            return
        panel.parent.management.set(False)
        panel.parent.fallback.set(False)
        panel.check_after = None
        panel.key = "switch"
        panel.status.set("กำลังสลับและตรวจสอบบัญชีใน MT5…")
        panel.pending = panel.parent.pool.submit(switch_account, STATE, listing, item)
        self.buttons()

    def tick(self, snapshot):
        if self.loading and self.loading.done():
            future, self.loading = self.loading, None
            self.listing = None if future.exception() else future.result()
            self.populate()
            if self.listing:
                note = self.listing.issue or ("อ่านบัญชีแล้ว • กดเชื่อมเดโมครั้งแรกเพื่อยืนยัน"
                                              if not self.listing.bound else "อ่านบัญชีปัจจุบันและ Navigator แล้ว")
            else:
                note = (str(future.exception()) if isinstance(future.exception(), AccountError)
                        else "เปิด MT5 และน้องซูซด้วยสิทธิ์ Windows เดียวกัน แล้วกดรีเฟรช")
            self.result.set(time.strftime("%H:%M:%S • ") + note)
            if not self.listing:
                self.heading.set("ยังไม่พบบัญชี")
            elif self.panel.key == "switch":
                self.panel.key = None  # Preserve the switch message only for this automatic refresh.
            elif not self.listing.bound or not self.listing.identity:
                self.panel.status.set(note)
            elif snapshot.health != "offline" or not snapshot.stop_set:
                self.panel.status.set("หยุดบอทและปิดตัวรับทดสอบก่อนสลับบัญชี")
            else:
                self.panel.status.set("กดตรวจสอบบัญชี MT5 เพื่อตรวจสิทธิ์จัดการไม้" if self.listing.navigator_read
                                      else "อ่านรายชื่อได้ไม่ครบ • เปิด Navigator ใน MT5 แล้วรีเฟรช")
        if not self.loading and not self.panel.pending and snapshot.terminal.identity != self.last_identity:
            self.last_identity = snapshot.terminal.identity
            self.scan()
        self.buttons()


class SetupPanel:
    def __init__(self, parent, initial="account"):
        self.parent = parent
        self.pending = None
        self.update_only = False
        self.key = None
        self.api_identity = self.check_identity = ""
        self.api_check = None
        self.refresh_timer = None
        self.new_test()
        self.window = w = tk.Toplevel(parent.root,bg="white")
        w.title("NONG ZUUS.  •  ตั้งค่า")
        w.transient(parent.root)
        w.protocol("WM_DELETE_WINDOW",self.close)
        w.grab_set()
        self.status = tk.StringVar(w,value="เลือกขั้นตอนที่ต้องการ • บอทยังหยุดอยู่")
        self.account = tk.StringVar(w)
        tk.Label(w,textvariable=self.account,bg=INK,fg="white",pady=10).pack(fill="x")
        self.tabs = tabs = ttk.Notebook(w)
        self.hosts = {}
        self.pages = []
        def page(key, name):
            host = tk.Frame(tabs, bg="white")
            self.hosts[key] = host
            tabs.add(host,text=name)
            canvas = tk.Canvas(host, bg="white", highlightthickness=0)
            scroll = ttk.Scrollbar(host, command=canvas.yview)
            scroll.pack(side="right",fill="y")
            canvas.pack(fill="both",expand=True)
            canvas.configure(yscrollcommand=scroll.set)
            f = tk.Frame(canvas,bg="white",padx=14,pady=8)
            view = canvas.create_window(0,0,window=f,anchor="nw")
            def resize(event=None):
                canvas.itemconfigure(view,width=canvas.winfo_width())
                canvas.configure(scrollregion=(0,0,canvas.winfo_width(),
                                               max(f.winfo_reqheight(),canvas.winfo_height())))
            f.bind("<Configure>", resize)
            canvas.bind("<Configure>", resize)
            self.pages.append((canvas,f))
            return f
        def note(text, value=None):
            tk.Label(f,text=text,textvariable=value,bg="white",fg=INK,justify="left",anchor="w",
                     wraplength=width-82,font=("Leelawadee UI",12)).pack(fill="x",pady=4)
        def button(label, key):
            widget = tk.Button(f,text=label,command=lambda:self.start(key),relief="flat",fg=BLUE,bg="#e9f5f5",
                               font=("Leelawadee UI",12,"bold"))
            widget.pack(fill="x",pady=3)
            return widget
        width = min(w.winfo_screenwidth()-40, max(650, int(w.winfo_fpixels("1i")*6.3)))
        self.guide = SetupGuide(self, STATE, width)
        self.guide.build(page)
        f = page("account", " บัญชี MT5 ")
        self.account_hint = tk.StringVar(w)
        self.controls = self.check_after = None
        note("", self.account_hint)
        bar = tk.Frame(f, bg="white")
        bar.pack(fill="x", pady=3)
        self.primary, self.secondary = [tk.Button(bar, relief="flat", fg=BLUE, bg="#e9f5f5",
            font=("Leelawadee UI", 11, "bold"), wraplength=216) for _ in range(2)]
        for widget in (self.primary, self.secondary):
            widget.pack(side="left", fill="both", expand=True, padx=2)
        self.picker = AccountPicker(f, self)
        self.preview = button("ไปหน้าซ้อมกรอกฟอร์ม • เฉพาะเดโมว่าง","preview")
        self.manage = tk.Checkbutton(f,text="ครั้งถัดไป ให้บอทจัดการ CANCEL และ BREAKEVEN",bg="white",wraplength=width-115,
                                    variable=parent.management,font=("Leelawadee UI",12))
        self.manage.pack(anchor="w")
        self.fallback = tk.Checkbutton(f, text="เดโมรอบถัดไป • ให้ Virtual Stop และ FILLED Recovery เปิด Market แทน Stop ที่วางไม่ได้",
                                       bg="white", wraplength=width-115, justify="left", state="disabled",
                                       variable=parent.fallback, font=("Leelawadee UI",12))
        self.fallback.pack(anchor="w")
        note("บัญชีจริงต้องยืนยันก่อนเริ่มทุกครั้ง • จัดการเฉพาะไม้บอทที่มี Ref-ID, Sent-At และสิทธิ์ API")
        f = page("tv", " TradingView ")
        button("เชื่อม ngrok • เจ้าของกรอกโทเคนเอง","ngrok")
        button("เปิดตัวรับทดสอบ • บันทึกอย่างเดียว","receive")
        button("เปิด TradingView ใน Chrome","tv")
        note("ใน Chrome เปิดกราฟ XAUUSD และสร้าง Price Alert ใหม่ เลือก Once only จดช่องทางแจ้งเตือนเดิมก่อนแก้ไข")
        self.guide.alert_example(f)
        button("คัดลอก Webhook URL ส่วนตัว","url")
        note("PlanB V.2 และ V.3 ใช้ Webhook นี้ร่วมกันเมื่อข้อความขึ้นต้นด้วย PlanB-Version")
        button("คัดลอกข้อความ TEST รอบนี้","copy")
        button("ตรวจผล TEST","test")
        self.guide.demo_link(f)
        button("สร้างรหัส TEST ใหม่","new_test")
        button("ปิดตัวรับทดสอบ","stop")
        note("เมื่อเสร็จให้ลบเฉพาะ Alert ทดสอบ คืนช่องทางเดิมรวม Play sound ในหน้าสร้าง Alert ใหม่ แล้วกด Cancel")
        note("ใช้ URL แยกด้านล่างเฉพาะ Indicator เดิมที่ไม่มี PlanB-Version • อย่าเปิด Alert ซ้ำ")
        button("คัดลอก Webhook V.2", "url_v2")
        button("คัดลอก Webhook V.3", "url_v3")
        self.guide.demo_page(page)
        f = page("update", " อัปเดต ")
        note("รุ่นบนเครื่อง " + VERSION)
        note("", parent.update_text)
        button("ตรวจรุ่นใหม่จาก GitHub","update")
        self.upgrade = button("อัปเดตและเปิดใหม่","download")
        note("หยุดบอท ปิดตัวรับและ ngrok ก่อนอัปเดต บัญชี การตั้งค่า ประวัติ และรายการที่รอตรวจใน MT5 จะอยู่ครบ")
        self.repair = button("ตรวจและซ่อมส่วนประกอบ","repair")
        note("หากแอปเปิดไม่ได้ ให้ปิดโปรแกรมแล้วเปิด ติดตั้ง Windows.cmd จาก ZIP ที่แตกครบชุด หรือตัวติดตั้ง EXE อีกครั้ง")
        tk.Button(w,text="กลับหน้าหลัก",command=self.close,relief="flat",bg=INK,fg="white").pack(side="bottom",fill="x")
        tk.Label(w,textvariable=self.status,wraplength=width-24,bg="white",fg=INK,
                 font=("Leelawadee UI",12),height=3).pack(side="bottom",fill="x")
        tabs.pack(fill="both",expand=True,padx=12,pady=8)
        height = min(w.winfo_screenheight()-104, max(680, int(w.winfo_fpixels("1i")*6.9)))
        w.geometry(f"{width}x{height}")
        def wheel(event):
            if not isinstance(event.widget,ttk.Treeview):
                self.pages[tabs.index("current")][0].yview_scroll(-1 if event.delta > 0 else 1,"units")
        w.bind("<MouseWheel>",wheel)
        self.guide.show(initial)
        self.refresh()
        if initial == "check":
            self.guide.check()

    def new_test(self):
        self.verified_id = self.probe_scope = None
        self.test_id = f"tv-test-{secrets.randbelow(10**18):018d}"
        self.test_since = time.time()

    def start(self, key):
        if self.pending or (self.parent.s.mode == "review" and key not in ("update", "download")):
            return
        self.check_after = None
        if key == "download":
            asset = self.parent.release
            if not can_download(self.parent.s, asset):
                self.status.set("ตรวจรุ่นใหม่ หยุดบอทและปิดตัวรับก่อนอัปเดต")
                return
            if isinstance(asset, update_kit.Update):
                if not messagebox.askokcancel("อัปเดต NONG ZUUS",
                        f"ติดตั้งรุ่น {asset.version} และเปิดแอปใหม่หรือไม่?\nเก็บการตั้งค่า ประวัติ และรายการที่รอตรวจใน MT5 ไว้ บอทจะหยุดอยู่",
                        parent=self.window, default="cancel"):
                    return
                if self.parent.release != asset or not can_download(self.parent.s, asset):
                    return
        if key == "account":
            self.status.set("กำลังตรวจสอบบัญชี MT5…")
            self.check_after = self.parent.last_read
            self.parent.next_state = 0
            return
        if key == "preview":
            return self.guide.show("forms")
        if key == "repair" and not messagebox.askokcancel("ซ่อมส่วนประกอบ",
                "ตรวจและติดตั้งไลบรารีที่ขาดกับ ngrok ผ่านอินเทอร์เน็ต เก็บบัญชีและประวัติเดิมไว้",
                parent=self.window, default="cancel"):
            return
        if key == "receive" and self.parent.s.health == "offline":
            self.new_test()
        if key in ("new_test","copy","test") and self.parent.s.health != "record-only":
            self.status.set("เปิดตัวรับทดสอบก่อนสร้างหรือใช้รหัส TEST")
            return
        if key == "new_test":
            self.new_test()
            self.status.set("สร้างรหัสใหม่แล้ว • คัดลอกข้อความ TEST ใหม่ก่อนสร้าง Alert")
            return
        if key == "update":
            self.parent.check_update()
            return
        if key in ("copy", "test"):
            proof = test_proof(STATE, self.parent.s.terminal.identity)
            if not proof or self.parent.s.terminal.issue:
                self.status.set("ตรวจบัญชีและ Webhook ก่อนทดสอบ")
                return
            if key == "copy":
                if self.probe_scope and self.probe_scope != proof.identity:
                    self.new_test()
                self.probe_scope = proof.identity
                return self.copy(probe_text(self.test_id))
            if proof.identity != self.probe_scope:
                self.status.set("คัดลอกข้อความ TEST สำหรับบัญชีและ Webhook นี้ก่อน")
                return
            self.checking_id = self.test_id
        self.status.set("กำลังซ่อมและทดสอบ อาจใช้เวลาหลายนาที…" if key == "repair" else "กำลังตรวจสอบ…")
        if key in ("tv","mt5"):
            url = ("https://www.tradingview.com/chart/" if key == "tv"
                   else "https://www.metatrader5.com/en/download")
            self.pending = self.parent.pool.submit(chrome,url)
        else:
            self.pending = self.parent.pool.submit(task,key,self.test_id,self.parent.release,self.test_since,
                                                   expected=self.probe_scope if key == "test" else None)
        self.key = key
        if key == "download":
            self.status.set("กำลังตรวจลายเซ็นและเตรียมรุ่นใหม่ กรุณารอสักครู่…")

    def copy(self, text):
        self.window.clipboard_clear()
        self.window.clipboard_append(text)
        self.status.set("คัดลอกแล้ว • วางใน TradingView เท่านั้น อย่าส่ง URL ให้ผู้อื่น")

    def refresh(self):
        s = self.parent.s
        release = getattr(self.parent, "release", None)
        if s.mode == "review" and not self.update_only:
            self.update_only = True
            self.guide.show("update")
            for name, host in self.hosts.items():
                if name != "update":
                    self.tabs.tab(host, state="disabled")
            self.repair.configure(state="disabled")
            self.status.set("อัปเดตได้เมื่อหยุดบอท ปิดตัวรับและ ngrok แล้ว รายการใน MT5 ยังรอตรวจหลังเปิดใหม่")
        self.upgrade.configure(
            text="ดาวน์โหลดตัวติดตั้ง" if release and not isinstance(release, update_kit.Update) else "อัปเดตและเปิดใหม่",
            state="normal" if not self.pending and can_download(s, release) else "disabled")
        if self.guide.sync(s):
            return
        identity = s.terminal.identity if (s.mode == "stopped" and s.stop_set and
                    s.health == "offline" and not s.terminal.issue) else ""
        if not identity or identity != self.api_identity:
            self.api_identity = ""
            self.parent.management.set(False)
        if self.api_check and self.api_check.done():
            check, self.api_check = self.api_check, None
            if identity and self.check_identity == identity and not self.pending:
                self.api_identity = identity if not check.exception() and check.result() else ""
                self.status.set("พบ" + s.terminal.account + (" • จัดการผ่าน API ได้" if self.api_identity
                                else " • ยังยืนยันสิทธิ์ API ไม่ได้ จัดการไม้เองใน MT5"))
        controls = account_controls(s)
        if controls != self.controls:
            self.controls = controls
            hint, main, action, other, extra = controls
            self.account_hint.set(hint)
            self.primary.configure(text=main,command=lambda:self.start(action))
            self.secondary.configure(text=other,command=lambda:self.start(extra))
            self.picker.pack(fill="x", before=self.preview, pady=4)
            self.picker.last_identity = None
        if self.check_after is not None and self.parent.last_read > self.check_after:
            self.status.set(s.terminal.issue or ("พบ" + s.terminal.account if s.terminal.identity
                                                else "ยังตรวจสอบบัญชีไม่ได้ กรุณาตรวจ MT5"))
            self.check_after = None
            if identity and not self.api_check:
                self.api_identity = ""
                self.parent.management.set(False)
                self.check_identity = identity
                self.api_check = self.parent.pool.submit(check_management, STATE, identity)
        self.account.set(s.terminal.account + ("  •  รับ TEST" if s.health == "record-only" else ""))
        self.manage.configure(state="normal" if not self.pending and identity and self.api_identity == identity
                              else "disabled")
        self.fallback.configure(state="normal" if not self.pending and identity and not s.terminal.real else "disabled")
        if self.pending and self.pending.done():
            future, self.pending = self.pending, None
            self.parent.next_state = 0
            if self.key == "switch":
                self.parent.generation += 1
                self.parent.awaiting = True
                self.picker.last_identity = None
                self.picker.query.set("")
                self.picker.listing = None
                self.picker.populate()
            if self.key in ("diagnostics", "forms", "demo"):
                self.guide.finish(self.key, future)
            elif isinstance(future.exception(), AccountError):
                self.status.set(str(future.exception()))
            elif future.exception():
                self.status.set({"preview":"ซ้อมไม่ผ่าน ตรวจบัญชีเดโม กราฟ GOLD เวลา และไม้ค้าง",
                    "switch":"ยืนยันการสลับไม่ได้ ตรวจบัญชีใน MT5 และรีเฟรชก่อนเริ่ม",
                    "receive":"เชื่อมต่อไม่ผ่าน ตรวจ ngrok และ URL เดิม แล้วปิดตัวรับทดสอบ",
                    "repair":"ซ่อมไม่สำเร็จ ให้ปิดแอปแล้วรันตัวติดตั้งอีกครั้ง",
                    "download":"อัปเดตไม่สำเร็จ ยังใช้รุ่นเดิมอยู่ ตรวจว่าหยุดบอท ปิดตัวรับและ ngrok แล้ว ตรวจเครือข่ายและพื้นที่ว่าง"}.get(
                    self.key,"ทำรายการไม่สำเร็จ ตรวจสถานะแล้วลองอีกครั้ง"))
            else:
                result = future.result()
                if self.key == "download" and result is True:
                    self.parent.tray.remove()
                    self.parent.pool.shutdown(wait=False, cancel_futures=True)
                    self.parent.root.destroy()
                    return
                if self.key == "test" and self.checking_id != self.test_id:
                    result = "บัญชีหรือรหัสเปลี่ยน • ส่ง TEST ใหม่ในบัญชีที่ต้องการ"
                elif self.key == "test" and result.startswith("รับ TEST รอบนี้แล้ว"):
                    if not self.guide.verified():
                        result = "บันทึกผล TEST ไม่ได้ ตรวจบัญชีและ Webhook"
                elif self.key == "stop":
                    self.new_test()
                if isinstance(result,tuple):
                    self.copy(result[1])
                    if self.key in ("url_v2", "url_v3"):
                        self.status.set(f"คัดลอก URL สำหรับ PlanB V.{self.key[-1]} แล้ว • วางในช่อง Webhook ของรุ่นนี้เท่านั้น")
                else:
                    self.status.set(result)
            if self.guide.sync(s):
                return
        if self.tabs.select() == str(self.hosts["account"]):
            self.picker.tick(s)
        if self.refresh_timer is not None:
            self.window.after_cancel(self.refresh_timer)
        self.refresh_timer = self.window.after(350,self.refresh)

    def close(self):
        if not self.pending:
            if not self.update_only and self.parent.s.health == "record-only":
                if messagebox.askyesno("ตัวรับทดสอบยังเปิดอยู่",
                        "ปิดตัวรับทดสอบก่อนกลับหน้าหลักหรือไม่? ลบ Alert ทดสอบใน TradingView ด้วย",
                        parent=self.window, default="yes"):
                    self.start("stop")
                    self.guide.done = True
                return
            self.parent.next_state = 0
            if self.refresh_timer is not None:
                self.window.after_cancel(self.refresh_timer)
                self.refresh_timer = None
            self.window.destroy()
