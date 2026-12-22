"""Local calendar reports for the active account. No MT5 connection or dispatch."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import sqlite3

from activity import read_events
from panel_state import entry_result

THAI = timezone(timedelta(hours=7))
SCOPE = "เวลาไทย • เฉพาะสัญญาณบอท ไม่รวม TEST การซ้อม และการจัดการไม้"
UNAVAILABLE = "อ่านสรุปไม่ได้ กรุณาตรวจบัญชีและประวัติใน MT5"


def classify(event):
    """A placement, chart notification or uncertain submit is not a confirmed fill."""
    if event.status == "filled" or event.outcome == "filled":
        return "entered", "เข้าไม้แล้ว"
    if event.outcome in ("expired", "canceled", "failed"):
        return "missed", {"expired": "Pending หมดอายุ", "canceled": "Pending ถูกยกเลิก",
                          "failed": "โบรกเกอร์ปฏิเสธ Pending"}[event.outcome]
    result = entry_result(event)
    if event.status in ("skipped", "rejected") or (
            event.stage == "SIGNAL" and event.status in ("", "recorded")):
        return "missed", result.removeprefix("ไม่เข้าไม้ • ") or "ไม่มีสาเหตุในบันทึก"
    return "waiting", result or "ตรวจใน MT5"


def report(path, identity, period, offset=0, *, now=None):
    """Navigate whole days or Monday–Sunday weeks, including periods without activity."""
    if not identity or period not in ("day", "week") or type(offset) is not int or not 0 <= offset <= 5200:
        return None
    current = datetime.fromtimestamp(now, THAI) if now is not None else datetime.now(THAI)
    midnight = current.replace(hour=0, minute=0, second=0, microsecond=0)
    days = 7 if period == "week" else 1
    start = midnight - timedelta(days=offset * days + (midnight.weekday() if days == 7 else 0))
    end = start + timedelta(days=days)
    title = start.strftime("%d/%m/%Y")
    if days == 7:
        title += " – " + (end - timedelta(days=1)).strftime("%d/%m/%Y")
    try:
        events = read_events(path, identity, window=(start.timestamp(), min(end.timestamp(), current.timestamp()+0.000001)))
        counts, reasons = Counter(), Counter()
        rows = []
        for event in events:
            kind, reason = classify(event)
            counts[kind] += 1
            if kind == "missed":
                reasons[reason] += 1
            stamp = datetime.fromtimestamp(event.received, THAI).strftime("%d/%m  %H:%M:%S")
            line = "ไม่เข้าไม้ • " + reason if kind == "missed" else reason
            rows.append("\n".join(filter(None, ("  ".join((stamp, event.label)),
                        " • ".join(filter(None, (line, event.points))),
                        event.prices if event.stage == "PREP" else ""))) + "\n")
    except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError, OverflowError):
        return None
    total = len(events)
    return dict(title=title, total=total, entered=counts["entered"], missed=counts["missed"],
                waiting=counts["waiting"], reasons=reasons.most_common(), rows=rows,
                updated=current.strftime("%d/%m %H:%M:%S"))


def lines(data):
    if data is None:
        return UNAVAILABLE, ""
    totals = (f"ทั้งหมด {data['total']}   •   เข้า {data['entered']}   •   ไม่เข้า {data['missed']}"
              f"   •   รอผล {data['waiting']}")
    text = []
    if data["reasons"]:
        text += ["สาเหตุที่ไม่เข้าไม้", *(f"  {n} ไม้   {reason}" for reason, n in data["reasons"]), ""]
    if data["waiting"]:
        text += ["รอผลรวม Pending ที่ยังไม่ยืนยันการจับคู่และรายการที่ต้องตรวจใน MT5", ""]
    text += [SCOPE, "อัปเดต " + data["updated"], ""]
    text += (data["rows"] or ["ยังไม่มีสัญญาณเข้าไม้ในช่วงนี้"])
    return totals, "\n".join(text).rstrip()

def view(path, snapshot, period, offset):
    terminal = snapshot.terminal
    data = None if terminal.issue else report(path, terminal.identity, period, offset)
    totals, body = lines(data)
    return dict(title=data["title"] if data else "ยังไม่มีข้อมูล", totals=totals, body=body)
