"""Single-instance Windows panel. Opening it never starts trading."""
from concurrent.futures import ThreadPoolExecutor
import os
import entry_report
import sys
import time
import tkinter as tk
from tkinter import messagebox
from tkinter.scrolledtext import ScrolledText

import win32api
import win32con as wc
import win32event
import win32gui
import windows_update

from bot_status import Snapshot, TerminalStatus, clock_status, inspect_state, summary
from panel_state import VERSION, chart_notice, check_version, connection, control, counts, help_text, last_order, run_control
from panel_state import MARKET_RULE, entry_result, latest_entry, system_issue
from receiver import STATE, check_tunnel
from self_service import setup_issue, windows_prestart

BRAND = "NONG ZUUS."
ICON = STATE.parent / "NongZuus.ico"
NAVY, MUTED, GREEN, RED = "#10384b", "#475e70", "#00674f", "#a4242f"
PALE, BLUE, AMBER = "#eff5f8", "#145885", "#934000"


def checked_control(action, snapshot, *, manage=False, fallback=False):
    if action == "Start":
        issue = windows_prestart(STATE, snapshot)
        if issue:
            return issue
    if fallback:
        return run_control(action, snapshot, manage=manage, fallback=True)
    return run_control(action, snapshot, manage=manage)


class Tray:
    """Use the Tk event loop to receive Windows notification area clicks."""
    def __init__(self, restore):
        self.restore = restore
        self.hwnd = None

    def hide(self):
        try:
            if not self.hwnd:
                wcdef = win32gui.WNDCLASS()
                wcdef.hInstance = win32api.GetModuleHandle(None)
                wcdef.lpszClassName = "NongZuus.Tray"
                wcdef.lpfnWndProc = {wc.WM_USER+1: self.clicked}
                atom = win32gui.RegisterClass(wcdef)
                self.hwnd = win32gui.CreateWindow(atom, BRAND, 0, 0, 0, 0, 0, 0, 0, wcdef.hInstance, None)
                self.icon = win32gui.LoadImage(0, str(ICON), wc.IMAGE_ICON, 0, 0,
                                               wc.LR_LOADFROMFILE | wc.LR_DEFAULTSIZE)
            flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, (self.hwnd, 1, flags, wc.WM_USER+1, self.icon, BRAND))
            return True
        except Exception:
            return False

    def clicked(self, hwnd, msg, wparam, lparam):
        if lparam in (wc.WM_LBUTTONUP, wc.WM_RBUTTONUP):
            self.restore()
        return 0

    def remove(self):
        if self.hwnd:
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (self.hwnd, 1))
            except win32gui.error:
                pass


class Panel:
    def __init__(self, root, wake):
        self.root, self.wake = root, wake
        self.tray = Tray(self.restore)
        self.pool = ThreadPoolExecutor(5)
        self.tasks = {}
        self.s = None
        self.clock = self.tunnel = None
        self.next_state = self.next_clock = self.next_tunnel = 0
        self.block_until = self.generation = self.last_read = 0
        self.notice = self.action = ""
        self.details = None
        self.management = tk.BooleanVar(root, value=False)
        self.fallback = tk.BooleanVar(root, value=False)
        self.release = None
        self.update_text = tk.StringVar(root, value="กำลังตรวจรุ่น…")
        self.warned = False
        self.awaiting = False
        self.stopping = False
        self.root.title(BRAND + "  •  ควบคุมบอท")
        root.configure(bg="white")
        root.resizable(False, False)
        if ICON.exists():
            root.iconbitmap(str(ICON))
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.build()
        self.show_setup = "--setup" in sys.argv[1:] or (STATE.parent / "setup-incomplete").is_file()
        self.check_update()
        self.tick()

    def build(self):
        root = self.root
        dpi = root.winfo_fpixels("1i")
        small = root.winfo_screenheight() / dpi < 7.3
        self.size = 13 if small else 15
        pad = 12 if small else 20
        width = int(min(dpi * 4.9, root.winfo_screenwidth() - 48))
        root.minsize(width, 1)
        font = "Leelawadee UI"
        root.option_add("*Font", "{Leelawadee UI} " + str(self.size))
        top = tk.Frame(root, bg=NAVY, padx=pad, pady=9)
        top.pack(fill="x")
        tk.Label(top, text=BRAND, bg=NAVY, fg="white", font=("Segoe UI", 16, "bold")).pack(side="left")
        self.settings = tk.Button(top, text="ตั้งค่า / เปลี่ยนบัญชี", command=self.setup,
                                  relief="flat", bg=PALE, fg=BLUE, font=(font, 12))
        self.settings.pack(side="right")
        self.setup_window = None
        tools = tk.Frame(root, bg="white", padx=pad, pady=4)
        tools.pack(fill="x")
        for text, tab in (("ตรวจระบบ", "check"), ("ตั้งค่าและทดสอบเพิ่มเติม", "guide"), ("อัปเดต", "update")):
            tk.Button(tools, text=text, command=lambda page=tab: self.setup(page), relief="flat",
                      font=(font, 11, "bold"), bg=PALE, fg=BLUE, cursor="hand2").pack(
                side="left", padx=2, fill="x", expand=True)
        bar = tk.Frame(root, bg=PALE, padx=pad, pady=5)
        bar.pack(side="bottom", fill="x")
        self.stamp = tk.Label(bar, text="กำลังตรวจ…", bg=PALE, fg=MUTED, font=(font, 11))
        self.stamp.pack(side="left")
        tk.Button(bar, text="ประวัติ / สรุป", command=self.history, relief="flat",
                  bg=PALE, fg=BLUE, font=(font, 12, "bold"), cursor="hand2").pack(side="right")
        panel = tk.Frame(root, bg="white", padx=pad, pady=pad)
        panel.pack(fill="x")

        def label(size, bold=False, **kw):
            return tk.Label(panel, fg=NAVY, bg="white", font=(font, size, "bold" if bold else "normal"),
                            wraplength=width - pad*2 - 10, **kw)

        self.title = label(self.size + 7, True, text="กำลังตรวจสถานะ…")
        self.title.pack(fill="x")
        self.account = label(self.size + 1, True, pady=4)
        self.account.pack(fill="x", pady=(6, 8))
        label(11, text=MARKET_RULE).pack(fill="x", pady=(0, 4))
        self.body = tk.Frame(panel, bg="white")
        self.body.pack(fill="x")
        self.rows = {}
        for key in ("ผลเข้าไม้ล่าสุด", "MT5", "รับสัญญาณ", "จำนวนไม้ GOLD", "สัญญาณอื่น"):
            row = tk.Frame(self.body, bg="white", pady=2)
            tk.Label(row, text="สัญญาณล่าสุด" if key=="ผลเข้าไม้ล่าสุด" else key, bg="white", fg=MUTED, font=(font, self.size-2)).pack(side="left", anchor="n")
            val = tk.Label(row, bg="white", fg=NAVY, font=(font, self.size-1, "bold"),
                           justify="right", wraplength=int(width * .65))
            val.pack(side="right")
            self.rows[key] = row, val
        self.hint = label(self.size-1)
        self.hint.pack(fill="x", pady=(4, 6))
        self.sync = tk.Button(panel, text="แก้ไขเวลาเครื่อง", relief="flat", bg=PALE, fg=BLUE, command=self.fix_time)
        self.button = tk.Button(panel, text="กำลังตรวจสอบ…", font=(font, self.size+3, "bold"),
                                relief="flat", bd=0, pady=9, bg=PALE, state="disabled",
                                disabledforeground=MUTED, activeforeground="white", command=self.click)
        self.button.pack(side="bottom", before=self.body, fill="x", pady=(5, 0))
        self.button.bind("<Double-Button-1>", lambda e: "break")
        self.button.bind("<ButtonPress-1>", self.on_press)
        self.button.bind("<KeyPress-space>", self.on_press)
        self.pressed = None

    def on_press(self, event):
        self.pressed = (self.action, self.s.terminal.identity if self.s else "")

    def show_rows(self, data):
        for key, (row, label) in self.rows.items():
            value = data.get(key)
            if value:
                color = NAVY
                if key == "ผลเข้าไม้ล่าสุด":
                    color = (RED if "ไม่เข้าไม้" in value or "ยืนยันไม่ได้" in value else
                             GREEN if "เข้าไม้แล้ว" in value else BLUE)
                label.configure(text=value, fg=color)
                if not row.winfo_manager():
                    others = list(self.rows)
                    after = [self.rows[k][0] for k in others[others.index(key)+1:] if self.rows[k][0].winfo_manager()]
                    row.pack(fill="x", **({"before": after[0]} if after else {}))
            else:
                row.pack_forget()

    def render(self):
        s = self.s
        if not s:
            return
        title, level, hint = summary(s, self.clock)
        terminal = s.terminal
        active = s.mode == "running"
        starting = "Start" in self.tasks
        stopping = self.stopping
        action, caption = control(s, self.clock, starting, stopping)
        if stopping:
            title, level, hint = "กำลังหยุดทำงาน…", 0, "รอยืนยันจาก MT5 ไม้เดิมยังมีผล"
        elif starting and s.mode not in ("confirming", "running"):
            title, level, hint = "กำลังเริ่มทำงาน…", 0, "กำลังตรวจบัญชีและระบบรับสัญญาณ"
        elif self.notice:
            hint, level = self.notice, 2
        elif s.details.get("management_review"):
            hint = s.details["management_review"]["label"]
        elif s.mode == "stopped" and not terminal.issue and s.details.get("account_key") and self.clock and self.clock[0] == 1 and s.configured:
            hint = "การหยุดบอทไม่ปิดหรือยกเลิกไม้ใน MT5"
            if terminal.real:
                hint += "\nต้องยืนยันใช้เงินจริงทุกครั้งที่เริ่ม"
        data = {}
        if active or s.mode == "clock-paused":
            link = connection(s, self.tunnel)
            ok = link == "พร้อมรับสัญญาณ"
            data["MT5"] = "เชื่อมต่อแล้ว" if not terminal.issue and active and s.details else "ตรวจสอบใน MT5"
            data["รับสัญญาณ"] = link
            if s.details.get("management"):
                data["รับสัญญาณ"] += " • จัดการ SL / Pending"
            if s.details.get("fallback"):
                data["รับสัญญาณ"] += " • Virtual Stop + FILLED Recovery"
            if not ok and active and not terminal.issue:
                level = 0 if self.tunnel is None and link == "กำลังตรวจสอบ" else 2
                if level == 2:
                    hint = "ตรวจอินเทอร์เน็ตและระบบรับสัญญาณ"
            data["สัญญาณอื่น"] = chart_notice(s)
            data["จำนวนไม้ GOLD"] = counts(s) or "ตรวจจำนวนใน MT5"
        elif s.mode in ("stopped", "review") and s.details.get("account_key") and not starting:
            data["จำนวนไม้ GOLD"] = counts(s) or "ตรวจจำนวนใน MT5"
        if s.mode in ("running", "stopped", "clock-paused", "review") and not starting:
            data["ผลเข้าไม้ล่าสุด"] = latest_entry(s)
        problem = system_issue(s, self.clock, self.tunnel)
        if problem and not (starting or stopping or self.notice or s.details.get("management_review")):
            hint, level = problem, 2
        if action == "Start":
            issue = setup_issue(STATE, terminal)
            if issue or not s.stop_set:
                action, caption = "", "ยังไม่พร้อมเริ่ม"
                hint, level = issue or "ตรวจสถานะหยุดของบอท", 2
            elif not problem and not self.notice:
                hint = ("บัญชีจริง • ต้องยืนยันทุกครั้ง" if terminal.real else "ซ้อมเดโม 4/4") + " • ผ่าน TEST แล้ว\nตรวจระบบอัตโนมัติเมื่อกดเริ่ม"
        self.show_rows(data)
        self.title.configure(text="●  " + title, fg=(MUTED, GREEN, RED)[level])
        self.account.configure(text=terminal.account, fg=AMBER if terminal.real else BLUE,
                               bg="#fff1dd" if terminal.real else "#eaf4ff")
        self.hint.configure(text=hint, fg=RED if level == 2 else MUTED)
        if self.clock and self.clock[0] == 2 and not terminal.issue:
            self.sync.pack(before=self.button, fill="x")
        else:
            self.sync.pack_forget()
        if self.awaiting or "Review" in self.tasks or time.monotonic() < self.block_until:
            action = ""
        self.action = action
        color = RED if action == "Stop" else AMBER if action == "Review" else GREEN
        self.button.configure(text=caption, bg=color if action else PALE, fg="white",
                              activebackground=color, cursor="hand2" if action else "",
                              state="normal" if action else "disabled")

    def click(self):
        if getattr(self, 'setup_window', None) and self.setup_window.pending and self.setup_window.key == "download":
            return
        action = self.action
        if not action or self.pressed != (action, self.s.terminal.identity) or time.monotonic() < self.block_until:
            return
        self.pressed = None
        if action == "Review":
            reviewed = (self.s.terminal.identity, self.s.session, self.s.stop_token)
            pending = self.s.details.get("management_review")
            if pending:
                from order_management import acknowledge_review
                if not messagebox.askokcancel("ตรวจผลจัดการไม้",
                        self.s.terminal.account + "\n" + pending["label"] +
                        "\n\nตรวจ Trade และ History ของไม้นี้แล้วใช่ไหม? หากไม่แน่ใจให้ยกเลิก"
                        "\nตกลงเพื่อบันทึกว่าเจ้าของตรวจแล้ว บอทจะยังหยุดอยู่และไม่ส่งซ้ำ",
                        default="cancel", parent=self.root):
                    return
                if (self.action != action or self.s.details.get("management_review") != pending
                        or reviewed != (self.s.terminal.identity, self.s.session, self.s.stop_token)):
                    return
                self.block_until = time.monotonic() + 0.75
                self.tasks["Review"] = (self.generation, self.pool.submit(acknowledge_review, STATE, reviewed[0], pending))
                self.render()
                return
            if not messagebox.askokcancel("ตรวจสอบก่อนเริ่มใหม่",
                    "ตรวจรายการและประวัติใน MT5 แล้วหรือยัง?\nหากไม่แน่ใจ ให้ยกเลิกและขอความช่วยเหลือ\n"
                    "กดตกลงเพื่อเริ่มบอทรอบใหม่", default="cancel", parent=self.root):
                return
            if (self.action != action or
                    reviewed != (self.s.terminal.identity, self.s.session, self.s.stop_token)):
                self.notice = "บัญชีหรือรอบการทำงานเปลี่ยน กรุณาตรวจ MT5 อีกครั้ง"
                self.render()
                return
            action = "Start"
        if action == "Start" and time.monotonic() - self.last_read > 5:
            self.next_state = 0
            self.notice = "กรุณารอตรวจบัญชี แล้วกดเริ่มอีกครั้ง"
            self.render()
            return
        self.generation += 1
        self.notice = ""
        self.stopping = action == "Stop"
        self.block_until = time.monotonic() + 0.75
        manage = self.management.get() and action == "Start"
        fallback = self.fallback.get() and action == "Start" and not self.s.terminal.real
        self.fallback.set(False)
        self.management.set(False)
        self.tasks[action] = (self.generation, self.pool.submit(checked_control, action, self.s,
                                                             manage=manage, fallback=fallback))
        self.next_state = 0
        self.render()

    def tick(self):
        now = time.monotonic()
        if win32event.WaitForSingleObject(self.wake, 0) == wc.WAIT_OBJECT_0:
            self.restore()
        changed = False
        for name, (key, future) in list(self.tasks.items()):
            if not future.done():
                continue
            del self.tasks[name]
            changed = True
            failed = future.exception() is not None
            result = None if failed else future.result()
            if name in ("Start", "Stop", "Review"):
                if key != self.generation:
                    continue
                self.notice = "ตรวจผลไม่ได้ กรุณาตรวจ MT5" if failed else result
                self.generation += 1
                self.awaiting = True
                self.next_state = 0
                self.block_until = now + 0.6
            elif name == "state" and key == self.generation:
                old = self.s
                self.s = result or Snapshot("unknown", TerminalStatus(), {})
                if old and (old.terminal.identity != self.s.terminal.identity or
                            (self.s.terminal.issue and not old.terminal.issue)):
                    self.management.set(False)
                    self.fallback.set(False)
                    self.notice = ""
                    if self.details and self.details.winfo_exists():
                        self.details.destroy()
                self.last_read = now
                if self.show_setup:
                    self.show_setup = False
                    if (not self.s.configured or not self.s.terminal.identity or self.s.terminal.issue
                            or setup_issue(STATE, self.s.terminal)):
                        self.root.after_idle(self.setup, "guide")
                if not old or (old.session, old.mode, old.health) != (self.s.session, self.s.mode, self.s.health):
                    self.tunnel = None
                    self.next_tunnel = 0
                if self.awaiting:
                    self.awaiting = self.stopping = False
                    if not self.notice and self.s.mode == "stopped" and self.s.details.get("reason") == "live confirmation canceled":
                        self.notice = "ยกเลิกการใช้เงินจริงแล้ว บอทยังหยุดอยู่"
                self.stamp.configure(text="ตรวจไม่ได้" if failed else time.strftime("อัปเดต %H:%M:%S"))
            elif name == "clock":
                self.clock = result or (2, "ตรวจเวลาไม่ได้ กรุณาตรวจอินเทอร์เน็ต")
                self.next_clock = now + (60 if self.clock[0] == 1 else 10)
            elif name == "tunnel" and self.s and key == (self.s.session, self.s.health):
                self.tunnel = result or "unavailable"
                self.next_tunnel = now + (60 if self.tunnel == "ready" else 15)
            elif name == "version":
                label, self.release = result or ("ตรวจรุ่นไม่ได้", None)
                self.update_text.set(label)
                self.settings.configure(text="ตั้งค่า • " + label if self.release else "ตั้งค่า / เปลี่ยนบัญชี")
                if self.details and self.details.winfo_exists():
                    self.version.configure(text=label + " • ตรวจอีกครั้ง", state="normal")
        if self.block_until and now >= self.block_until:
            self.block_until = 0
            changed = True
        if now >= self.next_state and "state" not in self.tasks:
            self.tasks["state"] = (self.generation, self.pool.submit(inspect_state, STATE))
            active = self.s and self.s.mode == "running"
            self.next_state = now + (1 if active or self.stopping or "Start" in self.tasks else 3)
        if now >= self.next_clock and "clock" not in self.tasks:
            self.tasks["clock"] = (0, self.pool.submit(clock_status))
        if (self.s and self.s.mode == "running" and self.s.health in ("demo", "live")
                and now >= self.next_tunnel and "tunnel" not in self.tasks):
            self.tasks["tunnel"] = ((self.s.session, self.s.health),
                                    self.pool.submit(check_tunnel, STATE, self.s.health))
        if changed:
            self.render()
        self.root.after(150, self.tick)

    def fix_time(self):
        os.startfile("ms-settings:dateandtime")
        self.next_clock = 0

    def copy_help(self):
        if self.s:
            self.root.clipboard_clear()
            self.root.clipboard_append(help_text(self.s, self.clock, self.tunnel))
            messagebox.showinfo("คัดลอกข้อความแล้ว", "วางข้อความในแชต AI เพื่อให้ช่วยตรวจเครื่องนี้\n"
                               "ยังไม่ได้ส่งข้อมูลให้ใคร", parent=self.details)

    def report_tabs(self, window, frame, box):
        # Query only on user request. Never block Stop on a database read.
        recent = box.get("1.0", "end-1c")
        identity = self.s.terminal.identity
        period, offset, serial = "day", 0, 0
        tabs = tk.Frame(frame, bg="white")
        tabs.pack(fill="x")
        nav = tk.Frame(frame, bg="white")
        title = tk.Label(nav, text="", bg="white", fg=NAVY)
        controls = {}

        def display(data):
            title.configure(text=data["title"])
            box.configure(state="normal")
            box.delete("1.0", "end")
            if data["totals"]:
                box.insert("end", data["totals"] + "\n\n", "head")
            box.insert("end", data["body"])
            box.configure(state="disabled")
            box.yview_moveto(0)

        def refresh():
            nonlocal serial
            serial += 1
            request = serial
            for key, button in controls.items():
                button.configure(bg=BLUE if key == period else PALE, fg="white" if key == period else BLUE)
            if period == "recent":
                nav.pack_forget()
                display(dict(title="", totals="", body=recent))
                return
            nav.pack(fill="x", pady=(6,0))
            prev.configure(state="disabled" if offset >= 5200 else "normal")
            nxt.configure(state="normal" if offset else "disabled")
            display(dict(title="กำลังอ่านประวัติ…", totals="", body=""))
            future = self.pool.submit(entry_report.view, STATE / "alerts.sqlite3", self.s, period, offset)

            def complete():
                if request != serial or not window.winfo_exists():
                    return
                if not self.s or self.s.terminal.identity != identity or self.s.terminal.issue:
                    window.destroy()
                    return
                if not future.done():
                    window.after(60, complete)
                    return
                try:
                    data = future.result()
                except Exception:
                    data = dict(title="อ่านสรุปไม่ได้", totals=entry_report.UNAVAILABLE, body="")
                display(data)
            window.after(0, complete)

        def select(key):
            nonlocal period, offset
            period, offset = key, 0
            refresh()

        def move(delta):
            nonlocal offset
            offset = max(0, min(5200, offset + delta))
            refresh()

        def button(row, label, callback):
            return tk.Button(row, text=label, command=callback, relief="flat", bg=PALE, fg=BLUE,
                             font=("Leelawadee UI", 11, "bold"))

        for key, name in (("day", "รายวัน"), ("week", "รายสัปดาห์"), ("recent", "ประวัติล่าสุด")):
            controls[key] = button(tabs, name, lambda key=key: select(key))
            controls[key].pack(side="left", fill="x", expand=True, padx=2)
        prev = button(nav, "ก่อนหน้า", lambda: move(1))
        prev.pack(side="left")
        nxt = button(nav, "ถัดไป", lambda: move(-1))
        nxt.pack(side="right")
        button(nav, "รีเฟรช", refresh).pack(side="right", padx=3)
        title.pack(fill="x", expand=True)
        if identity and not self.s.terminal.issue:
            refresh()
        else:
            frame.pack_forget()

    def history(self):
        if not self.s:
            return
        if self.details and self.details.winfo_exists():
            self.details.destroy()
        w = self.details = tk.Toplevel(self.root, bg="white")
        w.title(BRAND + "  •  ประวัติและความช่วยเหลือ")
        w.transient(self.root)
        w.maxsize(max(320, w.winfo_screenwidth()-40), max(320, w.winfo_screenheight()-75))
        tk.Label(w, text=self.s.terminal.account, bg=NAVY, fg="white", pady=8).pack(fill="x")
        bottom = tk.Frame(w, bg=PALE, padx=12, pady=8)
        bottom.pack(fill="x", side="bottom")
        tk.Button(bottom, text="คัดลอกข้อความขอความช่วยเหลือ", relief="flat", fg="white", bg=BLUE,
                  command=self.copy_help).pack(side="left")
        tk.Button(bottom, text="กลับ", command=w.destroy, relief="flat", bg=PALE, fg=NAVY).pack(side="right")
        self.version = tk.Button(w, text="รุ่น " + VERSION + "   •   ตรวจรุ่นใหม่บน GitHub",
                                 fg=BLUE, bg="white", relief="flat", font=("Leelawadee UI", 12),
                                 command=self.check_update, wraplength=460)
        self.version.pack(fill="x", side="bottom")
        reports = tk.Frame(w, bg="white", padx=10, pady=6)
        reports.pack(fill="x")
        box = ScrolledText(w, wrap="word", font=("Leelawadee UI", 13), width=48, height=15,
                           padx=16, pady=10, relief="flat", bg="white", fg=NAVY)
        box.pack(fill="both", expand=True)
        box.tag_configure("head", font=("Leelawadee UI", 14, "bold"), foreground=BLUE)
        s = self.s
        box.insert("end", "ข้อมูล ณ " + time.strftime("%d/%m/%Y %H:%M:%S") + "\n", "head")
        box.insert("end", "ระบบรับสัญญาณ  " + connection(s, self.tunnel) + "\n")
        problem = system_issue(s, self.clock, self.tunnel)
        if problem:
            box.insert("end", "จุดที่ต้องตรวจ  " + problem + "\n")
        box.insert("end", MARKET_RULE + "\n")
        box.insert("end", "จำนวนไม้รวมทุกไม้ GOLD ในบัญชีนี้\n")
        box.insert("end", (counts(s) or "ตรวจจำนวนล่าสุดใน MT5") + "\n")
        if latest_entry(s):
            box.insert("end", "\nผลเข้าไม้ล่าสุด\n", "head")
            box.insert("end", latest_entry(s) + "\n")
            if s.entry and s.entry.prices and (s.entry.session == s.session or s.mode in ("stopped", "review")):
                box.insert("end", s.entry.prices + "\n")
        if s.order and (not s.entry or s.order.key != s.entry.key):
            box.insert("end", "\nไม้ล่าสุดที่บอทส่งสำเร็จ\n", "head")
            box.insert("end", last_order(s) + "\n")
        box.insert("end", "\nประวัติสัญญาณของบัญชีนี้\n", "head")
        if not s.events:
            box.insert("end", "ยังไม่มีประวัติให้แสดง\n" if s.events == () else "ตรวจประวัติใน MT5\n")
        for event in s.events or ():
            result = entry_result(event) if event.stage in ("SIGNAL", "PREP") else event.result
            box.insert("end", "\n".join(filter(None, (event.line(), result, event.points, event.prices))) + "\n\n")
        box.insert("end", "\nตรวจสถานะไม้ปัจจุบันใน MT5 เสมอ\n"
                   "การหยุดบอทไม่ปิดไม้และไม่ยกเลิกไม้รอราคา\n"
                   "ตรวจการเปิดแจ้งเตือนใน TradingView แยกต่างหาก")
        box.configure(state="disabled")
        self.report_tabs(w, reports, box)
        w.bind("<Escape>", lambda e: w.destroy())

    def check_update(self):
        if "version" not in self.tasks:
            self.update_text.set("กำลังตรวจรุ่น…")
            if self.details and self.details.winfo_exists():
                self.version.configure(text="กำลังตรวจรุ่น…", state="disabled")
            self.tasks["version"] = (0, self.pool.submit(check_version))

    def setup(self, page="account"):
        from setup_panel import SetupPanel
        if self.setup_window and self.setup_window.window.winfo_exists():
            self.setup_window.window.lift()
            return
        stopped = self.s and self.s.mode == "stopped" and self.s.health in ("offline", "record-only")
        review = self.s and self.s.mode == "review" and windows_update.idle(self.s)
        if (self.awaiting or {"Start", "Stop", "Review"}.intersection(self.tasks)
                or not (stopped or (review and page == "update"))):
            self.notice = ("ระหว่างรอตรวจประวัติ MT5 ให้เลือก “อัปเดต” บนหน้าหลัก" if review and page != "update"
                           else "กรุณารอให้งานเสร็จและหยุดบอทก่อนเปิดตั้งค่า")
            self.render()
            return
        self.notice = ""
        self.setup_window = SetupPanel(self, page)

    def restore(self):
        self.tray.remove()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.next_state = 0

    def close(self):
        if self.setup_window and self.setup_window.window.winfo_exists():
            self.setup_window.window.lift()
            return
        safe = (self.s and self.s.mode == "stopped" and self.s.health == "offline"
                and not self.stopping and not self.awaiting and "Start" not in self.tasks
                and time.monotonic() - self.last_read < 6)
        if safe:
            self.tray.remove()
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.root.destroy()
            return
        if not self.warned:
            if not messagebox.askokcancel("ย่อหน้าต่าง", "การย่อหน้าต่างจะไม่หยุดบอท\n"
                    "เปิดไอคอน NONG ZUUS. อีกครั้งเพื่อกลับมา\nหากต้องการหยุด ให้กดยกเลิกแล้วเลือกหยุดทำงาน",
                    default="cancel", parent=self.root):
                return
            self.warned = True
        if self.tray.hide():
            self.root.withdraw()
        else:
            self.root.iconify()


def main():
    # The named event doubles as a singleton handle and a request to reveal the first window.
    import update_kit
    root = None
    if "--after-update" in sys.argv:
        root = tk.Tk()
        root.withdraw()
    restart = update_kit.ready()
    deadline = time.monotonic() + 60 if restart else 0
    while True:
        wake = win32event.CreateEvent(None, False, False, r"Local\NongZuus.DesktopPanel")
        if win32api.GetLastError() != 183:
            break
        if time.monotonic() >= deadline:
            win32event.SetEvent(wake)
            return
        win32api.CloseHandle(wake)
        time.sleep(0.15)
    if root is None:
        root = tk.Tk()
    else:
        root.deiconify()
    Panel(root, wake)
    root.mainloop()


if __name__ == "__main__":
    main()
