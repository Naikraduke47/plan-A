"""One exact TradingView PREP on Castle demo, then verify CANCEL and a supervised MT5 deletion."""
import argparse
from contextlib import closing
from datetime import datetime
from decimal import Decimal
import json
import os
import time
from urllib.request import build_opener, ProxyHandler

import mt5_labels as ui
from demo_target import use_desktop_target, SERVER, SYMBOL
from mt5_screen import checked_button, DemoTerminal, Desktop, OrderForm, mt5, ensure, win32gui, win32con
from mt5_worker import worker_lock
from planb import BAR_SECONDS, THAI, parse_message
from planb_actions import Trade, decide
from planb_pending import PendingFeed, matching_order
from receiver import STATE, PORT
from signals import Journal
from trading_clock import TradingClock


def messages(side, tick, expiry):
    ensure(side in ("BUY", "SELL"), "bad side")
    buy = side == "BUY"
    sign = 1 if buy else -1
    price = Decimal(str(tick.ask if buy else tick.bid)) + sign * 22
    stop = side.title() + " Stop"
    clock = datetime.fromtimestamp(expiry, THAI).strftime("%H:%M:%S")
    prep = (f"PREP ({'LONG' if buy else 'SHORT'}): XAUUSD\n"
            f"ตั้ง {stop} (ราคา {'Ask' if buy else 'Bid'}): {price:.2f}\n"
            f"SL: {price-sign*6:.2f}\nTP: {price+sign*6:.2f}\nLot Size: {'0.01' if buy else '0.02'}\n"
            f"หมดอายุ: {clock} (เวลาไทย) — ไม่เบรกให้ยกเลิก")
    cancel = f"CANCEL {stop}: XAUUSD\nราคา {price:.2f} ไม่ถูกเบรก → ยกเลิกออเดอร์"
    return prep, cancel


def receipt(db, cursor, expected, start, end, stopped):
    while time.time() < end and not stopped():
        for row in db.execute("SELECT * FROM planb_receipts WHERE id>? ORDER BY id LIMIT 32", (cursor,)):
            cursor = row["id"]
            if (start <= row["received_utc"] < end and json.loads(row["event_json"]) == expected
                    and -5 <= time.time() - row["received_utc"] < 60):
                return row
        time.sleep(.15)
    raise ValueError("No matching fresh receipt before deadline. Check MT5.")


def delete_selected(broker, ticket, tag, req, expiry, stopped):
    """Operator opens the ticket. Only the matched, still-active demo order can be deleted."""
    form = OrderForm()
    side = "buy" if req["type"] == mt5.ORDER_TYPE_BUY_STOP else "sell"
    suffix = f"#{ticket} {side} stop {req['volume']:.2f} GOLD at {req['price']:.2f}"
    while time.time() < expiry - 3 and not stopped():
        dialogs = form.dialogs()
        if not dialogs:
            time.sleep(.2)
            continue
        ensure(len(dialogs) == 1, "multiple dialogs")
        dialog = dialogs[0]
        title = win32gui.GetWindowText(dialog)
        ensure(ui.order_caption(title, suffix) or ui.order_caption(title, suffix.replace(" at ", " ที่ ")),
               "wrong ticket dialog")
        control, caption = checked_button(Desktop(backend="uia").window(handle=dialog), dialog, 10400)
        button = control.handle
        ensure(matching_order(broker, tag, req) == ticket, "pending tag mismatch")
        orders = mt5.orders_get()
        ensure(orders and len(orders) == 1 and orders[0].ticket == ticket and orders[0].comment == tag
               and orders[0].state == mt5.ORDER_STATE_PLACED and mt5.positions_get() == (), "no longer pending")
        ensure(broker.account().trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO and not stopped()
               and time.time() < expiry - 2 and form.correct_title(form.main)
               and win32gui.GetWindow(dialog, win32con.GW_OWNER) == form.main
               and win32gui.GetWindowText(dialog) == title and win32gui.IsChild(dialog, button)
               and win32gui.GetDlgCtrlID(button) == 10400 and win32gui.IsWindowVisible(button) and win32gui.IsWindowEnabled(button)
               and win32gui.GetWindowText(button) == caption, "delete unavailable")
        win32gui.SendMessageTimeout(button, win32con.BM_CLICK, 0, 0, win32con.SMTO_ABORTIFHUNG, 1500)
        print("Delete clicked once", ticket, flush=True)
        return
    raise ValueError("Delete timed out or stopped")


def verify_cancel(broker, db, item, ticket, req, expiry):
    while time.time() < expiry + 10:
        broker.account()
        history = mt5.history_orders_get(ticket=ticket)
        if history and len(history) == 1:
            order = history[0]
            ensure(order.ticket == ticket and order.comment == item["tag"] and
                   matching_order(broker, item["tag"], req) == ticket, "history mismatch")
            ensure(order.state == mt5.ORDER_STATE_CANCELED and order.time_done < req["expiration"],
                   f"NOT canceled before expiry, state={order.state}")
            if mt5.orders_get() == mt5.positions_get() == ():
                db.execute("UPDATE desktop_pending SET status='canceled' WHERE tag=? AND status='placed'",
                           (item["tag"],))
                print("CANCELED", ticket, "no positions or orders")
                return
        time.sleep(.4)
    raise ValueError("Review MT5 history and open orders")


def stopped_session(state):
    session = state / "desktop-session.txt"
    if not session.exists():
        return True
    sid = session.read_text().strip()
    return bool(sid) and Journal.desktop_status(state / "alerts.sqlite3", sid)["state"] == "stopped"


def run(side):
    target = use_desktop_target()
    ensure((target.server, target.symbol, target.account_type) == (SERVER, SYMBOL, "demo"), "demo only")
    with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{PORT}/healthz", timeout=3) as response:
        health = json.load(response)
    ensure((health.get("service"), health.get("result"), health.get("mode")) ==
           ("mt5-demo-receiver", "online", "record-only"), "need record-only")
    clock = TradingClock()
    clock.verify()
    broker = DemoTerminal()
    ensure(broker.account().trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO, "demo only")
    if os.environ.get("NONG_ZUUS_MAC") == "1":
        from demo_trade import ready
        ready(broker)
    ensure(mt5.positions_get() == mt5.orders_get() == (), "account must be flat")
    stop = STATE / "mt5-worker.stop"
    ensure(stop.exists() and stopped_session(STATE), "stop bot first")
    stamp = stop.stat().st_mtime_ns

    def stopped():
        clock.check(refresh=True)
        return (not stop.exists() or stop.stat().st_mtime_ns != stamp
                or not stopped_session(STATE) or use_desktop_target() != target)

    journal = Journal(STATE / "alerts.sqlite3")
    opened = time.time()
    bar = (int(opened) // BAR_SECONDS + 1) * BAR_SECONDS
    expiry = bar + BAR_SECONDS
    feed = PendingFeed(journal, broker, opened)
    tick = broker.quote(6, require_new=True)
    prep, cancel = messages(side, tick, expiry)
    event = parse_message(prep)
    print("GOLD", tick.bid, tick.ask, "submit PREP from", datetime.fromtimestamp(bar, THAI), flush=True)
    print(prep, flush=True)
    with closing(journal.connect()) as db:
        ensure(not db.execute("SELECT 1 FROM signals WHERE status IN "
                              "('queued','preparing','submitting','uncertain')").fetchone(), "review journal")
        row = receipt(db, feed.cursor, event, bar, expiry-50, stopped)
        feed.prepare(db, row, event, stopped)
        item = db.execute("SELECT * FROM desktop_pending WHERE receipt=?", (row["id"],)).fetchone()
        ensure(item and item["status"] == "placed", item["note"] if item else "not placed")
        ticket, req = int(item["note"]), json.loads(item["request"])
        print("PLACED", ticket, "receipt", row["id"], flush=True)
        stamp_placed = time.time()
        print("Next TradingView message:", cancel, sep="\n", flush=True)
        cancel_row = receipt(db, row["id"], parse_message(cancel), stamp_placed, expiry, stopped)
        active = mt5.orders_get()
        ensure(active and len(active) == 1 and active[0].ticket == ticket and
               active[0].state == mt5.ORDER_STATE_PLACED and mt5.positions_get() == () and
               matching_order(broker, item["tag"], req) == ticket, "ticket no longer pending")
        trade = Trade(target.identity, item["tag"], ticket, side,
                      *(Decimal(event[k]) for k in ("entry", "sl", "tp", "lots")), "pending")
        result = decide(json.loads(cancel_row["event_json"]), [trade], account=target.identity,
                        source=item["tag"], received=cancel_row["received_utc"], now=time.time())
        ensure(result.action == "cancel" and result.ticket == ticket, "cannot cancel")
        print("CANCEL receipt", cancel_row["id"], "confirmed. Open MT5 ticket for deletion", ticket, flush=True)
        if os.environ.get("NONG_ZUUS_MAC") == "1":
            from demo_trade import open_pending
            open_pending(broker, ticket, item["tag"], req, stopped)
        delete_selected(broker, ticket, item["tag"], req, expiry, stopped)
        verify_cancel(broker, db, item, ticket, req, expiry)
        if os.environ.get("NONG_ZUUS_MAC") == "1":
            from demo_trade import dismiss_cancel
            dismiss_cancel(broker, ticket)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("side", choices=("BUY", "SELL"))
    try:
        with worker_lock(STATE):
            run(parser.parse_args().side)
    finally:
        mt5.shutdown()
