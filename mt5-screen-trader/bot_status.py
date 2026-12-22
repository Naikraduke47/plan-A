"""Thai desktop diagnostics. Opening or refreshing this window never starts MT5 or the bot."""
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
import json
import os
import re
import sqlite3
from urllib.request import build_opener, ProxyHandler

from activity import read_events
import mt5_labels as labels
from demo_target import DemoTarget, read_target, read_trade_target
from first_run import needs_setup
from receiver import STATE, PORT
from signals import Journal
from trading_clock import TradingClock, ClockError

MODES = {"stopped": "หยุดอยู่", "running": "กำลังทำงาน", "clock-paused": "พักส่งคำสั่งเพื่อตรวจเวลา",
         "confirming": "รอเจ้าของยืนยันบัญชีจริง • ยังไม่ส่งคำสั่ง",
         "starting": "กำลังเริ่ม", "review": "ต้องตรวจสอบ MT5", "unknown": "ตรวจสถานะไม่ได้"}


def latest_test(path, test_id=None, since=0):
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        where = "AND id=? AND updated>=?" if test_id is not None else ""
        args = (test_id, since) if test_id is not None else ()
        row = db.execute(f"""SELECT id,updated FROM signals WHERE status='recorded' {where}
                         AND json_extract(payload,'$.event')='TEST' ORDER BY updated DESC LIMIT 1""", args).fetchone()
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
                     "watching": (0, "Virtual Stop เฝ้าราคา"),
                     "recoverable": (0, "รอ FILLED เพื่อประเมิน Market"),
                     "fallback": (0, "ตรวจผล Market สำรองในประวัติ"),
                     "canceled": (1, "ยกเลิกแล้ว"),
                     "canceled_mismatch": (2, "ยกเลิกแล้ว • ค่าที่ส่งไม่ตรง"),
                     "skipped": (0, "ข้าม")}.get(row[2], (2, "รอตรวจสอบใน MT5"))
    stamp = datetime.fromtimestamp(row[0]).strftime("%d/%m/%Y %H:%M:%S")
    return color, f"{stamp}  •  {side} STOP  •  {result}"


def account_label(login, kind):
    digits = str(login)
    return ("บัญชีทดลอง" if kind == "demo" else "บัญชีเงินจริง") + "  ••••" + (
        digits[-4:] if len(digits) > 4 else digits[-2:] if len(digits) > 2 else "")


@dataclass(frozen=True)
class TerminalStatus:
    issue: str = ""
    account: str = "ยังไม่พบบัญชี"
    real: bool = False
    identity: str = ""


@dataclass(frozen=True)
class Snapshot:
    mode: str
    terminal: TerminalStatus
    rows: dict
    health: str = "offline"
    session: str = ""
    details: dict = field(default_factory=dict)
    events: tuple = ()
    order: object = None
    configured: bool = False
    stop_set: bool = False
    stop_token: str = ""
    entry: object = None


def mt5_status(target, session_key=None):
    # Never initialize MT5 from this window. That could open a closed terminal.
    import win32gui
    from first_run_ui import terminal_windows
    try:
        hwnd = terminal_windows().get(target.terminal)
        if not hwnd:
            if os.environ.get("NONG_ZUUS_MAC") == "1":
                from mac_accounts import verified_title
                verified_title(target.terminal, None, "")
            return TerminalStatus("เปิด MT5 ตัวที่ใช้ติดตั้ง แล้วเข้าสู่ระบบ")
        title = win32gui.GetWindowText(hwnd)
        if os.environ.get("NONG_ZUUS_MAC") == "1":
            from mac_accounts import VERIFY, title_key, verified_title
            current = verified_title(target.terminal, hwnd, title)
            if title_key(title):
                if not current:
                    return TerminalStatus(VERIFY)
                issue = ""
                if session_key and current.identity != session_key:
                    issue = "บัญชีเปลี่ยน กดหยุดทำงานก่อนเริ่มใหม่"
                elif " - [GOLD," not in title:
                    issue = "เปิดกราฟ GOLD ใน MT5"
                return TerminalStatus(issue, account_label(current.login, current.account_type),
                                      current.account_type == "real", current.identity)
    except (OSError, win32gui.error):
        return TerminalStatus("อ่านหน้าต่าง MT5 ไม่ได้ กรุณาตรวจ MT5")
    match = labels.ACCOUNT.match(title)
    if not match:
        return TerminalStatus("ตรวจบัญชีและเซิร์ฟเวอร์ใน MT5 แล้วเปิดกราฟ GOLD")
    login, server, kind = match.groups()
    kind = labels.KINDS[kind]
    identity = DemoTarget(int(login), target.terminal, server, kind).identity
    issue = ""
    if server != target.server:
        issue = "กรุณาสลับเป็น CastleMarket-Server ใน MT5"
    elif session_key and identity != session_key:
        issue = "บัญชีเปลี่ยน กดหยุดทำงานก่อนเริ่มใหม่"
    elif not labels.hedge(title[match.end():]) or " - [GOLD," not in title:
        issue = "ใช้บัญชี Hedging และเปิดกราฟ GOLD"
    return TerminalStatus(issue, account_label(login, kind), kind == "real", identity)


def inspect_state(state):
    db = state / "alerts.sqlite3"
    session = state / "desktop-session.txt"
    sid, mode, details = "", "stopped", {}
    if session.exists():
        sid = session.read_text().strip()
        mode = "unknown"
        if re.fullmatch("[0-9a-f]{32}", sid) and db.is_file():
            details = Journal.desktop_status(db, sid)
            mode = details["state"]
    health = "offline"
    try:
        with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{PORT}/healthz", timeout=0.7) as response:
            data = json.load(response)
            health = "unknown"
            if data.get("service") == "mt5-demo-receiver" and data.get("result") == "online":
                health = data.get("mode", "unknown")
    except OSError:
        pass
    stop_set = (state / "mt5-worker.stop").exists()
    token = state / "desktop-last-stop.txt"
    stop_token = token.read_text().strip() if token.is_file() else "none"
    if mode == "running" and stop_set:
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
    terminal = TerminalStatus("เปิดตั้งค่า แล้วผูกเดโม Castle Market ครั้งแรก", "ยังไม่ผูกบัญชี")
    try:
        rt = state.parent
        if needs_setup(rt):
            profile = (0, "ยังไม่ผูกเดโม")
        else:
            trade = rt / "trade-target.json"
            target = read_trade_target(trade) if trade.exists() else read_target(rt / "demo-target.json")
            session_key = details.get("account_key") if mode in ("confirming", "running", "clock-paused") else None
            profile = (1, "ตั้งค่าแล้ว")
            terminal = mt5_status(target, session_key)
    except (OSError, ValueError, TypeError, KeyError):
        profile = (2, "ให้ผู้ติดตั้งตรวจบัญชีและตำแหน่ง MT5")
        terminal = TerminalStatus(profile[1])
    rows["บัญชีที่ตั้งไว้"] = profile
    events, last, entry = (), None, None
    if not terminal.issue and terminal.identity:
        try:
            events = tuple(read_events(db, terminal.identity))
            entry = next((e for e in events if e.stage in ("SIGNAL", "PREP")), None)
            if entry is None and len(events) == 25:
                entry = next(iter(read_events(db, terminal.identity, entry_only=True)), None)
            last = next(iter(read_events(db, terminal.identity, orders_only=True)), None)
        except (sqlite3.Error, ValueError, TypeError, AttributeError):
            events = None
    if details.get("account_key") != terminal.identity or terminal.issue:
        details = {}
    if mode in ("stopped", "review") and stop_set and health == "offline" and not terminal.issue:
        from order_management import pending_review
        review = pending_review(db, terminal.identity)
        if review:
            details["management_review"] = review
    configured = (state / "webhook-url.txt").is_file() and (state / "route.key").is_file()
    return Snapshot(mode, terminal, rows, health, sid, details, events, last, configured, stop_set, stop_token, entry)


def clock_status():
    clock = TradingClock()
    try:
        clock.verify()
        return 1, "เวลาเครื่องถูกต้อง"
    except ClockError as exc:
        if "Clock offset" in str(exc):
            return 2, "เวลาเครื่องไม่ตรง กดแก้ไขเวลาแล้วเลือก Sync now"
        return 2, "ตรวจเวลาไม่ได้ กรุณาตรวจอินเทอร์เน็ต"


def summary(snapshot, clock):
    mode, terminal = snapshot.mode, snapshot.terminal
    if snapshot.details.get("management_review"):
        return "ต้องตรวจสอบ MT5", 2, snapshot.details["management_review"]["label"]
    if mode == "review":
        return "ต้องตรวจสอบ MT5", 2, terminal.issue or "ตรวจไม้เดิมและประวัติใน MT5 ก่อนเริ่มอีกครั้ง"
    if mode not in ("running", "stopped", "starting", "confirming", "clock-paused"):
        return "ตรวจสถานะไม่ได้", 2, "กดหยุดทำงาน แล้วตรวจรายการใน MT5"
    if mode == "confirming":
        return "รอยืนยันบัญชีจริง", 2, terminal.issue or "ยังไม่ส่งคำสั่ง ตรวจบัญชีก่อนยืนยันใช้เงินจริง"
    if mode == "clock-paused":
        return "บอทพักส่งคำสั่ง", 2, terminal.issue or (
            clock[1] if clock and clock[0] == 2 else "รอบอทตรวจเวลาเครื่องอีกครั้ง")
    title = {"running": "บอทกำลังทำงาน", "starting": "กำลังเริ่มทำงาน", "stopped": "บอทหยุดอยู่"}[mode]
    if terminal.issue:
        return title, 2, terminal.issue
    if not clock:
        return title, 0, "กำลังตรวจเวลาเครื่อง…"
    if clock[0] != 1:
        return title, 2, clock[1]
    if mode == "stopped":
        if snapshot.health == "record-only":
            return title, 0, "กำลังรับสัญญาณเพื่อบันทึกเท่านั้น"
        if not snapshot.configured:
            return title, 2, "เปิดตั้งค่า แล้วทดสอบ TradingView"
        if terminal.real:
            return title, 2, "ต้องยืนยันใช้เงินจริงทุกครั้งที่เริ่ม"
        return title, 0, "เมื่อเริ่ม บอทจะตรวจบัญชีและการเชื่อมต่อ"
    if mode == "starting":
        return title, 0, "กำลังตรวจสอบบัญชีใน MT5"
    if terminal.real:
        return title, 2, "กำลังใช้เงินจริง เปิดคอมพิวเตอร์และ MT5 ไว้"
    return title, 1, "เปิดคอมพิวเตอร์และ MT5 ไว้ระหว่างทำงาน"


if __name__ == "__main__":
    from desktop_panel import main
    main()
