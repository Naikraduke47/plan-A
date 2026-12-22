"""Presentation and desktop lifecycle. No dispatch functions in this module."""
from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import re
import subprocess
import time
from activity import OBSERVATIONS, OUTCOMES, reason_text
from entry_price import DEFAULT_MAX_ADVERSE_POINTS
from bot_status import summary
from releases import VERSION, check_version


def control(s, clock, starting=False, stopping=False):
    if stopping:
        return "", "กำลังหยุด…"
    if s.mode in ("running", "clock-paused"):
        return "Stop", "หยุดทำงาน"
    if starting or s.mode in ("starting", "confirming"):
        return "Stop", "ยกเลิกการเริ่ม"
    if s.details.get("management_review") and s.stop_set and s.health == "offline":
        return "Review", "ตรวจผลจัดการไม้"
    if s.mode == "review" and s.stop_set and s.health == "offline":
        # A review may require a manual MT5 check before a new session.
        if s.terminal.issue or not s.configured or not clock or clock[0] != 1:
            return "", "รอตรวจสอบ"
        return "Review", "ตรวจสอบก่อนเริ่มใหม่"
    if s.mode != "stopped" or s.health != "offline":
        return "Stop", "หยุดทำงาน"
    if not clock or clock[0] != 1 or s.terminal.issue or not s.terminal.identity or not s.configured:
        return "", "ยังไม่พร้อมเริ่ม"
    return "Start", "เริ่มทำงาน"


def run_control(action, snapshot, *, manage=False, fallback=False):
    if action not in ("Start", "Stop"):
        raise ValueError("invalid command")
    env = os.environ.copy()
    env.pop("NONG_ZUUS_FALLBACK", None)
    if action == "Start" and fallback is True and not snapshot.terminal.real:
        env["NONG_ZUUS_FALLBACK"] = snapshot.terminal.identity
    env["NONG_ZUUS_MANAGE"] = "1" if manage and action == "Start" else "0"
    if action == "Start":
        if not snapshot.terminal.identity or not snapshot.stop_token:
            raise ValueError("missing account or stop marker")
        env.update(NONG_ZUUS_EXPECTED_ACCOUNT=snapshot.terminal.identity,
                   NONG_ZUUS_EXPECTED_STOP=snapshot.stop_token)
    script = Path(__file__).with_name("bot-control.ps1")
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # A panel launched by pwsh can inherit incompatible PowerShell 7 security modules.
    # Resolve the bundled Windows PowerShell modules in this child process only.
    env["PSMODULEPATH"] = str(exe.parent / "Modules")
    env["NONG_ZUUS_PANEL"] = "1"
    # A long-lived receiver can inherit redirected pipe handles. Wait for the control
    # script's exit code only, never for EOF from all of its descendants.
    result = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                             "-ExecutionPolicy", "RemoteSigned", "-File", script, "-Action", action, "-Quiet"],
                            cwd=script.parent, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    if not result.returncode:
        return ""
    if action == "Stop":
        return "ยังยืนยันการหยุดไม่ได้ กรุณาตรวจ MT5 แล้วลองหยุดอีกครั้ง"
    if result.returncode == 22:
        return "เชื่อมระบบรับสัญญาณไม่ได้ ตรวจอินเทอร์เน็ตและขอความช่วยเหลือ"
    return "เริ่มไม่สำเร็จ ตรวจบัญชี MT5 และการเชื่อมต่อ"


def connection(s, tunnel):
    if s.mode == "clock-paused":
        return "พักส่งคำสั่ง"
    if s.mode != "running":
        return "บันทึกเท่านั้น" if s.health == "record-only" else "ปิดอยู่" if s.health == "offline" else "กำลังตรวจสอบ"
    expected = "live" if s.terminal.real else "demo"
    if s.health != expected or s.terminal.issue:
        return "ตรวจการเชื่อมต่อ"
    return {None: "กำลังตรวจสอบ", "ready": "พร้อมรับสัญญาณ",
            "url-changed": "ที่อยู่รับสัญญาณเปลี่ยน"}.get(tunnel, "เชื่อมต่อไม่ได้")


def counts(s):
    details = s.details
    stamp = details.get("book_time")
    positions, orders = details.get("positions"), details.get("orders")
    if not stamp or positions is None or orders is None:
        return ""
    if s.mode == "running" and not -2 <= time.time() - stamp < 12:
        return ""
    prefix = "" if s.mode == "running" else datetime.fromtimestamp(stamp).strftime("ณ %d/%m %H:%M\n")
    text = f"{prefix}เปิดอยู่ {positions} ไม้     รอราคา {orders} ไม้"
    owners = details.get("ownership")
    if owners == "unknown":
        return text + "\nแยกเจ้าของไม่ครบ • ยังรับไม้ใหม่"
    if isinstance(owners, (tuple,list)) and len(owners) == 2:
        return text + f"\nบอท {owners[0]} ไม้     มือ {owners[1]} ไม้"
    return text


MARKET_RULE = f"Market • ยอมเสียราคาได้ไม่เกิน {DEFAULT_MAX_ADVERSE_POINTS:f} จุดจาก Entry"


def entry_result(event, proof=None):
    """An observation on TradingView is not evidence of a broker fill."""
    if event.status in ("skipped", "rejected"):
        reason = event.result.removeprefix("ข้าม • ")
        if event.points and reason == "ราคาเกินระยะที่กำหนด":
            reason = "ราคาเกินเกณฑ์"
        return "ไม่เข้าไม้ • " + (reason or "ไม่มีสาเหตุในบันทึก")
    if event.status in ("uncertain", "reviewed", "owner_reviewed"):
        return "ยังยืนยันไม่ได้ • ตรวจ History ใน MT5 ห้ามส่งซ้ำ"
    if event.status == "filled":
        return {"open": "เข้าไม้แล้ว • ยังเปิดอยู่", "closed": "เข้าไม้แล้ว • ปิดแล้ว"}.get(
            proof, "เข้าไม้แล้ว • ยืนยันดีลใน MT5")
    if event.status == "placed":
        # A follow-up can supply final ticket evidence before the next book refresh.
        if not proof or proof == "unverified" or (proof == "waiting" and event.outcome):
            if event.outcome == "filled":
                return "เข้าไม้แล้ว • Pending จับคู่แล้ว"
            proof = event.outcome
        return {"open": "เข้าไม้แล้ว • ยังเปิดอยู่", "closed": "เข้าไม้แล้ว • ปิดแล้ว",
                "waiting": "วาง Pending แล้ว • รอราคา", "expired": "ไม่เข้าไม้ • Pending หมดอายุ",
                "failed": "ไม่เข้าไม้ • โบรกเกอร์ปฏิเสธ", "canceled": "ไม่เข้าไม้ • Pending ถูกยกเลิก",
                "partial": "จับคู่บางส่วน • ตรวจ MT5"}.get(proof, "วาง Pending แล้ว • ตรวจผลใน MT5")
    if event.stage == "SIGNAL" and event.status in ("", "recorded"):
        return "ไม่เข้าไม้ • " + event.result.removeprefix("ไม่ได้ส่ง • ")
    return event.result


def latest_entry(s):
    if not s.terminal.identity or s.terminal.issue:
        return ""
    if s.events is None:
        return "อ่านประวัติไม่ได้ • ตรวจ MT5"
    event = s.entry
    if not event:
        return "ยังไม่มีสัญญาณเข้าไม้ในรอบนี้" if s.mode in ("running","clock-paused") else "ยังไม่มีประวัติสัญญาณเข้าไม้"
    active = s.mode in ("running", "clock-paused")
    if active and event.session != s.session:
        return "ยังไม่มีสัญญาณเข้าไม้ในรอบนี้"
    stamp = datetime.fromtimestamp(event.received).strftime("%H:%M:%S" if active else "%d/%m %H:%M:%S")
    proof = s.details.get("latest")
    # Never label a position as currently open using a stopped or stale snapshot.
    state = (proof[1] if s.mode == "running" and proof and proof[0] == event.key and counts(s) else None)
    result = entry_result(event, state)
    if event.status in ("queued", "preparing", "submitting") and s.mode in ("review", "stopped"):
        result = "ผลยังไม่ยืนยัน • ตรวจ Trade และ History"
    return "\n".join(filter(None, (stamp + "   " + event.label, result, event.points)))


def system_issue(s, clock, tunnel):
    if s.terminal.issue:
        return s.terminal.issue
    if s.mode == "review" and s.details.get("reason"):
        return reason_text(s.details["reason"])
    if s.mode == "clock-paused" or clock and clock[0] == 2:
        return "ตรวจเวลา Windows และอินเทอร์เน็ต"
    if s.mode == "running":
        if s.health != ("live" if s.terminal.real else "demo"):
            return "โหมดตัวรับในเครื่องไม่ตรงกับบัญชี"
        if tunnel not in (None, "ready"):
            return {"url-changed": "Webhook URL เปลี่ยน • ตรวจ TradingView",
                    "url-not-saved": "ไม่พบ URL ที่บันทึกไว้ • ตรวจการตั้งค่า"}.get(
                        tunnel, "ติดต่อ Webhook ไม่ได้ • ตรวจ ngrok และอินเทอร์เน็ต")
    return ""


def last_order(s):
    event = s.order
    if not event:
        return ""
    proof = s.details.get("latest")
    result = event.result
    if proof and proof[0] == event.key and counts(s):
        result = OUTCOMES.get(proof[1], result)
    return datetime.fromtimestamp(event.received).strftime("%d/%m %H:%M") + "   " + event.label + "\n" + result


def latest_signal(s):
    if s.events is None:
        return "อ่านประวัติไม่ได้ กรุณาตรวจ MT5"
    if s.events and s.events[0].session == s.session:
        event = s.events[0]
        if s.order and event.key == s.order.key:
            return ""
        return signal_line(s, event)
    if s.mode == "running":
        return "ยังไม่มีสัญญาณใหม่ในรอบนี้"
    return ""


def signal_line(s, event):
    result = event.result
    if (result == OBSERVATIONS["CANCEL"] and s.mode == "running" and counts(s)
            and not s.terminal.issue and s.details["book_time"] >= event.received
            and s.details["orders"] == 0):
        # An empty book cannot prove why a pending order disappeared.
        result = "แจ้งยกเลิก • ไม่มีไม้รอราคา"
    return datetime.fromtimestamp(event.received).strftime("%H:%M:%S") + "   " + event.label + "\n" + result


def chart_notice(s):
    if (s.mode not in ("running", "clock-paused") or not s.terminal.identity or s.terminal.issue
            or not s.events or s.events[0].session != s.session):
        return ""
    if s.events[0].stage not in ("SIGNAL", "PREP"):
        return latest_signal(s)
    for event in s.events[1:]:
        if (event.session == s.session and event.stage in ("FILLED", "CANCEL", "SAME_BAR")
                and 0 <= time.time() - event.received < 60):
            return signal_line(s, event)
    return ""


def help_text(s, clock, tunnel):
    # Allowlisted labels only. Never copy account digits, paths, signal IDs or raw exceptions.
    mode = summary(s, clock)[0]
    kind = ("เงินจริง" if s.terminal.real else "ทดลอง") if s.terminal.identity else "ยังตรวจไม่ได้"
    diagnostic = ""
    if s.terminal.identity and not s.terminal.issue:
        for event in s.events or ():
            if s.mode in ("running", "clock-paused") and event.session != s.session:
                continue
            if event.stage == "PREP" and event.status == "skipped" and event.prices:
                diagnostic = "\n" + "\n".join((event.line(), entry_result(event), event.points, event.prices))
                break
    return (f"ช่วยตรวจ NONG ZUUS. รุ่น {VERSION} บนเครื่องนี้ตามคู่มือโปรเจกต์แบบอ่านอย่างเดียว "
            "ห้ามเปิดบอทหรือส่งออเดอร์\n"
            f"บอท {mode}\nบัญชี {kind}\nMT5 {s.terminal.issue or 'พบหน้าต่าง'}\n"
            f"ระบบรับสัญญาณ {connection(s, tunnel)}\n"
            f"เวลา {clock[1] if clock else 'กำลังตรวจ'}" + diagnostic)
