"""Wine-side setup operations. Return fixed descriptions, never terminal data."""
from contextlib import closing, redirect_stdout
import sqlite3
import hashlib
import io
import os
import sys
import time

import bot_status
import receiver
from mt5_accounts import configured_target, terminal_windows
from self_service import FORMS, Progress, stopped, terminal_checks, failure
from mt5_screen import ensure, mt5
from updates import VERSION


class History(Progress):
    version = VERSION
    keys = (*Progress.keys, "bound", "price", "ngrok", "checked", "connected", "cli")


def test_proof(state, identity):
    # This is evidence of a previous connectivity test, never a reusable
    # TradingView ID, order permission, or consent for a supervised demo.
    if not identity:
        return None
    try:
        url = (state / "webhook-url.txt").read_bytes()
        route = (state / "route.key").read_bytes()
    except OSError:
        return None
    if not url or not route:
        return None
    scope = hashlib.sha256(b"mac-test-v1\0" + identity.encode() + b"\0" + url + b"\0" + route)
    return History(state, scope.hexdigest())


def save_test(state, identity, proof, *, cli=False):
    current = test_proof(state, identity)
    if not current or not proof or current.path != proof.path:
        return False
    keys = ("test", "cli") if cli else ("test",)
    return (History(state, identity).save(("test",)) and
            current.save(keys, ("cli",)))


def cli_recorder(state):
    """Attach a receipt only to the pinned demo and original webhook of this CLI server."""
    try:
        target = configured_target(state)
        stamp = (state / "mt5-worker.stop").stat().st_mtime_ns
    except (OSError, ValueError, RuntimeError):
        return None
    proof = test_proof(state, target.identity)
    if target.account_type != "demo" or not proof:
        return None
    route = receiver.route(state)
    url = (state / "webhook-url.txt").read_text(encoding="utf-8")
    stop = state / "mt5-worker.stop"

    def record(host, path):
        if (not host or path != route or url != "https://" + host + path
                or not stop.exists() or stop.stat().st_mtime_ns != stamp):
            return False
        terminal = bot_status.mt5_status(target, target.identity)
        if terminal.issue or terminal.real or terminal.identity != target.identity:
            return False
        return save_test(state, target.identity, proof, cli=True)

    return record


def previous_probe(state):
    # Old CLI runs recorded no account/URL binding. Never turn this timestamp
    # into readiness, a current-session check mark or another demo permit.
    db = state / "alerts.sqlite3"
    if not db.is_file():
        return None
    try:
        with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro", uri=True, timeout=0.2)) as con:
            return con.execute("""SELECT max(s.updated) FROM signals s
                JOIN agent_demo_runs r ON s.id = r.test_id
                WHERE s.mode='capture' AND s.status='recorded'
                AND json_extract(s.payload,'$.event')='TEST' AND s.updated BETWEEN 1 AND ?""",
                (time.time(),)).fetchone()[0]
    except sqlite3.Error:
        return None


def progress(state, identity):
    h = History(state, identity)
    proof = test_proof(state, identity)
    return dict(times=h.times, fresh=[key for key in h.keys if h.recent(key)],
                tested=bool(proof and proof.times.get("test")),
                cli=proof.times.get("cli") if proof and proof.times.get("test") else None,
                count=sum(h.recent(f) for f in FORMS), version=VERSION)


def quote_test(state, identity):
    """Read-only BUY example. No order form or dispatch is involved."""
    from decimal import Decimal
    from demo_target import use_desktop_target
    from mt5_screen import DemoTerminal
    from mt5_worker import worker_lock
    from planb_order_once import fresh_levels
    guard(state, identity, "record-only")
    with worker_lock(state):
        try:
            ensure(use_desktop_target(for_session=True).identity == identity, "บัญชีเปลี่ยน")
            broker = DemoTerminal()
            tick = broker.quote(4, require_new=True)
            info = mt5.symbol_info(broker.symbol)
            ensure(info and info.trade_tick_size > 0, "ตรวจราคา GOLD ใน MT5")
            sl, tp = fresh_levels("BUY", tick, Decimal("6.00"), info.trade_tick_size)
            entry = Decimal(str(tick.ask))
            ensure(sl < entry < tp, "ตรวจราคาใหม่")
            broker.account()
        finally:
            mt5.shutdown()
    guard(state, identity, "record-only")
    return dict(entry=format(entry, "f"), sl=format(sl, "f"), tp=format(tp, "f"))


def guard(state, identity, health, demo=False):
    s = bot_status.inspect_state(state)
    ensure(stopped(s, identity, health) and not s.details.get("management_review")
           and not (demo and s.terminal.real), "ตรวจบัญชีเดิม กราฟ GOLD และสถานะหยุดอีกครั้ง")
    return s


def diagnose(state, identity, native, probe_ok):
    s = bot_status.inspect_state(state)
    ensure(identity == s.terminal.identity, "บัญชีเปลี่ยน กดตรวจระบบอีกครั้ง")
    rows = []
    def add(title, ok, good, remedy, page, waiting=False):
        rows.append([title, "ผ่าน" if ok else "รอ" if waiting else "ต้องแก้",
                     good if ok else remedy, page])

    add("Mac", native.get("mac"), "แพ็กเกจพร้อม", "ซ่อมการติดตั้ง Mac", "update")
    wine = (sys.version_info[:2] == (3,14) and sys.maxsize > 2**32
            and os.environ.get("NONG_ZUUS_MAC") == "1")
    add("Wine", wine, "ตัวเชื่อมตอบกลับ", "ตรวจ MetaTrader 5 และ Wine", "account")
    clock = bot_status.clock_status()[0] == 1
    add("เวลา", clock, "ตรงเวลา", "เปิดวันเวลาอัตโนมัติใน Mac", "time")
    read = None
    if s.health in ("offline","record-only") and stopped(s, identity, s.health):
        try:
            read = terminal_checks(state, s)
        except Exception:
            pass
    live, flat, api = read or (False, False, False)
    add("MT5", read is not None, "CastleMarket • Hedging • GOLD", "ตรวจบัญชี กราฟ GOLD และสิทธิ์เทรด", "account")
    add("สถานะบอท", s.mode=="stopped" and s.stop_set and not s.details.get("management_review"),
        "หยุดอยู่", "หยุดบอทและตรวจผลค้างใน MT5", "account")
    add("ราคา GOLD", live, "ได้รับ Bid/Ask ใหม่", "รอตลาดเปิดและราคาใหม่", "account", True)
    if not s.terminal.real:
        add("เดโม", flat, "ว่างทุกสัญลักษณ์", "ใช้เดโมว่างเพื่อซ้อมเท่านั้น", "forms", True)
    add("จัดการไม้", api, "อนุญาต API", "เสริมเท่านั้น • จัดการเองได้", "account", True)
    add("ngrok", native.get("ngrok"), "ติดตั้งแล้ว", "ซ่อมด้วยตัวติดตั้ง Mac", "update")
    add("โทเคน", native.get("token"), "พบการตั้งค่า", "ตั้งค่า ngrok ใน Keychain", "tv", True)
    recording = s.health == "record-only"
    linked = receiver.check_tunnel(state) if recording else "offline"
    add("ตัวรับ", recording, "บันทึกเท่านั้น", "ปิดอยู่" if s.health=="offline" else "ตรวจพอร์ต 8765", "tv", not recording and s.health=="offline")
    add("อุโมงค์", linked in ("ready","url-changed","url-not-saved"), "เชื่อมต่อแล้ว",
        "ตรวจ ngrok และพอร์ต 4040", "tv", not recording)
    add("Webhook", linked=="ready", "ตรงกับค่าที่บันทึก", "ตรวจ URL เดิมใน TradingView", "tv", not recording)
    add("TEST", probe_ok and linked=="ready", "รับรอบนี้แล้ว", "เทียบ Alert Log กับรหัสรอบนี้", "tv", True)
    add("รุ่นแอป", native.get("version") == VERSION, VERSION, "ตรวจรุ่น Mac", "update")
    after = bot_status.inspect_state(state)
    ensure(after.terminal.identity == identity and after.health == s.health and after.mode == s.mode,
           "สถานะเปลี่ยน กดตรวจระบบอีกครั้ง")
    system_ok = (live and clock and wine and native.get("mac") and native.get("ngrok")
                 and native.get("version") == VERSION and not s.terminal.issue
                 and s.mode == "stopped" and s.stop_set and not s.details.get("management_review"))
    success = [k for k, ok in (("checked", True), ("bound", bool(identity) and not s.terminal.issue),
               ("price", live), ("ngrok", native.get("token") and native.get("ngrok")),
               ("connected", linked == "ready"), ("system", system_ok)) if ok]
    if identity and not History(state, identity).save(success, ("system", "price", "ngrok", "connected")):
        raise ValueError("บันทึกผลไม่ได้ ตรวจพื้นที่ว่างและสิทธิ์เขียนไฟล์")
    return dict(rows=rows, checked=time.time(), identity=identity)


def preview(state, identity, kind):
    import preview_orders
    kinds = {"all":FORMS, "market":FORMS[:2], "pending":FORMS[2:],
             **{f.lower().replace(" ","-"):(f,) for f in FORMS}}
    ensure(kind in kinds, "เลือกแบบฟอร์มอีกครั้ง")
    guard(state, identity, "offline", True)
    h = History(state, identity)
    ensure(h.save(clear=kinds[kind]), "บันทึกสถานะการซ้อมไม่ได้")
    done = []
    def check(label):
        guard(state, identity, "offline", True)
        ensure(label == kinds[kind][len(done)], "wrong preview form")
    def passed(label):
        check(label)
        ensure(h.save((label,)), "บันทึกการซ้อมไม่ได้")
        done.append(label)
    try:
        with redirect_stdout(io.StringIO()):
            preview_orders.run(kind, expected_identity=identity, on_pass=passed, before_form=check)
        ensure(tuple(done) == kinds[kind], "incomplete preview")
        return "ผ่าน " + ", ".join(done) + " • ไม่มีออเดอร์หรือดีลใหม่"
    except Exception as exc:
        reason = failure(str(exc)).replace("Windows","Mac")
        if "Option" in str(exc):
            reason = "ปล่อยปุ่ม Option ใน MT5"
        raise ValueError(f"ตรวจครบ {len(done)}/{len(kinds[kind])} • {reason}") from None
    finally:
        mt5.shutdown()


def demo_chart(state, identity):
    import win32gui
    target = configured_target(state)
    windows = terminal_windows()
    hwnd = windows.get(target.terminal)
    ensure(target.identity == identity and target.account_type == "demo" and len(windows) == 1
           and hwnd and "[GOLD,M3]" in win32gui.GetWindowText(hwnd),
           "เลือกเดโมที่ผูกครั้งแรก เปิด MT5 ตัวเดียวและกราฟ GOLD M3")


def prestart(state, identity, health, demo=False):
    s = guard(state, identity, health, demo)
    from readiness import next_step
    action = next_step(progress(state, identity), s.terminal.real, s.configured)
    ensure(not action, action[0] if action else "")
    ensure(bot_status.clock_status()[0] == 1, "ตรวจเวลา Mac อีกครั้ง")
    live, flat, _ = terminal_checks(state, s)
    ensure(live, "รอราคา GOLD ใหม่แล้วตรวจอีกครั้ง")
    if demo:
        demo_chart(state, identity)
        ensure(flat and History(state,identity).rehearsed(),
               "ใช้เดโมที่ผูกครั้งแรก Trade ว่าง และซ้อม 4/4 ภายใน 24 ชั่วโมง")
