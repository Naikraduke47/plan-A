"""Thai desktop diagnostics. Opening or refreshing this window never starts MT5 or the bot."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import tkinter as tk
from tkinter import messagebox
from urllib.request import build_opener, ProxyHandler
import webbrowser

from demo_target import DemoTarget, read_target, read_trade_target
from first_run import needs_setup
from receiver import STATE, PORT
from signals import Journal
from trading_clock import TradingClock, ClockError

ROOT = Path(__file__).parent
COLORS = ("#936012", "#006956", "#b22f28")
MODES = {"stopped": "หยุดอยู่", "running": "กำลังทำงาน", "clock-paused": "พักส่งคำสั่งเพื่อตรวจเวลา",
         "confirming": "รอเจ้าของยืนยันบัญชีจริง • ยังไม่ส่งคำสั่ง",
         "starting": "กำลังเริ่ม", "review": "ต้องตรวจสอบ MT5", "unknown": "ตรวจสถานะไม่ได้"}


def latest_test(path):
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        row = db.execute("""SELECT id,updated FROM signals WHERE status='recorded'
                         AND json_extract(payload,'$.event')='TEST' ORDER BY updated DESC LIMIT 1""").fetchone()
        if row:
            stamp = datetime.fromtimestamp(row[1]).strftime("%d/%m/%Y %H:%M:%S")
            return stamp, row[0] if re.fullmatch(r"tv-test-[0-9TZ:.-]{1,35}", row[0]) else "TEST"


def latest_demo_order(path):
    """Show only tagged one-off demo results. A fill does not imply an open position."""
    if not path.is_file():
        return 0, "ยังไม่มีผลส่งเดโม"
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        row = db.execute("""SELECT updated,status,payload FROM signals
                           WHERE id GLOB 'planb@*' AND mode='demo'
                           ORDER BY updated DESC, rowid DESC LIMIT 1""").fetchone()
    if not row:
        return 0, "ยังไม่มีผลส่งเดโม"
    updated, state, payload = row
    data = json.loads(payload)
    side, lots = data.get("side"), str(data.get("lots", ""))
    if side not in ("BUY", "SELL") or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,8})?", lots):
        return 2, "ตรวจรายละเอียดออเดอร์ใน MT5"
    stamp = datetime.fromtimestamp(updated).strftime("%d/%m/%Y %H:%M:%S")
    color, action = {"filled": (1, "จับคู่แล้ว"), "skipped": (0, "ข้าม"),
                     "preparing": (0, "กำลังตรวจ"), "submitting": (0, "รอยืนยัน")}.get(
                         state, (2, "ตรวจประวัติ MT5"))
    return color, f"{stamp}  •  {side} {lots} ล็อต  •  {action}"


def latest_pending(path, identity):
    missing = (0, "ยังไม่มีผล Pending ของบัญชีนี้")
    if not identity or not path.is_file():
        return missing
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_pending'").fetchone():
            return missing
        row = db.execute("""SELECT r.received_utc,r.event_json,p.status FROM desktop_pending p
                          JOIN planb_receipts r ON p.receipt=r.id WHERE p.account_key=?
                          ORDER BY r.id DESC LIMIT 1""", (identity,)).fetchone()
    if not row:
        return missing
    event = json.loads(row[1])
    side = event.get("side")
    if side not in ("BUY", "SELL"):
        return 2, "ตรวจ Pending ใน MT5"
    color, result = {"placed": (0, "เคยวางแล้ว • ดูสถานะล่าสุดใน MT5"),
                     "canceled": (1, "ยกเลิกแล้ว"),
                     "canceled_mismatch": (2, "ยกเลิกแล้ว • ค่าที่ส่งไม่ตรง"),
                     "skipped": (0, "ข้าม")}.get(row[2], (2, "รอตรวจสอบใน MT5"))
    stamp = datetime.fromtimestamp(row[0]).strftime("%d/%m/%Y %H:%M:%S")
    return color, f"{stamp}  •  {side} STOP  •  {result}"


def account_label(login, kind):
    digits = str(login)
    return ("เดโม" if kind == "demo" else "บัญชีจริง") + " ••••" + (digits[-2:] if len(digits) > 2 else "")


@dataclass(frozen=True)
class TerminalStatus:
    issue: str = ""
    account: str = "ยังไม่พบบัญชี"
    real: bool = False


@dataclass(frozen=True)
class Snapshot:
    mode: str
    terminal: TerminalStatus
    rows: dict


def mt5_status(target, session_key=None):
    # Read only the existing terminal's title. MT5 initialization can launch a closed terminal.
    import win32gui
    from first_run_ui import terminal_windows
    try:
        hwnd = terminal_windows().get(target.terminal)
        if not hwnd:
            return TerminalStatus("เปิด MT5 ที่ใช้ติดตั้ง แล้วล็อกอินบัญชีที่ต้องการ")
        title = win32gui.GetWindowText(hwnd)
    except (OSError, win32gui.error):
        return TerminalStatus("อ่านหน้าต่าง MT5 ไม่ได้ กดรายละเอียดแล้วตรวจใหม่")
    match = re.match(r"^([0-9]+) - ([^:]+): (Demo|Real) Account - ", title)
    if not match:
        return TerminalStatus("ตรวจบัญชีใน MT5 และเลือกภาษาอังกฤษ")
    login, server, kind = match.groups()
    kind = kind.lower()
    issue = ""
    if server != target.server:
        issue = "กรุณาสลับเป็น CastleMarket-Server ใน MT5"
    elif session_key and DemoTarget(int(login), target.terminal, server, kind).identity != session_key:
        issue = "บัญชีเปลี่ยน กด Stop Bot ก่อนเริ่มรอบใหม่"
    elif not title[match.end():].startswith("Hedge - ") or " - [GOLD," not in title:
        issue = "ใช้บัญชี Hedging และเปิดกราฟ GOLD"
    return TerminalStatus(issue, account_label(login, kind), kind == "real")


def inspect_state(state):
    db = state / "alerts.sqlite3"
    session = state / "desktop-session.txt"
    mode = "stopped"
    details = {}
    if session.exists():
        sid = session.read_text().strip()
        mode = "unknown"
        if re.fullmatch("[0-9a-f]{32}", sid) and db.is_file():
            details = Journal.desktop_status(db, sid)
            mode = details["state"]
    health = "offline"
    try:
        with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{PORT}/healthz", timeout=1) as response:
            data = json.load(response)
            if data.get("service") == "mt5-demo-receiver" and data.get("result") == "online":
                health = data.get("mode")
            else:
                health = "unknown"
    except OSError:
        pass
    if mode == "running" and ((state / "mt5-worker.stop").exists() or health not in ("demo", "live")):
        mode = "unknown"
    if mode == "stopped" and health not in ("offline", "record-only"):
        mode = "unknown"
    rows = {
        "บอท": (1 if mode == "running" else 0 if mode in ("stopped", "starting") else 2,
                MODES.get(mode, MODES["unknown"])),
        "ตัวรับในเครื่อง": (1 if health in ("record-only", "demo") else 0 if health == "offline" else 2,
                           {"offline": "ปิดอยู่", "record-only": "บันทึกอย่างเดียว", "demo": "โหมดเดโม",
                            "live": "กำลังรับสัญญาณบัญชีจริง"}.get(health, "ตรวจไม่ได้")),
    }
    identity = None
    terminal = TerminalStatus("กดรายละเอียด แล้วเลือกผูกเดโม Castle Market", "ยังไม่ผูกเดโม")
    try:
        rt = state.parent
        if needs_setup(rt):
            profile = (0, "ยังไม่ผูกเดโม • หากยังไม่มี ให้สร้างเดโม Hedging กับ Castle Market ก่อน")
        else:
            trade = rt / "trade-target.json"
            t = read_trade_target(trade) if trade.exists() else read_target(rt / "demo-target.json")
            session_key = details.get("account_key") if mode in ("confirming", "running", "clock-paused") else None
            identity = session_key or t.identity
            profile = (1 if t.account_type == "demo" else 2,
                       f"{account_label(t.login, t.account_type)}  •  {t.server} / {t.symbol}")
            terminal = mt5_status(t, session_key)
            if session_key:
                kind = details.get("account_type")
                suffix = details.get("account", "")
                if kind in ("real","demo") and re.fullmatch(r"\*{4}[0-9]{0,2}", suffix):
                    profile = (2 if kind == "real" else 1,
                               ("บัญชีจริง " if kind == "real" else "เดโม ") + suffix + " • เฉพาะรอบนี้")
    except (OSError, ValueError, TypeError, KeyError):
        profile = (2, "ตรวจไฟล์บัญชีและตำแหน่ง MT5 • รองรับเฉพาะ Castle Market")
        terminal = TerminalStatus(profile[1])
    rows["บัญชีที่ตั้งไว้"] = profile
    test = latest_test(db)
    rows["TEST ล่าสุด"] = (0, "ยังไม่มี TEST" if not test else "  •  ".join(test))
    rows["ผลส่งเดโมล่าสุด"] = latest_demo_order(db)
    rows["Pending ล่าสุด"] = latest_pending(db, identity)
    return Snapshot(mode, terminal, rows)


def summary(snapshot, clock):
    """Return the headline, its color index and one next step, independent of historical orders."""
    mode, terminal = snapshot.mode, snapshot.terminal
    if mode == "review":
        return "ต้องตรวจสอบ MT5", 2, "ตรวจออเดอร์และประวัติใน MT5 ก่อนเริ่มใหม่"
    if mode not in ("running", "stopped", "starting", "confirming", "clock-paused"):
        return "ตรวจสถานะไม่ได้", 2, "กดรายละเอียด แล้วเลือกตรวจใหม่"
    if mode == "confirming":
        return "รอยืนยันบัญชีจริง", 2, terminal.issue or "ยังไม่ส่งคำสั่ง ตรวจบัญชีก่อนยืนยันใช้เงินจริง"
    if mode == "clock-paused":
        return "บอทพักส่งคำสั่ง", 2, terminal.issue or (
            clock[1] if clock and clock[0] == 2 else "รอบอทตรวจเวลา Windows อีกครั้ง")
    title = "บอท" + MODES[mode]
    if terminal.issue:
        return title, 2, terminal.issue
    if not clock:
        return title, 0, "กำลังตรวจเวลา Windows…"
    if clock[0] != 1:
        return title, 2, clock[1]
    if mode == "stopped":
        if terminal.real:
            return title, 2, "เมื่อกด Start Bot ต้องยืนยันใช้เงินจริงทุกครั้ง"
        return title, 0, "เริ่มด้วยไอคอน Start Bot บนเดสก์ท็อป"
    if mode == "starting":
        return title, 0, "รอตรวจสอบบัญชีใน MT5"
    if terminal.real:
        return title, 2, "กำลังใช้เงินจริง กด Stop Bot ก่อนสลับบัญชี"
    return title, 1, "กด Stop Bot ก่อนสลับบัญชีใน MT5"


def clock_status():
    clock = TradingClock()
    try:
        clock.verify()
        return 1, f"ผ่าน • เวลาต่าง {abs(clock.offset):.3f} วินาที"
    except ClockError as exc:
        if "Clock offset" in str(exc):
            return 2, "คลาดเกิน 2 วินาที • เปิดตั้งเวลาแล้วกด Sync now"
        return 2, "ยืนยันเวลาไม่ได้ • ตรวจอินเทอร์เน็ตแล้วลองใหม่"


def main():
    root = tk.Tk()
    root.title("Bot Status  •  Castle Market")
    root.configure(bg="white")
    root.option_add("*Font", "{Leelawadee UI} 11")
    width = int(root.winfo_fpixels("3.85i"))
    root.minsize(width, 1)
    root.resizable(False, False)
    main_panel = tk.Frame(root, bg="white", padx=22, pady=16)
    main_panel.pack(fill="x")
    headline = tk.Label(main_panel, bg="white", fg="#142c43", anchor="w",
                        text="กำลังตรวจสถานะ…", font=("Leelawadee UI", 17, "bold"))
    headline.pack(fill="x")
    account = tk.Label(main_panel, bg="white", fg="#142c43", anchor="w",
                       text="MT5    —", font=("Leelawadee UI", 12, "bold"))
    account.pack(fill="x", pady=(6, 2))
    hint = tk.Label(main_panel, bg="white", fg="#485d70", anchor="w", justify="left",
                    wraplength=width - 54)
    hint.pack(fill="x")
    footer = tk.Frame(root, bg="#f1f5fa", padx=18, pady=7)
    footer.pack(fill="x")
    note = tk.Label(footer, bg="#f1f5fa", fg="#53687a", font=("Leelawadee UI", 10))
    note.pack(side="left")
    details = tk.Frame(root, bg="#f1f5fa")

    def toggle_details():
        if details.winfo_manager():
            details.pack_forget()
            toggle.configure(text="รายละเอียด  ▾")
        else:
            details.pack(fill="x")
            toggle.configure(text="ซ่อนรายละเอียด  ▴")

    toggle = tk.Button(footer, text="รายละเอียด  ▾", command=toggle_details, relief="flat",
                       bg="#f1f5fa", fg="#105e94", cursor="hand2", font=("Leelawadee UI", 11, "bold"))
    toggle.pack(side="right")
    content = tk.Frame(details, bg="white", padx=12, pady=6)
    content.pack(padx=14, fill="x")
    fields = {}
    for i, key in enumerate(("ตัวรับในเครื่อง", "บัญชีที่ตั้งไว้", "เวลา Windows", "TEST ล่าสุด",
                             "ผลส่งเดโมล่าสุด", "Pending ล่าสุด")):
        caption = "บัญชีอ้างอิง" if key == "บัญชีที่ตั้งไว้" else key
        tk.Label(content, text=caption, bg="white", fg="#38485b").grid(row=i, column=0, sticky="nw", pady=2)
        label = tk.Label(content, text="กำลังตรวจ…", bg="white", anchor="w", justify="left",
                         wraplength=int(width * 0.58))
        label.grid(row=i, column=1, sticky="w", padx=(10, 0), pady=2)
        fields[key] = label
    tools = tk.Frame(details, bg="#f1f5fa")
    tools.pack(fill="x", padx=10, pady=5)
    pool = ThreadPoolExecutor(2)
    tasks = {}
    report = {}
    snapshot = None
    last_clock = -60

    def put(k, status):
        report[k] = status
        if k in fields:
            fields[k].configure(text=status[1], fg=COLORS[status[0]])

    def render():
        if snapshot is None:
            return
        title, color, instruction = summary(snapshot, report.get("เวลา Windows"))
        headline.configure(text="●  " + title, fg=COLORS[color])
        account.configure(text="MT5    " + snapshot.terminal.account,
                          fg=COLORS[2] if snapshot.terminal.real else "#142c43")
        hint.configure(text=instruction, fg=COLORS[2] if color == 2 else "#485d70")

    def refresh():
        nonlocal last_clock
        if "state" not in tasks:
            tasks["state"] = pool.submit(inspect_state, STATE)
        if "clock" not in tasks and time.monotonic() - last_clock >= 60:
            tasks["clock"] = pool.submit(clock_status)
            last_clock = time.monotonic()

    def poll():
        nonlocal snapshot
        for task, future in list(tasks.items()):
            if not future.done():
                continue
            del tasks[task]
            try:
                result = future.result()
                if task == "state":
                    snapshot = result
                    for k, status in result.rows.items():
                        put(k, status)
                    note.configure(text="ตรวจล่าสุด " + time.strftime("%H:%M:%S"))
                elif task == "clock":
                    put("เวลา Windows", result)
                else:
                    lines = [s for s in result.stdout.splitlines() if s.startswith(("passed ", "checking "))]
                    messagebox.showinfo("ผลซ้อมฟอร์ม", "\n".join(lines) + ("\nผ่านครบ • ไม่ได้ส่งคำสั่ง" if result.returncode == 0
                        else "\nซ้อมไม่ครบ • ตรวจเวลา บัญชีเดโม ราคา และประวัติ MT5 แล้วลองใหม่"))
            except Exception:
                if task == "state":
                    snapshot = Snapshot("unknown", TerminalStatus(), {})
                    note.configure(text="ตรวจสถานะไม่สำเร็จ")
                    for k in ("บอท", *fields):
                        if k != "เวลา Windows":
                            put(k, (2, "ตรวจไม่ได้ • ลองใหม่"))
                elif task == "clock":
                    put("เวลา Windows", (2, "ตรวจเวลาไม่ได้ กดรายละเอียดแล้วตรวจใหม่"))
                else:
                    messagebox.showerror("ผลซ้อมฟอร์ม", "ตรวจผลซ้อมไม่ได้ กรุณาตรวจ MT5")
            render()
        root.after(250, poll)

    def cycle():
        refresh()
        root.after(5000, cycle)

    def retry():
        nonlocal last_clock
        last_clock = -60
        refresh()

    def copy():
        # Only fixed diagnostic labels and state. Never copy paths, account IDs or webhook credentials.
        root.clipboard_clear()
        root.clipboard_append("\n".join(k + "  " + v[1].split("  •  tv-test-")[0]
            for k, v in report.items() if k not in ("ผลส่งเดโมล่าสุด", "บัญชีที่ตั้งไว้", "บัญชีใน MT5")))
        messagebox.showinfo("รายงาน", "คัดลอกแล้ว • วางให้ผู้สอนตรวจได้ ยังไม่ได้ส่งออกจากเครื่อง")

    def rehearse():
        if "forms" in tasks:
            return
        if report.get("บอท") != (0, MODES["stopped"]) or report.get("บัญชีที่ตั้งไว้", (0,))[0] != 1:
            messagebox.showwarning("ยังไม่พร้อม", "ผูกเดโม Castle Market แล้วกด Stop Bot ก่อนซ้อม")
            return
        if messagebox.askokcancel("ซ้อมเดโม", "เปิด MT5 ภาษาอังกฤษที่กราฟ GOLD ปิดหน้าต่างคำสั่งอื่นและหยุดบอทอื่นก่อน\n"
                                   "จะเปิดและปิดฟอร์ม 4 ครั้งโดยไม่ส่งออเดอร์ กรุณาเว้นการใช้ MT5 ระหว่างซ้อม"):
            tasks["forms"] = pool.submit(subprocess.run, [sys.executable, "-B", str(ROOT / "preview_orders.py")],
                                         capture_output=True, text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)

    def bind():
        if report.get("บอท") == (0, MODES["stopped"]) and report.get("บัญชีที่ตั้งไว้", (2,))[0] == 0:
            subprocess.Popen([sys.executable, "-B", str(ROOT / "first_run.py"), "setup"])
        else:
            messagebox.showinfo("ผูกเดโม", "ใช้ได้เมื่อบอทหยุดและยังไม่มีบัญชีที่ผูกไว้เท่านั้น")

    def chart():
        webbrowser.open("https://www.tradingview.com/chart/")

    for i, (name, command) in enumerate([("ตรวจใหม่", retry), ("ตั้งเวลา Windows", lambda: os.startfile("ms-settings:dateandtime")),
            ("เปิด TradingView", chart), ("ผูกเดโม", bind), ("ซ้อม 4 ฟอร์ม", rehearse), ("คัดลอกรายงาน", copy)]):
        tk.Button(tools, text=name, command=command, bg="#e1eaf3", fg="#153953", relief="flat",
                  padx=3, pady=2).grid(row=i // 3, column=i % 3,
                                        padx=4, pady=3, sticky="ew")
        tools.columnconfigure(i % 3, weight=1)
    cycle()
    poll()
    root.mainloop()


if __name__ == "__main__":
    main()
