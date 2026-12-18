"""One market order from a matching TradingView Price Alert on the pinned MT5 demo."""
import argparse
import json
import secrets
import time
from contextlib import closing
from decimal import Decimal
from urllib.request import ProxyHandler, build_opener

from entry_price import DEFAULT_MAX_ADVERSE_POINTS, points_limit
from demo_target import SERVER, use_desktop_target
from mt5_worker import process, worker_lock
from receiver import PORT, STATE, SYMBOL
from signals import Journal, Signal, number
from trading_clock import TradingClock
from windows_power import prevent_idle_sleep


DEFAULT_LOTS = Decimal("0.01")


def fresh_levels(side, tick, gap, step):
    """Use a fresh broker quote to build absolute levels for one test alert."""
    bid, ask, step = map(lambda value: Decimal(str(value)), (tick.bid, tick.ask, step))
    if side not in ("BUY", "SELL") or not 0 < gap < bid <= ask or step <= 0:
        raise ValueError("invalid quote or test gap")
    low, high = bid - gap, ask + gap
    if low % step or high % step:
        raise ValueError("levels off broker tick grid")
    return (low, high) if side == "BUY" else (high, low)


def alert_text(key, side, sl, tp, lots=DEFAULT_LOTS, *, entry=None):
    price = "{{close}}" if entry is None else format(number(entry), "f")
    return (f"{side} SIGNAL: {{{{ticker}}}}\nEntry: {price}\nSL: {sl:f}\nTP: {tp:f}\nLot Size: {lots:f}\n"
            f"Test-ID: {key}\nSent-At: {{{{timenow}}}}")


def claim(journal, key, mode, opened, side, sl, tp, lots=DEFAULT_LOTS, *, entry=None):
    """Promote just this round's recorded receipt, without enabling the shared worker queue."""
    sid = "planb@" + key
    with closing(journal.connect()) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM signals WHERE id=?", (sid,)).fetchone()
        if not row or row["status"] == "rejected":
            return None
        if row["mode"] != "capture" or row["status"] != "recorded":
            raise ValueError("round already processed")
        signal = Signal(**json.loads(row["payload"]))
        try:
            signal.fresh()
            # TradingView's UTC placeholder has whole-second precision.
            if signal.sent < int(opened) or row["updated"] < opened:
                raise ValueError("signal predates this round")
            if (signal.symbol != SYMBOL or signal.side != side or number(signal.lots) != lots
                    or number(signal.sl) != sl or number(signal.tp) != tp or signal.entry is None
                    or (entry is not None and number(signal.entry) != number(entry))):
                raise ValueError("alert differs from the approved side, lot or protective levels")
        except ValueError as exc:
            db.execute("UPDATE signals SET status='skipped',note=?,updated=? WHERE id=?",
                       (str(exc), time.time(), sid))
            db.commit()
            raise
        db.execute("UPDATE signals SET mode=?,status='preparing',updated=? WHERE id=?", (mode, time.time(), sid))
        db.commit()
        return signal


def recover_rounds(journal, broker):
    """Resolve interrupted tests from broker evidence while holding the worker lock."""
    journal.restart(planb_only=True)
    for signal in journal.uncertain():
        if signal.signal_id.startswith("planb@"):
            evidence = broker.confirm(signal)
            if evidence:
                journal.mark(signal.signal_id, "uncertain", "filled", evidence)

    with closing(journal.connect()) as db:
        if db.execute("SELECT 1 FROM signals WHERE status IN "
                      "('submitting','uncertain','preparing','queued') LIMIT 1").fetchone():
            raise ValueError("resolve the unfinished order in the journal first")


def run_round(args, *, verify_exit=None):
    from mt5_screen import DemoTerminal, OrderForm, mt5

    target = use_desktop_target()
    if getattr(args, "expected_identity", None) is not None and args.expected_identity != target.identity:
        raise ValueError("setup demo account changed")
    if args.mode not in ("preview", "demo") or (target.account_type, target.server, target.symbol) != ("demo", SERVER, SYMBOL):
        raise ValueError("requires the pinned Castle Market demo on GOLD")
    local = build_opener(ProxyHandler({}))
    with local.open(f"http://127.0.0.1:{PORT}/healthz", timeout=5) as response:
        health = json.load(response)
    if (health.get("service"), health.get("result"), health.get("mode"),
            health.get("planb_order_test")) != ("mt5-demo-receiver", "online", "record-only", 1):
        raise ValueError("start the updated receiver in record-only mode first")
    with worker_lock(STATE), prevent_idle_sleep():
        journal = Journal(STATE / "alerts.sqlite3")
        stop = STATE / "mt5-worker.stop"
        stop_stamp = stop.stat().st_mtime_ns if stop.exists() else None

        guided = getattr(args, "guided", None)

        def interrupted():
            if getattr(guided, "cancelled", False) is True:
                return True
            return (stop.stat().st_mtime_ns if stop.exists() else None) != stop_stamp

        try:
            clock = TradingClock()
            if args.mode == "demo":
                clock.verify()
            broker = DemoTerminal()
            if verify_exit and (stop_stamp is None or mt5.positions_get() != () or mt5.orders_get() != ()):
                raise ValueError("Stop Bot and check demo exposure before the next test")
            recover_rounds(journal, broker)
            if getattr(args, "guided", None):
                args.guided.ready(broker)
            entry = None
            if args.gap is not None:
                tick = broker.quote(8, require_new=True)
                info = mt5.symbol_info(broker.symbol)
                if not info:
                    raise ValueError("missing GOLD specification")
                args.sl, args.tp = fresh_levels(args.side, tick, args.gap, info.trade_tick_size)
                if getattr(guided, "mt5_prices", False) is True:
                    entry = number(tick.ask if args.side == "BUY" else tick.bid)
                print(f"GOLD bid={tick.bid} ask={tick.ask}", flush=True)
            broker.validate(Signal("preflight", SYMBOL, args.side, time.time(), str(args.lots),
                                   str(args.sl), str(args.tp)), wait=5)
            key = secrets.token_hex(16)
            opened = time.time()
            deadline = time.monotonic() + args.seconds

            def stopped():
                if args.mode == "demo":
                    clock.check()
                if getattr(args, "guided", None):
                    broker.account()
                    if mt5.positions_get() != () or mt5.orders_get() != ():
                        return True
                return interrupted() or time.monotonic() >= deadline

            print(f"{args.mode}: waiting up to {args.seconds}s for this one Price Alert "
                  f"(maximum adverse entry: {args.max_adverse_points} points).", flush=True)
            message = alert_text(key, args.side, args.sl, args.tp, args.lots, entry=entry)
            if guided and hasattr(guided, "publish"):
                guided.publish(message)
            print(message, flush=True)
            while not interrupted() and time.monotonic() < deadline:
                if args.mode == "demo":
                    clock.check(refresh=True)
                signal = claim(journal, key, args.mode, opened, args.side, args.sl, args.tp, args.lots, entry=entry)
                if signal is not None:
                    if guided and hasattr(guided, "claim"):
                        try:
                            guided.claim()
                        except Exception:
                            # No form has been opened. Consume the receipt, never resubmit it.
                            journal.mark(signal.signal_id, "preparing", "skipped",
                                         "guided verification stopped before form")
                            raise
                    process(journal, signal, args.mode, broker, OrderForm, stopped,
                            max_adverse_points=args.max_adverse_points)
                    with closing(journal.connect()) as db:
                        row = db.execute("SELECT status,note FROM signals WHERE id=?",
                                         (signal.signal_id,)).fetchone()
                    print(row["status"], row["note"], flush=True)
                    if verify_exit:
                        if row["status"] != "filled":
                            return 1
                        verify_exit(broker, signal, row["note"], interrupted)
                    return 0 if row["status"] in ("previewed", "filled") else 1
                time.sleep(0.15)
            print("Round ended before a matching alert arrived.", flush=True)
            return 2
        finally:
            mt5.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preview", "demo"))
    parser.add_argument("--side", required=True, choices=("BUY", "SELL"))
    parser.add_argument("--sl", type=number)
    parser.add_argument("--tp", type=number)
    parser.add_argument("--gap", type=number, help="Price distance below fresh bid and above fresh ask instead of --sl/--tp")
    parser.add_argument("--lots", type=number, default=DEFAULT_LOTS, help="Exact lot size for this one round")
    parser.add_argument("--max-adverse-points", type=points_limit, default=DEFAULT_MAX_ADVERSE_POINTS,
                        help="Maximum adverse entry in broker points for this round (default: %(default)s).")
    parser.add_argument("--seconds", type=int, default=180)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 600:
        parser.error("--seconds must be between 1 and 600")
    if args.gap is not None:
        if args.sl is not None or args.tp is not None:
            parser.error("choose --gap or --sl and --tp")
    elif args.sl is None or args.tp is None:
        parser.error("supply --gap or both --sl and --tp")
    elif (args.side == "BUY" and args.sl >= args.tp) or (args.side == "SELL" and args.tp >= args.sl):
        parser.error("protective levels do not match the side")
    try:
        return run_round(args)
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())

