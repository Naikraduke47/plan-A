"""Account-scoped display data. Only the already-connected worker queries the broker."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import json
import re
import sqlite3
import time


def reason_text(note):
    note = (note or "").lower()
    for key, text in (
        ("entry reference is required", "Alert ไม่มีราคา Entry จึงเทียบราคาไม่ได้"),
        ("invalid quote", "ราคา MT5 หรือราคา Entry ไม่ถูกต้อง"),
        ("guided verification stopped", "ตรวจความพร้อมก่อนเปิดฟอร์มไม่ผ่าน"),
        ("alert differs from the approved", "ราคา ฝั่ง หรือล็อตไม่ตรงกับข้อความที่อนุมัติ"),
        ("signal predates this round", "สัญญาณมาจากรอบก่อน"),
        ("sl/tp outside broker rules", "SL/TP ไม่ผ่านเงื่อนไขระยะราคาของโบรกเกอร์"),
        ("new order control", "ปุ่มเปิดออเดอร์ใน MT5 ไม่พร้อม"),
        ("wrong symbol or side", "ตรวจสัญลักษณ์และฝั่ง BUY/SELL ใน Alert"),
        ("stale management alert", "เวลาสัญญาณไม่ตรงรอบหรือแท่ง M3"),
        ("heartbeat expired", "ขาดการติดต่อกับตัวส่งคำสั่ง"),
        ("unconfirmed submission", "MT5 ยังไม่ยืนยันการส่งคำสั่ง"),
        ("connection unavailable", "เชื่อมต่อ MT5 ไม่ได้"),
        ("terminal busy", "MT5 มีหน้าต่างอื่นเปิดค้างอยู่"),
        ("wrong terminal", "ตรวจโปรแกรม MT5 และสิทธิ์ซื้อขายของบัญชี"),
        ("wrong account", "บัญชีหรือเซิร์ฟเวอร์ MT5 ไม่ตรง"),
        ("account changed", "บัญชีหรือกราฟ MT5 เปลี่ยน"),
        ("new order did not open", "เปิดฟอร์ม New Order ใน MT5 ไม่ได้"),
        ("ชื่อหรือรหัสปุ่ม mt5", "ชื่อปุ่ม MT5 ไม่ตรงกับคำสั่งที่เลือก ตรวจภาษาและรุ่น MT5 แล้วซ้อมบนเดโมก่อน"),
        ("ระบุเวลาหมดอายุ", "ตรวจตัวเลือกเวลาหมดอายุของคำสั่งรอราคาใน MT5"),
        ("order dialog", "หน้าต่างคำสั่ง MT5 ไม่ตรงที่คาดไว้"),
        ("chart window", "ตรวจบัญชีและกราฟ GOLD ใน MT5"),
        ("readback", "ค่าที่อ่านกลับจากฟอร์ม MT5 ไม่ตรง"),
        ("pending conditions changed", "เงื่อนไข Pending เปลี่ยนก่อนส่ง"),
        ("protective prices", "ราคา SL/TP ไม่ตรงขั้นราคาของโบรกเกอร์"),
        ("tp on wrong side", "ตำแหน่ง TP ไม่สัมพันธ์กับราคาเข้า"),
        ("invalid broker quote", "อ่านราคา Bid/Ask จาก MT5 ไม่ได้"),
        ("service mode changed", "โหมดรับสัญญาณเปลี่ยนก่อนส่ง"),
        ("old worker session", "สัญญาณจากรอบก่อน"),
        ("before session", "สัญญาณเกิดก่อนเริ่มบอทรอบนี้"),
        ("clock paused", "บอทพักส่งคำสั่งเพื่อตรวจเวลา"),
        ("capture only", "ตัวรับบันทึกอย่างเดียว"),
        ("bar before start", "บอทเริ่มกลางแท่ง รอสัญญาณแท่งถัดไป"),
        ("duplicate PREP mixed reference", "Pending ตรงกันแต่มี Ref-ID เพียงข้อความเดียว • ตรวจ Alert"),
        ("duplicate PREP", "รับสัญญาณ Pending ซ้ำ"),
        ("duplicate management reference", "รหัสอ้างอิงซ้ำกับสัญญาณเดิม"),
        ("expiry does not match", "เวลาหมดอายุไม่ตรงแท่ง M3"),
        ("late PREP", "สัญญาณ Pending หมดเวลา"),
        ("beyond limit", "ราคาเกินระยะที่กำหนด"),
        ("signal_expired", "สัญญาณหมดอายุ"),
        ("signal_in_future", "เวลาของสัญญาณอยู่ในอนาคต"),
        ("bot slot occupied", "มีไม้ของบอทอยู่แล้ว รวมคำสั่งรอราคา"),
        ("unknown GOLD owner", "ไม่ทราบเจ้าของไม้ GOLD"),
        ("unverified bot", "ยืนยันเลขคำสั่งบอทไม่ได้"),
        ("GOLD query failed", "อ่านรายการ GOLD ไม่ได้"),
        ("management API unavailable", "MT5 ไม่อนุญาตให้จัดการผ่าน API ตรวจไม้ใน MT5 เอง"),
        ("breakeven price", "ราคา SL ไม่ตรงราคาเปิดจริงหรือไม่ปลอดภัย"),
        ("wrong management reference", "ตรวจ Ref-ID และ Sent-At ให้ตรงไม้บอท"),
        ("management", "ยืนยันสัญญาณจัดการไม้ไม่ได้"),
        ("existing GOLD", "มีไม้เดิมหรืออ่านรายการไม่ได้"),
        ("clock", "ต้องตรวจเวลาเครื่อง"),
        ("worker stopped", "ผู้ใช้หยุดบอท"),
        ("no recent quote", "ยังไม่มีราคาใหม่"),
        ("margin", "ตรวจเงินประกันใน MT5"),
        ("volume", "ตรวจขนาดล็อต"),
        ("lot", "ตรวจขนาดล็อต"),
        ("SL/TP", "ตรวจราคา SL และ TP"),
        ("account", "ตรวจบัญชีใน MT5"),
        ("disconnected", "MT5 ขาดการเชื่อมต่อ"),
        ("restart", "ระบบเริ่มใหม่"),
        ("pending preflight", "โบรกเกอร์ไม่รับเงื่อนไข"),
        ("tradable", "ยังซื้อขายไม่ได้"),
    ):
        if key.lower() in note:
            return text
    return "ตรวจเงื่อนไขใน MT5"


# Only render the bounded numeric fields written by EntryPrice.check. Never expose a
# raw exception, an account number, a tag or the Webhook URL through the status panel.
_NUMBER = r"([0-9]{1,12}(?:\.[0-9]{1,12})?)"
_CHECK = re.compile(rf"(?:^| )quote={_NUMBER} adverse_points={_NUMBER} limit={_NUMBER} "
                    rf"spread_points={_NUMBER} entry={_NUMBER}(?: |$)")


def price_details(note, side):
    match = _CHECK.search(note)
    if not match or side not in ("BUY", "SELL"):
        return "", ""
    quote, adverse, limit, spread, entry = map(Decimal, match.groups())
    def number(value):
        return format(value.normalize(), "f")
    excess = adverse - limit
    brief = f"เสียเปรียบ {number(adverse)}/{number(limit)} จุด"
    if excess > 0:
        brief += f" • เกิน {number(excess)} จุด"
    field = "Ask" if side == "BUY" else "Bid"
    detail = f"Entry {number(entry)} • {field} {number(quote)} • สเปรด {number(spread)} จุด"
    return brief, detail


OBSERVATIONS = {
    "CANCEL": "แจ้งยกเลิก • ตรวจและยกเลิกใน MT5 เอง",
    "BREAKEVEN": "แจ้งเลื่อน SL • ตรวจและแก้ใน MT5 เอง",
    "FILLED": "แจ้งเข้าไม้จากกราฟ • ตรวจใน MT5",
    "STOP_LOSS_HIT": "กราฟถึง SL • ตรวจใน MT5",
    "TAKE_PROFIT_HIT": "กราฟถึง TP • ตรวจใน MT5",
    "SAME_BAR": "หลายเหตุการณ์ในแท่งเดียว • ตรวจใน MT5",
    "PREP": "รับสัญญาณรอราคา • ยังไม่ยืนยันการวาง",
    "SIGNAL": "บันทึกสัญญาณเท่านั้น",
}
OUTCOMES = {
    "owner_reviewed": "เจ้าของตรวจแล้ว • ระบบยังไม่ยืนยันผลจาก MT5",
    "protected": "เลื่อน SL แล้ว ตรวจยืนยันใน MT5 แล้ว",
    "filled": "เคยจับคู่แล้ว", "placed": "เคยวางไม้แล้ว", "canceled": "ยกเลิกแล้ว",
    "queued": "รอดำเนินการ", "preparing": "กำลังตรวจเงื่อนไข", "submitting": "กำลังรอยืนยันผล",
    "uncertain": "ยังไม่ทราบผล • ตรวจประวัติใน MT5", "recorded": "บันทึกอย่างเดียว",
    "reviewed": "ตรวจสอบแล้ว", "open": "เปิดอยู่", "closed": "ปิดแล้ว",
    "waiting": "กำลังรอราคา", "expired": "หมดอายุแล้ว", "partial": "จับคู่บางส่วน",
    "failed": "โบรกเกอร์ปฏิเสธ", "unverified": "ตรวจสถานะใน MT5",
}


@dataclass(frozen=True)
class Event:
    key: int
    session: str
    received: float
    label: str
    result: str
    ticket: int = 0
    position: int = 0
    stage: str = ""
    status: str = ""
    points: str = ""
    prices: str = ""
    outcome: str = ""

    def line(self):
        return datetime.fromtimestamp(self.received).strftime("%d/%m %H:%M:%S") + "   " + self.label


def read_events(path, account_key, *, orders_only=False, entry_only=False, window=None, pending_cursor=None):
    if not account_key or not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=0.3)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "desktop_events" not in tables:
            return []
        receipts = ("planb_receipts" if "planb_receipts" in tables else
                    "(SELECT NULL id,NULL event_json)")
        pending = ("desktop_pending" if "desktop_pending" in tables else
                   "(SELECT NULL receipt,NULL account_key,NULL status,NULL note)")
        management = ("management" if "management" in tables else
                      "(SELECT NULL receipt,NULL account_key,NULL status,NULL note)")
        outcomes = ("entry_outcomes" if "entry_outcomes" in tables else
                    "(SELECT NULL event_id,NULL account_key,NULL outcome)")
        query = f"""SELECT e.id,e.session,e.received,coalesce(s.payload,r.event_json),
                   coalesce(s.status,p.status,m.status),coalesce(s.note,p.note,m.note,''),o.outcome
                   FROM desktop_events e LEFT JOIN signals s ON s.id=e.signal_id
                   LEFT JOIN {receipts} r ON r.id=e.receipt
                   LEFT JOIN {pending} p ON p.receipt=r.id AND p.account_key=e.account_key
                   LEFT JOIN {management} m ON m.receipt=r.id AND m.account_key=e.account_key
                   LEFT JOIN {outcomes} o ON o.event_id=e.id AND o.account_key=e.account_key
                   WHERE e.account_key=?"""
        params = (account_key,)
        if orders_only:
            query += " AND (s.status='filled' OR p.status='placed') ORDER BY e.id DESC LIMIT 1"
        elif pending_cursor is not None:
            # Rotate through older tickets, one per book refresh, even if a
            # newer Market order has become the most recent success.
            cursor, latest = pending_cursor
            query += """ AND p.status='placed' AND o.event_id IS NULL AND e.id<>?
                         ORDER BY (e.id<?) DESC, e.id DESC LIMIT 1"""
            params += (latest, cursor)
        elif window is not None:
            query += """ AND e.received>=? AND e.received<?
                         AND (s.id IS NOT NULL OR json_extract(r.event_json,'$.stage') IN ('SIGNAL','PREP'))
                         ORDER BY e.received DESC,e.id DESC"""
            params += window
        elif entry_only:
            # Management and chart notifications must not displace the last entry attempt.
            query += """ AND (s.id IS NOT NULL OR json_extract(r.event_json,'$.stage') IN ('SIGNAL','PREP'))
                         ORDER BY e.id DESC LIMIT 1"""
        else:
            query += " ORDER BY e.id DESC LIMIT 25"
        rows = db.execute(query, params).fetchall()
    events = []
    for key, session, received, payload, status, note, outcome in rows:
        data = json.loads(payload or "{}")
        stage = data.get("stage", "SIGNAL")
        side = data.get("side")
        label = side if side in ("BUY", "SELL") else "สัญญาณ"
        if stage == "PREP":
            label += " STOP"
        if stage in ("CANCEL", "BREAKEVEN"):
            label = stage
        version = data.get("version")
        market = re.match(r"market@(v[23])@", str(data.get("signal_id", "")))
        if market:
            version = market[1]
        if version in ("v2", "v3"):
            label = f"V.{version[1]}  {label}"
        lots = str(data.get("lots", ""))
        if re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,8})?", lots):
            label += "  " + lots + " ล็อต"
        if market and "@local@" in data["signal_id"]:
            label += " • ใช้เวลารับ"
        result = OUTCOMES.get(status, OBSERVATIONS.get(stage, "ตรวจใน MT5"))
        if status in ("skipped", "rejected"):
            result = "ข้าม • " + reason_text(note)
        elif status == "recorded" and note:
            result = "ไม่ได้ส่ง • " + reason_text(note)
        elif stage == "SIGNAL" and status is None:
            result = ("บันทึกเท่านั้น • ตรวจ Signal-ID และ Sent-At" if version else
                      "บันทึกเท่านั้น • ตรวจชื่อรุ่นหรือใช้ Webhook แยกรุ่น")
        points, prices = ("", "")
        if stage == "SIGNAL" and status in ("filled","skipped","submitting","uncertain"):
            points, prices = price_details(note, side)
            if status == "filled" and not data.get("entry"):
                points = "ไม่มี Entry • ไม่ได้ตรวจเพดานราคา"
        ticket = position = 0
        if status == "placed" and re.fullmatch(r"[0-9]{1,20}", note):
            ticket = int(note)
        if status == "filled":
            match = re.match(r"order=(\d+) deal=\d+ position=(\d+)\b", note)
            if match:
                ticket, position = map(int, match.groups())
        events.append(Event(key, session, received, label, result, ticket, position,
                            stage, status or "", points, prices, outcome or ""))
    return events


def reconcile(api, event, positions, pending):
    """Derive a status only from the broker ticket/position, never from a chart message."""
    if not event.ticket:
        return "unverified"
    position = event.position
    if not position:
        if any(o.ticket == event.ticket and o.symbol == "GOLD" for o in pending):
            return "waiting"
        orders = api.history_orders_get(ticket=event.ticket)
        if not orders or len(orders) != 1:
            return "unverified"
        order = orders[0]
        if order.ticket != event.ticket or order.symbol != "GOLD":
            return "unverified"
        if order.state != api.ORDER_STATE_FILLED:
            if (order.state in (api.ORDER_STATE_EXPIRED, api.ORDER_STATE_CANCELED)
                    and getattr(order,"volume_current",None) is not None
                    and getattr(order,"volume_initial",None) is not None
                    and order.volume_current < order.volume_initial):
                return "partial"
            return {api.ORDER_STATE_EXPIRED: "expired", api.ORDER_STATE_CANCELED: "canceled",
                    api.ORDER_STATE_REJECTED: "failed", api.ORDER_STATE_PARTIAL: "partial"}.get(
                        order.state, "unverified")
        position = order.position_id
    if not position or positions is None:
        return "unverified"
    if any(p.identifier == position and p.symbol == "GOLD" for p in positions):
        return "open"
    deals = api.history_deals_get(position=position)
    if not deals or any(d.position_id != position or d.symbol != "GOLD" for d in deals):
        return "unverified"
    entered = sum(Decimal(str(d.volume)) for d in deals if d.entry == api.DEAL_ENTRY_IN)
    exited = sum(Decimal(str(d.volume)) for d in deals if d.entry in (api.DEAL_ENTRY_OUT, api.DEAL_ENTRY_OUT_BY))
    return "closed" if entered and entered == exited else "unverified"


def remember_pending(path, account, event, state):
    """Persist only final entry evidence already matched to an MT5 ticket by reconcile."""
    if event.status != "placed" or not event.ticket or event.outcome:
        return
    outcome = "filled" if state in ("open", "closed") else state
    if outcome not in ("filled", "expired", "canceled", "failed"):
        return
    try:
        # Diagnostics must never wait on a writer or alter the order journal.
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=rw", uri=True, timeout=0)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS entry_outcomes (
                    event_id INTEGER PRIMARY KEY, account_key TEXT NOT NULL, outcome TEXT NOT NULL)""")
            db.execute("INSERT OR IGNORE INTO entry_outcomes VALUES(?,?,?)", (event.key, account, outcome))
    except (OSError, sqlite3.Error):
        pass


def check_previous_pending(api, broker, path, details, latest, positions, pending):
    account = details["account_key"]
    cursor = details.get("pending_cursor", latest)
    older = read_events(path, account, pending_cursor=(cursor, latest))
    if not older:
        return
    event = older[0]
    details["pending_cursor"] = event.key
    broker.account()
    outcome = reconcile(api, event, positions, pending)
    broker.account()
    remember_pending(path, account, event, outcome)


def update_book(api, broker, path, details):
    # Read between dispatches only. A failed diagnostic must not alter an order decision.
    details.update(positions=None, orders=None, book_time=None, latest=None, ownership=None)
    try:
        broker.account()
        positions = api.positions_get(symbol=broker.symbol)
        pending = api.orders_get(symbol=broker.symbol)
        if positions is None or pending is None:
            return
        broker.account()
        details.update(positions=len(positions), orders=len(pending), book_time=time.time())
        book = vars(broker).get("desktop_book")
        if book is not None:
            try:
                details["ownership"] = book.counts(pending, positions)
            except ValueError:
                details["ownership"] = "unknown"
        events = read_events(path, details["account_key"], orders_only=True)
        if events:
            last = events[0]
            state = reconcile(api, last, positions, pending)
            broker.account()
            details["latest"] = [last.key, state]
            remember_pending(path, details["account_key"], last, state)
            try:
                check_previous_pending(api, broker, path, details, last.key, positions, pending)
            except Exception:
                # A slow/missing older history record cannot invalidate a newer confirmation.
                pass
    except Exception:
        # Do not publish exception text (can contain private terminal data).
        details["latest"] = None
