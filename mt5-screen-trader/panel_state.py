"""Presentation and desktop lifecycle. No dispatch functions in this module."""
from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.request import urlopen

from activity import OBSERVATIONS, OUTCOMES
from bot_status import summary

VERSION = Path(__file__).with_name("VERSION").read_text(encoding="ascii").strip()


def check_version():
    """Explicit read-only check. No credentials, automatic installs or trading data."""
    url = "https://raw.githubusercontent.com/Naikraduke47/plan-A/main/mt5-screen-trader/VERSION"
    try:
        with urlopen(url, timeout=6) as response:
            latest = response.read(64).decode("ascii").strip()
            if response.geturl() != url or not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){2}", latest):
                raise ValueError
        if tuple(map(int, latest.split("."))) > tuple(map(int, VERSION.split("."))):
            return f"มีรุ่น {latest} กรุณาหยุดบอทก่อนให้ Agent อัปเดต"
        return "ยังไม่พบรุ่นใหม่กว่า"
    except (OSError, ValueError):
        return "ตรวจรุ่นไม่ได้ ให้ Agent ตรวจสิทธิ์เข้าถึง GitHub"


def control(s, clock, starting=False, stopping=False):
    if stopping:
        return "", "กำลังหยุด…"
    if s.mode in ("running", "clock-paused"):
        return "Stop", "หยุดทำงาน"
    if starting or s.mode in ("starting", "confirming"):
        return "Stop", "ยกเลิกการเริ่ม"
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


def run_control(action, snapshot):
    if action not in ("Start", "Stop"):
        raise ValueError("invalid command")
    env = os.environ.copy()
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
    return f"{prefix}เปิดอยู่ {positions} ไม้     รอราคา {orders} ไม้"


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
        result = event.result
        if (result == OBSERVATIONS["CANCEL"] and s.mode == "running" and counts(s)
                and not s.terminal.issue and s.details["book_time"] >= event.received
                and s.details["orders"] == 0):
            # An empty book cannot prove why a pending order disappeared.
            result = "แจ้งยกเลิก • ไม่มีไม้รอราคา"
        return datetime.fromtimestamp(event.received).strftime("%H:%M:%S") + "   " + event.label + "\n" + result
    if s.mode == "running":
        return "ยังไม่มีสัญญาณใหม่ในรอบนี้"
    return ""


def help_text(s, clock, tunnel):
    # Allowlisted labels only. Never copy account digits, paths, signal IDs or raw exceptions.
    mode = summary(s, clock)[0]
    kind = ("เงินจริง" if s.terminal.real else "ทดลอง") if s.terminal.identity else "ยังตรวจไม่ได้"
    return (f"ช่วยตรวจ NONG ZUUS. รุ่น {VERSION} บนเครื่องนี้ตามคู่มือโปรเจกต์แบบอ่านอย่างเดียว "
            "ห้ามเปิดบอทหรือส่งออเดอร์\n"
            f"บอท {mode}\nบัญชี {kind}\nMT5 {s.terminal.issue or 'พบหน้าต่าง'}\n"
            f"ระบบรับสัญญาณ {connection(s, tunnel)}\n"
            f"เวลา {clock[1] if clock else 'กำลังตรวจ'}")
