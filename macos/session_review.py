"""Owner acknowledgement of one stopped Mac session. Never dispatch or retry orders."""
from contextlib import closing
from dataclasses import replace
import hashlib
import json
import sqlite3
import time

from activity import reason_text
from bot_status import inspect_state
from mt5_worker import worker_lock
from signals import Journal, Signal


CHANGED = "สถานะรอบก่อนหรือบัญชีเปลี่ยน กรุณาตรวจ Trade และ History อีกครั้ง"
UNCONFIRMED = "MT5 ยังยืนยันผลไม่ได้ • ตรวจ Trade และ History ในบัญชีเดิม ห้ามส่งซ้ำ"


def _review(db, state, s):
    """Describe only a matching session. Keep journal data and broker identifiers off the UI."""
    def blocked(message):
        return dict(token="", reason="", blocked=message), (), ()

    stop = state / "mt5-worker.stop"
    if s.mode != "review" or not s.stop_set or not stop.is_file() or s.health != "offline":
        return blocked("กรุณาหยุดบอทและปิดตัวรับสัญญาณก่อนตรวจประวัติ")
    identity = s.terminal.identity
    if s.terminal.issue or not identity:
        return blocked(s.terminal.issue or "ตรวจสอบบัญชี MT5 ก่อน")
    if s.details.get("management_review"):
        return blocked("กรุณาตรวจผลจัดการไม้ใน MT5 ก่อน")
    row = db.execute("SELECT state,heartbeat,details FROM desktop_session WHERE session=?",
                     (s.session,)).fetchone()
    if not row:
        return blocked(CHANGED)
    status, heartbeat, raw = row
    expired = Journal.heartbeat_expired(status, heartbeat)
    if status != "review" and not expired:
        return blocked(CHANGED)
    details = json.loads(raw)
    # An exception before run_desktop selects its account has no account key.
    # Never treat a missing key on a previously active session as a match.
    early = ("account_key" not in details and status in ("starting", "review")
             and all(details.get(k) == "" for k in ("account", "server", "account_type"))
             and not db.execute("SELECT 1 FROM desktop_events WHERE session=? LIMIT 1", (s.session,)).fetchone())
    if not early and details.get("account_key") != identity:
        return blocked("กรุณาเปิดบัญชีของรอบก่อนใน MT5 แล้วตรวจสอบบัญชีอีกครั้ง")

    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "management" in tables and db.execute("""SELECT 1 FROM management
            WHERE (account_key=? OR ?) AND status IN ('submitting','uncertain') LIMIT 1""",
            (identity, early)).fetchone():
        return blocked("ตรวจผลจัดการไม้ในบัญชีเดิมก่อน")
    # Both submission types are reconciled across the journal on the next start.
    market = db.execute("""SELECT s.id,s.payload,b.account_key,b.lots,s.status FROM signals s
        LEFT JOIN desktop_submissions b ON b.signal_id=s.id
        WHERE s.status IN ('submitting','uncertain') ORDER BY s.id""").fetchall()
    pending = db.execute("""SELECT tag,request,account_key FROM desktop_pending
        WHERE status='submitting' ORDER BY tag""").fetchall() if "desktop_pending" in tables else []
    if any(early or item[2] != identity for item in market + pending):
        return blocked("มีผลคำสั่งที่ยังยืนยันบัญชีไม่ได้ • ตรวจประวัติในบัญชีเดิม ห้ามส่งซ้ำ")

    reason = ("ขาดการติดต่อกับตัวส่งคำสั่ง" if expired else
              "รอบก่อนหยุดก่อนยืนยันบัญชี" if early else reason_text(details.get("reason")))
    if market or pending:
        reason = "มีคำสั่งที่ยังไม่ทราบผล • ระบบจะตรวจประวัติ MT5 ซ้ำโดยไม่ส่งคำสั่ง"
    stamp = stop.stat().st_mtime_ns
    key = (s.session, identity, s.stop_token, stamp, row, market, pending)
    token = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    return dict(token=token, reason=reason, blocked=""), market, pending


def describe(state, s):
    if s.mode != "review":
        return None
    path = state / "alerts.sqlite3"
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            return _review(db, state, s)[0]
    except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError):
        return dict(token="", reason="", blocked="อ่านบันทึกรอบก่อนไม่ได้ • ตรวจประวัติใน MT5 ก่อน")


def _check_receipts(identity, market, pending):
    """Use the same broker reads as worker startup. Owner consent alone is not a fill."""
    from demo_target import use_desktop_target
    from mt5_screen import DemoTerminal, mt5
    from planb_pending import matching_order

    try:
        if use_desktop_target(for_session=True).identity != identity:
            raise ValueError(CHANGED)
        broker = DemoTerminal()
        fills, tickets = [], []
        for key, payload, _, lots, status in market:
            signal = replace(Signal(**json.loads(payload)), lots=lots)
            evidence = broker.confirm(signal) if signal.signal_id == key else None
            if not evidence:
                raise ValueError(UNCONFIRMED)
            fills.append((evidence[:500], time.time(), key, status, identity))
        for tag, request, _ in pending:
            ticket = matching_order(broker, tag, json.loads(request))
            if not ticket:
                raise ValueError(UNCONFIRMED)
            tickets.append((str(ticket), tag, identity))
        broker.account()
        return fills, tickets
    finally:
        mt5.shutdown()


def acknowledge(state, identity, token):
    """Consume the exact review shown to the owner, under the same lock as the worker."""
    if not identity or not token:
        raise ValueError(CHANGED)

    def recheck(db):
        current = inspect_state(state)
        review, market, pending = _review(db, state, current)
        if identity != current.terminal.identity or review["token"] != token:
            raise ValueError(review["blocked"] or CHANGED)
        return current, market, pending

    path = state / "alerts.sqlite3"
    with worker_lock(state), closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=1)) as db:
        _, market, pending = recheck(db)
        fills, tickets = _check_receipts(identity, market, pending) if market or pending else ([], [])
        # Do not hold a write transaction during MT5 calls. The second check covers
        # the exact session, account, stop marker and outstanding receipts.
        db.execute("BEGIN IMMEDIATE")
        current, _, _ = recheck(db)
        for fill in fills:
            if db.execute("""UPDATE signals SET status='filled',note=?,updated=?
                    WHERE id=? AND status=? AND id IN
                    (SELECT signal_id FROM desktop_submissions WHERE account_key=?)""", fill).rowcount != 1:
                raise ValueError(CHANGED)
        for ticket in tickets:
            if db.execute("""UPDATE desktop_pending SET status='placed',note=?
                    WHERE tag=? AND account_key=? AND status='submitting'""", ticket).rowcount != 1:
                raise ValueError(CHANGED)
        if current.details.get("account_key") == identity:
            Journal.end_watches(db, identity, time.time(), "worker stopped")
        if db.execute("""UPDATE desktop_session SET state='stopped',
                details=json_set(details,'$.owner_reviewed_at',?) WHERE session=?""",
                (time.time(), current.session)).rowcount != 1:
            raise ValueError(CHANGED)
        db.commit()
    return "บันทึกการตรวจรอบก่อนแล้ว • บอทยังหยุดอยู่"
