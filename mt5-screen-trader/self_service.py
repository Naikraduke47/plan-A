"""Windows setup checks, local milestones and verified helper output. No Tk calls."""
from dataclasses import dataclass
from importlib import metadata
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time

from bot_status import clock_status, inspect_state, latest_test
from demo_target import DemoTarget, SERVER, SYMBOL
from mt5_accounts import configured_target, terminal_windows
from mt5_worker import worker_lock
from receiver import check_tunnel
from releases import VERSION
from setup_history import FORMS, Progress, windows_receipt

HERE = Path(__file__).resolve().parent
PASS, WAIT, FIX = "ผ่าน", "รอ", "ต้องแก้"


def stamp(t):
    return time.strftime("%d/%m %H:%M:%S", time.localtime(t)) if t else "ยังไม่ได้ตรวจ"


def stopped(s, identity, health):
    return (s.mode == "stopped" and s.stop_set and s.health == health and
            identity and s.terminal.identity == identity and not s.terminal.issue)


def packages_ok():
    try:
        lines = (HERE / "requirements-windows.txt").read_text(encoding="utf-8-sig").splitlines()
        pins = [line.split("==") for line in lines if line and not line.startswith("#")]
        return (sys.version_info[:2] == (3, 14) and sys.maxsize > 2**32 and bool(pins)
                and all(metadata.version(name) == version for name, version in pins))
    except (OSError, ValueError, metadata.PackageNotFoundError):
        return False


def terminal_checks(state, s):
    import MetaTrader5 as mt5
    identity = s.terminal.identity
    def unchanged():
        current = inspect_state(state)
        if s.mode == "review":
            # Windows has already required explicit review of the previous session.
            return (current.mode == "review" and current.stop_set and current.health == "offline"
                    and current.session == s.session and current.stop_token == s.stop_token
                    and current.terminal == s.terminal and not current.details.get("management_review"))
        return stopped(current, identity, s.health)

    with worker_lock(state):
        path = configured_target(state).terminal
        hwnd = terminal_windows().get(path)
        if not hwnd or not unchanged():
            raise ValueError("terminal changed")
        try:
            if not mt5.initialize(path=str(path), timeout=8000):
                raise ValueError("cannot connect")

            def verify():
                info, account = mt5.terminal_info(), mt5.account_info()
                kind = "real" if s.terminal.real else "demo"
                mode = mt5.ACCOUNT_TRADE_MODE_REAL if s.terminal.real else mt5.ACCOUNT_TRADE_MODE_DEMO
                if not (info and account and info.connected and Path(info.path) == path.parent
                        and account.server == SERVER and account.trade_mode == mode
                        and account.margin_mode == mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING
                        and account.trade_allowed and DemoTarget(account.login, path, SERVER, kind).identity == identity):
                    raise ValueError("account changed")
                return bool(info.trade_allowed and not info.tradeapi_disabled and account.trade_expert)

            verify()
            first = mt5.symbol_info_tick(SYMBOL)
            live = False
            for _ in range(20):
                time.sleep(.1)
                tick = mt5.symbol_info_tick(SYMBOL)
                if first and tick and tick.time_msc > first.time_msc and tick.ask >= tick.bid > 0:
                    live = True
                    break
            flat = not s.terminal.real and mt5.positions_get() == mt5.orders_get() == ()
            api = verify()
            if terminal_windows().get(path) != hwnd or not unchanged():
                raise ValueError("terminal changed")
            return live, flat, api
        finally:
            mt5.shutdown()


def setup_issue(state, terminal):
    history = Progress(state, terminal.identity)
    if not terminal.real and not history.rehearsed():
        return "ตั้งค่าครั้งแรก • ซ้อมคำสั่งเดโมให้ครบ 4 แบบ"
    if not windows_receipt(state, history):
        return "ไปที่ TradingView เพื่อตรวจ TEST สำหรับบัญชีและ Webhook นี้"
    return ""


def windows_prestart(state, snapshot):
    """Run off the Tk thread. The launcher still verifies the saved HTTPS endpoint and stop token."""
    def unchanged():
        now = inspect_state(state)
        return (now.mode == snapshot.mode and now.mode in ("stopped", "review")
                and now.stop_set and now.health == "offline" and now.configured
                and now.stop_token == snapshot.stop_token and now.session == snapshot.session
                and now.terminal == snapshot.terminal and not now.terminal.issue
                and now.terminal.identity and not now.details.get("management_review"))

    changed = "บัญชีหรือสถานะเปลี่ยน ตรวจ MT5 ก่อนเริ่มอีกครั้ง"
    if not unchanged():
        return changed
    issue = setup_issue(state, snapshot.terminal)
    if issue:
        return issue
    if not packages_ok():
        return "ตรวจส่วนประกอบ Windows ไม่ผ่าน • เปิดตรวจระบบเพื่อดูรายละเอียด"
    if clock_status()[0] != 1:
        return "ตรวจเวลาเครื่องและอินเทอร์เน็ตอีกครั้ง"
    try:
        live, _, _ = terminal_checks(state, snapshot)
    except (ImportError, RuntimeError, ValueError, OSError):
        return "ตรวจบัญชี MT5 และกราฟ GOLD อีกครั้ง"
    if not live:
        return "รอราคา GOLD ใหม่แล้วกดเริ่มอีกครั้ง"
    if not unchanged():
        return changed
    return setup_issue(state, snapshot.terminal)


@dataclass(frozen=True)
class Check:
    title: str
    level: str
    detail: str
    page: str


def diagnostics(state, identity, test_id, since):
    s = inspect_state(state)
    rows = []

    def add(title, ok, good, bad, page, level=FIX):
        rows.append(Check(title, PASS if ok else level, good if ok else bad, page))

    add("โปรแกรม", packages_ok(), "Python และไลบรารีตรงรุ่น", "ซ่อมส่วนประกอบ", "update")
    add("เวลาเครื่อง", clock_status()[0] == 1, "ตรวจเวลาแล้ว", "ตรวจอินเทอร์เน็ตและ Sync now", "time")
    ready = s.health in ("offline", "record-only") and stopped(s, identity, s.health)
    readings = None
    if ready:
        try:
            readings = terminal_checks(state, s)
        except (ImportError, RuntimeError, ValueError, OSError):
            pass
    live, flat, api = readings or (False, False, False)
    add("MT5", readings is not None, "CastleMarket-Server • Hedging • GOLD",
        "เปิด MT5 ภาษาไทยหรืออังกฤษ ตรวจบัญชีและกราฟ GOLD", "account")
    add("ราคา GOLD", live, "ได้รับราคาใหม่", "รอราคาใหม่ ตรวจตลาดและเครือข่าย", "account", WAIT)
    add("ซ้อมฟอร์ม", flat, "เดโม ไม่มีไม้ทุกสัญลักษณ์",
        "ใช้เดโมว่างเท่านั้น ตรวจ Trade ใน MT5", "forms", WAIT)
    add("จัดการไม้", api, "มีสิทธิ์ API", "ตัวเลือกเสริม • จัดการด้วยตนเอง", "account", WAIT)
    add("ngrok", bool(shutil.which("ngrok.exe")), "พบโปรแกรม", "ซ่อมส่วนประกอบ", "update")
    add("โทเคน", (state.parent / "ngrok-token.dpapi").is_file(),
        "บันทึกในเครื่องแล้ว", "เชื่อมบัญชี ngrok", "tv", WAIT)
    recording = s.health == "record-only"
    tunnel = recording and s.configured and check_tunnel(state) == "ready"
    add("Webhook", tunnel, "กำลังรับแบบบันทึกเท่านั้น", "ตรวจตัวรับและ URL" if recording else
        "ตัวรับปิดอยู่", "tv", FIX if recording else WAIT)
    row = latest_test(state / "alerts.sqlite3", test_id, since) if tunnel else None
    add("TEST", row and row[1] == test_id, "พบรหัสรอบนี้", "ตรวจ Alert Log และข้อความรอบนี้", "tv", WAIT)
    return rows


def safe_report(rows, checked, progress):
    # Only fixed phrases and local timestamps. No raw terminal, subprocess or exception data.
    return "\n".join([f"NONG ZUUS. Windows {VERSION} • {stamp(checked)}",
                      *(f"{r.title} • {r.level} • {r.detail}" for r in rows),
                      *(f"{form} • {stamp(progress.times.get(form))}" for form in FORMS)])


def failure(line):
    for keys, message in (
        (("history changed", "closure", "review trade"), "ตรวจ Trade และ History ก่อนทำต่อ ห้ามส่งซ้ำ"),
        (("positions/orders", "exposure"), "ใช้เดโมที่ไม่มีไม้เปิดหรือคำสั่งค้างทุกสัญลักษณ์"),
        (("account", "terminal", "demo required"), "ตรวจเดโม Castle Market และกราฟ GOLD อีกครั้ง"),
        (("clock", "ntp"), "ตรวจเวลา Windows และอินเทอร์เน็ต"),
        (("quote", "market closed"), "รอราคา GOLD เคลื่อนไหวแล้วลองใหม่"),
        (("m3", "expiration", "pending"), "รอแท่ง M3 ใหม่แล้วตรวจเงื่อนไข Pending"),
        (("worker", "stop state"), "หยุดบอทและรอให้งานอื่นเสร็จ"),
    ):
        if any(k in line.lower() for k in keys):
            return message
    return "ตรวจกราฟ GOLD และหน้าต่างคำสั่งใน MT5"


def stream(script, args):
    env = os.environ.copy()
    env.pop("NONG_ZUUS_MAC", None)
    cmd = [Path(sys.executable).with_name("python.exe"), "-B", "-u", "-X", "utf8", HERE / script, *args]
    with subprocess.Popen(cmd, cwd=HERE, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace") as child:
        for line in child.stdout:
            yield line.strip()
        yield child.wait()


def rehearse(state, identity, forms, emit):
    s = inspect_state(state)
    if not stopped(s, identity, "offline") or s.terminal.real:
        raise ValueError("demo required")
    if forms != FORMS and forms not in [(f,) for f in FORMS]:
        raise ValueError("invalid form")
    kind = "all" if forms == FORMS else forms[0].lower().replace(" ", "-")
    done, active, error, code = [], None, "", None
    for line in stream("preview_orders.py", ["--kind", kind, "--expected-identity", identity]):
        if isinstance(line, int):
            code = line
        elif len(done) < len(forms) and line == "checking " + forms[len(done)]:
            active = forms[len(done)]
            emit("checking", active)
        elif (active and line.startswith("passed " + active + " ") and
              line.endswith("previewed, no new orders or deals") and
              re.match(r"passed (BUY STOP|SELL STOP|BUY|SELL) ", line)[1] == active):
            done.append(active)
            emit("passed", active)
            active = None
        elif line:
            error = failure(line)
    if not stopped(inspect_state(state), identity, "offline"):
        raise ValueError("account changed")
    if code != 0 or tuple(done) != forms:
        return tuple(done) if len(done) < len(forms) else (), error or failure("")
    return forms, ""


BUY_MESSAGE = re.compile(r"BUY SIGNAL: \{\{ticker\}\}\nEntry: \{\{close\}\}\nSL: \d+(\.\d+)?\n"
                         r"TP: \d+(\.\d+)?\nLot Size: 0\.01\nTest-ID: [0-9a-f]{32}\nSent-At: \{\{timenow\}\}")


class DemoNotReady(ValueError):
    """Only safe local instructions issued before the helper publishes a BUY message."""


def demo_once(state, identity, test_id, since, emit):
    s = inspect_state(state)
    if (not stopped(s, identity, "record-only") or s.terminal.real
            or configured_target(state).identity != identity):
        raise DemoNotReady("เลือกเดโมที่ผูกครั้งแรก เปิดกราฟ GOLD และเปิดตัวรับทดสอบ")
    if not Progress(state, identity).rehearsed():
        raise DemoNotReady("ปิดตัวรับแล้วซ้อมให้ครบ 4 ฟอร์มก่อน")
    if check_tunnel(state) != "ready":
        raise DemoNotReady("ตรวจ ngrok และ Webhook URL แล้วส่ง TEST ใหม่")
    row = latest_test(state / "alerts.sqlite3", test_id, since)
    if not row or row[1] != test_id:
        raise DemoNotReady("ไม่พบ TEST ที่ตรงกัน • สร้างรหัสใหม่แล้วเทียบกับ Alert Log")
    message, closed, passed, code = [], False, False, None
    import win32event
    name = "Local\\NongZuus.Close." + secrets.token_hex(16)
    event = win32event.CreateEvent(None, True, False, name)
    args = ["--demo-once", "--test-id", test_id, "--expected-identity", identity, "--close-event", name]
    for line in stream("agent_demo.py", args):
        if isinstance(line, int):
            code = line
        elif line == "BUY SIGNAL: {{ticker}}":
            message = [line]
        elif 0 < len(message) < 7:
            message.append(line)
            text = "\n".join(message)
            if BUY_MESSAGE.fullmatch(text):
                emit("message", text)
        elif match := re.fullmatch(r"COUNTDOWN (\d+) (\d+)", line):
            emit("close", (match[1], int(match[2]), event))
        elif line.startswith("CLOSED "):
            closed = True
            emit("closed", None)
        elif closed and line == "PASS 1/1: BUY 0.01 closed, positions=0 orders=0":
            passed = True
    if not message:
        raise DemoNotReady("ตรวจเดโมว่าง เปิด Toolbox → Trade ให้ Symbol อยู่ซ้ายสุด รอราคา GOLD ใหม่ แล้วตรวจ TEST ใหม่")
    return code == 0 and passed and bool(BUY_MESSAGE.fullmatch("\n".join(message)))
