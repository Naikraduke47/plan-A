"""Check new PlanB M3 pending orders against the pinned demo. Never submit orders."""
import argparse
import json
import time
from contextlib import closing
from datetime import datetime
from decimal import Decimal

import planb
from planb import BAR_SECONDS, THAI, expiry_utc
from demo_target import SERVER, SYMBOL, local_target
from mt5_screen import DemoTerminal, check_available, ensure, mt5, validate_volume
from receiver import STATE
from signals import Journal, number

LOT = Decimal("0.01")


def check_pending(broker, event, received):
    broker.account()
    ensure(broker.symbol == SYMBOL and local_target().server == SERVER and local_target().account_type == "demo",
           "requires the pinned Castle Market GOLD demo")
    request = pending_request(broker, event, received, LOT)
    broker.account()
    result = mt5.order_check(request)
    ensure(result is not None, "MT5 order_check unavailable")
    return ("checked" if result.retcode == 0 else "rejected",
            f"{event['side']} STOP {LOT} lot, retcode={result.retcode}, {result.comment}")


class StopTooClose(ValueError):
    """Only this preflight failure may qualify for a new demo quote."""


class StopCrossed(ValueError):
    """An observed crossing disqualifies the original pending order."""


def stop_gap(buy, entry, tick):
    return entry - Decimal(str(tick.ask)) if buy else Decimal(str(tick.bid)) - entry


def pending_request(broker, event, received, lots, *, trace=None, wait=6, guard=None, at_click=False):
    broker.account()
    ensure(event["symbol"] == "XAUUSD" and event["side"] in ("BUY", "SELL"), "unexpected instrument or side")
    if not at_click:  # The desktop book was just checked before recording 'submitting'.
        check_available(broker)
    entry, sl, tp = (number(event[k]) for k in ("entry", "sl", "tp"))
    buy = event["side"] == "BUY"

    def observe(tick):
        trace.observe(tick)
        if guard:
            guard()
        # Stop on any observed crossing, even if the next tick moves back.
        if stop_gap(buy, entry, tick) <= 0:
            trace.record(tick, mt5.symbol_info(broker.symbol))
            raise StopCrossed("stop entry crossed")

    if trace is None:
        tick = broker.quote(wait, require_new=True)
    else:
        # The form has already been checked against a fresh tick. At the button
        # read the latest quote again without waiting for another price change.
        tick = broker.quote(0 if at_click else wait, require_new=not at_click, observe=observe)
    now = time.time()
    expiry = expiry_utc(event["expires_thai"], received, now)
    info = mt5.symbol_info(broker.symbol)
    ensure(info and info.trade_mode == mt5.SYMBOL_TRADE_MODE_FULL, "symbol unavailable")
    validate_volume(info, lots)
    tick_size = Decimal(str(info.trade_tick_size))
    ensure(tick_size > 0 and all(p % tick_size == 0 for p in (entry, sl, tp)), "price off tick grid")
    distance = Decimal(str(info.point)) * info.trade_stops_level
    ensure(info.point > 0 and distance >= 0, "invalid broker quote")
    if trace is not None:
        trace.record(tick, info)
    gap = stop_gap(buy, entry, tick)
    if gap <= 0:
        raise StopCrossed("stop entry crossed")
    ensure((sl < entry < tp if buy else tp < entry < sl) and min(abs(entry-sl), abs(entry-tp)) >= distance,
           "invalid SL/TP distances")
    # MT5 broker wall time can differ from UTC. Use the offset of a newly observed tick.
    delta = tick.time - now
    offset = round(delta / 900) * 900
    ensure(-60 <= delta - offset <= 5 and abs(offset) <= 14 * 3600, "uncertain broker clock")
    if gap < distance:
        raise StopTooClose("stop entry too close")
    return dict(action=mt5.TRADE_ACTION_PENDING, symbol=broker.symbol, volume=float(lots),
                   type=mt5.ORDER_TYPE_BUY_STOP if buy else mt5.ORDER_TYPE_SELL_STOP,
                   price=float(entry), sl=float(sl), tp=float(tp), type_time=mt5.ORDER_TIME_SPECIFIED,
                   expiration=expiry + offset, type_filling=mt5.ORDER_FILLING_RETURN)


def sample_pending(broker, side):
    """Build an indicator event in XAUUSD. MT5 order fields use the pinned GOLD symbol."""
    tick = broker.quote(6, require_new=True)
    info = mt5.symbol_info(broker.symbol)
    step = Decimal(str(info.trade_tick_size))
    gap = max(Decimal(10), Decimal(str(info.point)) * (info.trade_stops_level + 100))
    gap = (gap / step).to_integral_value(rounding="ROUND_CEILING") * step
    sign = 1 if side == "BUY" else -1
    price = Decimal(str(tick.ask if sign == 1 else tick.bid)) + sign * gap
    now = time.time()
    expiry = (int(now) // BAR_SECONDS + 1) * BAR_SECONDS
    if expiry - now < 20:
        raise ValueError("too close to M3 expiry; retry after the next bar")
    event = dict(stage="PREP", symbol="XAUUSD", side=side, entry=str(price),
                 sl=str(price - sign * gap), tp=str(price + sign * gap),
                 expires_thai=datetime.fromtimestamp(expiry, THAI).strftime("%H:%M:%S"))
    return event, now


def self_check():
    broker = DemoTerminal()
    for side in ("BUY", "SELL"):
        event, now = sample_pending(broker, side)
        status, note = check_pending(broker, event, now)
        print(status, note, flush=True)
        ensure(status == "checked", "pending order preflight failed")


def watch():
    journal = Journal(STATE / "alerts.sqlite3")
    planb.initialize(journal)
    with closing(journal.connect()) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS planb_checks (
            receipt INTEGER PRIMARY KEY, checked REAL NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS planb_check_service (
            id INTEGER PRIMARY KEY CHECK(id=1), cursor INTEGER NOT NULL, heartbeat REAL NOT NULL)""")
        db.execute("""INSERT OR IGNORE INTO planb_check_service VALUES
            (1, (SELECT COALESCE(MAX(id),0) FROM planb_receipts), 0)""")
        while True:
            cursor = db.execute("SELECT cursor FROM planb_check_service WHERE id=1").fetchone()[0]
            rows = db.execute("SELECT * FROM planb_receipts WHERE id>? ORDER BY id LIMIT 50", (cursor,)).fetchall()
            for row in rows:
                event = json.loads(row["event_json"])
                status, note = "observed", event["stage"]
                if event["stage"] == "PREP":
                    try:
                        expiry_utc(event["expires_thai"], row["received_utc"], time.time())
                        status, note = check_pending(DemoTerminal(), event, row["received_utc"])
                    except (OSError, RuntimeError, ValueError) as exc:
                        status, note = "skipped", str(exc)
                db.execute("BEGIN IMMEDIATE")
                db.execute("INSERT OR IGNORE INTO planb_checks VALUES(?,?,?,?)",
                           (row["id"], time.time(), status, note))
                db.execute("UPDATE planb_check_service SET cursor=?,heartbeat=? WHERE id=1", (row["id"], time.time()))
                db.commit()
            db.execute("UPDATE planb_check_service SET heartbeat=? WHERE id=1", (time.time(),))
            time.sleep(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("self-check", "watch"))
    try:
        if parser.parse_args().mode == "watch":
            watch()
        else:
            self_check()
    finally:
        mt5.shutdown()
