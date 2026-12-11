"""One market order from a matching TradingView Price Alert on the pinned MT5 demo."""
import argparse
import json
import secrets
import time
from contextlib import closing
from decimal import Decimal
from urllib.request import ProxyHandler, build_opener

from entry_price import DEFAULT_MAX_ADVERSE_POINTS, points_limit
from mt5_worker import process, worker_lock
from receiver import PORT, STATE, SYMBOL
from signals import Journal, Signal, number
from trading_clock import TradingClock
from windows_power import prevent_idle_sleep


DEFAULT_LOTS = Decimal("0.01")


def alert_text(key, side, sl, tp, lots=DEFAULT_LOTS):
    return (f"{side} SIGNAL: {{{{ticker}}}}\nEntry: {{{{close}}}}\nSL: {sl:f}\nTP: {tp:f}\nLot Size: {lots:f}\n"
            f"Test-ID: {key}\nSent-At: {{{{timenow}}}}")


def claim(journal, key, mode, opened, side, sl, tp, lots=DEFAULT_LOTS):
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
                    or number(signal.sl) != sl or number(signal.tp) != tp or signal.entry is None):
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


def run_round(args):
    from mt5_screen import DemoTerminal, OrderForm, mt5

    local = build_opener(ProxyHandler({}))
    with local.open(f"http://127.0.0.1:{PORT}/healthz", timeout=5) as response:
        health = json.load(response)
    if (health.get("service"), health.get("result"), health.get("mode"),
            health.get("planb_order_test")) != ("mt5-demo-receiver", "online", "record-only", 1):
        raise ValueError("start the updated receiver in record-only mode first")
    with worker_lock(STATE), prevent_idle_sleep():
        journal = Journal(STATE / "alerts.sqlite3")
        stop = STATE / "mt5-worker.stop"
        try:
            clock = TradingClock()
            if args.mode == "demo":
                clock.verify()
            broker = DemoTerminal()
            recover_rounds(journal, broker)
            stop.unlink(missing_ok=True)
            broker.validate(Signal("preflight", SYMBOL, args.side, time.time(), str(args.lots),
                                   str(args.sl), str(args.tp)), wait=5)
            key = secrets.token_hex(16)
            opened = time.time()
            deadline = time.monotonic() + args.seconds

            def stopped():
                if args.mode == "demo":
                    clock.check()
                return stop.exists() or time.monotonic() >= deadline

            print(f"{args.mode}: waiting up to {args.seconds}s for this one Price Alert "
                  f"(maximum adverse entry: {args.max_adverse_points} points).", flush=True)
            print(alert_text(key, args.side, args.sl, args.tp, args.lots), flush=True)
            while not stop.exists() and time.monotonic() < deadline:
                if args.mode == "demo":
                    clock.check(refresh=True)
                signal = claim(journal, key, args.mode, opened, args.side, args.sl, args.tp, args.lots)
                if signal is not None:
                    process(journal, signal, args.mode, broker, OrderForm, stopped,
                            max_adverse_points=args.max_adverse_points)
                    with closing(journal.connect()) as db:
                        row = db.execute("SELECT status,note FROM signals WHERE id=?",
                                         (signal.signal_id,)).fetchone()
                    print(row["status"], row["note"], flush=True)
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
    parser.add_argument("--sl", type=number, required=True)
    parser.add_argument("--tp", type=number, required=True)
    parser.add_argument("--lots", type=number, default=DEFAULT_LOTS, help="Exact lot size for this one round")
    parser.add_argument("--max-adverse-points", type=points_limit, default=DEFAULT_MAX_ADVERSE_POINTS,
                        help="Maximum adverse entry in broker points for this round (default: %(default)s).")
    parser.add_argument("--seconds", type=int, default=180)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 600:
        parser.error("--seconds must be between 1 and 600")
    if (args.side == "BUY" and args.sl >= args.tp) or (args.side == "SELL" and args.tp >= args.sl):
        parser.error("protective levels do not match the side")
    try:
        return run_round(args)
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())

