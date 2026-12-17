"""Guide an authorized installation check (one demo trade) or full four-order test."""
import argparse
from contextlib import closing
from decimal import Decimal
import json
import os
import re
import sqlite3
import time
from types import SimpleNamespace

from demo_target import SERVER, SYMBOL, use_desktop_target
from demo_pending_once import run as pending_round, stopped_session
from entry_price import DEFAULT_MAX_ADVERSE_POINTS
from mt5_screen import DemoTerminal, dec, ensure, mt5
from mt5_worker import worker_lock
from planb_order_once import run_round
from receiver import STATE
from windows_power import prevent_idle_sleep


def check_probe(state, test_id):
    path = state / "alerts.sqlite3"
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT payload,status,mode,updated FROM signals WHERE id=?", (test_id,)).fetchone()
    ensure(row and row[1:3] == ("recorded", "capture") and json.loads(row[0]).get("event") == "TEST"
           and -5 <= time.time() - row[3] <= 1800, "match a fresh TradingView TEST from this installation first")


def reserve_probe(state, test_id):
    """Consume this TEST before the first order, even if the helper is interrupted."""
    with closing(sqlite3.connect(state / "alerts.sqlite3")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS agent_demo_runs (test_id TEXT PRIMARY KEY)")
        claimed = db.execute("INSERT OR IGNORE INTO agent_demo_runs VALUES (?)", (test_id,))
        ensure(claimed.rowcount == 1, "TEST already used, review Trade and History before any new test")


def verify_exit(broker, signal, evidence, interrupted, *, guided=None):
    match = re.match(r"order=(\d+) deal=(\d+) position=(\d+) ", evidence)
    ensure(match, "missing position ID, review History")
    order, deal, position = map(int, match.groups())
    deadline = time.monotonic() + 240
    announced = False
    close_grace = 0
    while time.monotonic() < deadline and not interrupted():
        ensure(broker.account().trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO, "demo only")
        active = mt5.positions_get()
        orders = mt5.orders_get()
        # A closing request can appear briefly before the deal settles.
        # Retry reads only, never a second click. Require an empty book before success.
        if announced and time.monotonic() < close_grace and (active is None or orders != ()):
            time.sleep(.15)
            continue
        ensure(active is not None and orders == (), "review demo Trade tab")
        if active:
            ensure(len(active) == 1 and active[0].identifier == position and active[0].symbol == SYMBOL
                   and dec(active[0].volume) == dec(signal.lots) and active[0].comment == signal.tag
                   and active[0].type == (mt5.POSITION_TYPE_BUY if signal.side == "BUY" else mt5.POSITION_TYPE_SELL),
                   "position changed, do not close a different ticket")
            if guided and os.environ.get("NONG_ZUUS_MAC") == "1":
                entries = [d for d in (mt5.history_deals_get(position=position) or ())
                           if d.entry == mt5.DEAL_ENTRY_IN]
                ensure(any(d.ticket == deal for d in entries)
                       and all(d.order == order and d.comment == signal.tag and d.position_id == position
                               for d in entries)
                       and sum(dec(d.volume) for d in entries) == dec(signal.lots), "entry deal mismatch")
            if not announced:
                if guided is None:
                    print("AGENT: confirm Castle demo in MT5 and close only", signal.side, signal.lots,
                          "ticket", active[0].ticket, "via Close by Market. Waiting for History.", flush=True)
                if guided is None and os.environ.get("NONG_ZUUS_MAC") == "1":
                    from demo_trade import close_demo
                    close_demo(broker, signal, active[0], interrupted)
                    close_grace = time.monotonic() + 4
                active_ticket = active[0].ticket
                announced = True
            if guided and guided.tick(broker, signal, active[0], interrupted):
                close_grace = time.monotonic() + 4
        else:
            deals = mt5.history_deals_get(position=position)
            if deals:
                entries = [d for d in deals if d.entry == mt5.DEAL_ENTRY_IN]
                exits = [d for d in deals if d.entry in (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_OUT_BY)]
                if exits:
                    ensure(any(d.ticket == deal for d in entries) and
                           all(d.order == order and d.comment == signal.tag for d in entries)
                           and sum(dec(d.volume) for d in entries) == dec(signal.lots)
                           == sum(dec(d.volume) for d in exits), "deal or exit volume mismatch")
                    broker.account()
                    if guided and guided.form:
                        guided.form.close_receipt(exits[-1].order)
                    if os.environ.get("NONG_ZUUS_MAC") == "1" and announced:
                        from demo_trade import dismiss_done
                        dismiss_done(broker, active_ticket, exits[-1].order)
                    if guided and os.environ.get("NONG_ZUUS_MAC") == "1":
                        ensure(all(d.position_id == position for d in entries + exits)
                               and mt5.positions_get() == mt5.orders_get() == (), "review demo Trade tab")
                        guided.closed = time.monotonic()
                    print("CLOSED", position, "exit deal", exits[-1].ticket, "price", exits[-1].price, flush=True)
                    return
        time.sleep(.4)
    raise ValueError("cannot confirm closure, check only the test ticket before continuing")


def run(test_id, *, full=False, expected_identity=None, guided=None):
    if guided is not None:
        ensure(expected_identity and not full, "guided close requires a single pinned demo")
        if os.environ.get("NONG_ZUUS_MAC") == "1":
            from timed_demo import TimedDemo
            ensure(isinstance(guided, TimedDemo) and guided.identity == expected_identity
                   and guided.probe == test_id, "unexpected Mac demo session")
    target = use_desktop_target()
    if expected_identity is not None:
        ensure(not full and target.identity == expected_identity, "setup demo account changed")
    ensure((target.server, target.symbol, target.account_type) == (SERVER, SYMBOL, "demo"), "Castle demo only")
    check_probe(STATE, test_id)
    stop = STATE / "mt5-worker.stop"
    ensure(stop.is_file() and stopped_session(STATE), "stop bot first")
    stamp = stop.stat().st_mtime_ns

    def check_round():
        ensure(stop.is_file() and stop.stat().st_mtime_ns == stamp and stopped_session(STATE)
               and target == use_desktop_target(), "stop or account change detected")

    if os.environ.get("NONG_ZUUS_MAC") == "1":
        from demo_trade import ready
        with worker_lock(STATE):
            try:
                ready(DemoTerminal())
            finally:
                mt5.shutdown()
    markets = (("BUY", "0.02"), ("SELL", "0.01")) if full else (("BUY", "0.01"),)
    stops = ("BUY", "SELL") if full else ()
    total = len(markets) + len(stops)
    with prevent_idle_sleep():
        check_round()
        reserve_probe(STATE, test_id)
        for i, (side, lots) in enumerate(markets, 1):
            check_round()
            print(f"[{i}/{total}] {side} {lots} market. Create one TradingView Price Alert with the following message.", flush=True)
            args = SimpleNamespace(mode="demo", side=side, lots=Decimal(lots), gap=Decimal("6.00"),
                                   seconds=420, max_adverse_points=DEFAULT_MAX_ADVERSE_POINTS)
            if expected_identity is not None:
                args.expected_identity = expected_identity
            verify = verify_exit
            if guided:
                from functools import partial
                args.guided = guided
                verify = partial(verify_exit, guided=guided)
            ensure(run_round(args, verify_exit=verify) == 0, "market round not verified")
        for i, side in enumerate(stops, len(markets) + 1):
            print(f"[{i}/{total}] {side} STOP. Wait for the M3 start time before creating PREP.", flush=True)
            with worker_lock(STATE):
                check_round()
                try:
                    pending_round(side)
                finally:
                    mt5.shutdown()
        with worker_lock(STATE):
            check_round()
            try:
                broker = DemoTerminal()
                ensure(broker.account().trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO and
                       mt5.positions_get() == mt5.orders_get() == (), "review demo account")
            finally:
                mt5.shutdown()
        result = "both market trades closed, both stops canceled" if full else "BUY 0.01 closed"
        print(f"PASS {total}/{total}: {result}, positions=0 orders=0", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-id", required=True, help="Exact recorded TEST from the TradingView alert log")
    parser.add_argument("--expected-identity", help="Require the demo selected in the setup window")
    parser.add_argument("--close-event")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo-once", action="store_true", help="Installation: one demo BUY 0.01 and verify closure")
    mode.add_argument("--demo-orders", action="store_true", help="Full test: four demo orders")
    args = parser.parse_args()
    try:
        guided = None
        if args.close_event:
            from windows_demo import GuidedClose
            guided = GuidedClose(args.close_event)
        run(args.test_id, full=args.demo_orders, expected_identity=args.expected_identity, guided=guided)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        parser.exit(1, f"STOP: {exc}. Review Trade and History. Do not replay unconfirmed orders.\n")
