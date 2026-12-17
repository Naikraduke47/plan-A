"""Demo readiness checks. No receiver, queue promotion, worker launch or submission."""
import argparse
import time

from demo_target import SERVER, SYMBOL, use_desktop_target
from mt5_screen import DemoTerminal, ensure, mt5
from mt5_worker import worker_lock
from planb_demo_check import LOT, pending_request, sample_pending
from planb_pending import StopForm
from receiver import STATE
from signals import Signal
from trading_clock import TradingClock


def pending_preview(broker, side):
    event, now = sample_pending(broker, side)
    request = pending_request(broker, event, now, LOT)
    broker.account()
    result = mt5.order_check(request)
    ensure(result is not None and result.retcode == 0, "pending preflight rejected or unavailable")
    signal = Signal("preview-stop-" + side, SYMBOL, side, now, str(LOT),
                    event["sl"], event["tp"], event["entry"])
    form = StopForm()
    try:
        form.open()
        form.setup_stop(signal, request["expiration"])
        form.verify_stop(signal, request["expiration"])
        ensure(request == pending_request(broker, event, now, LOT), "pending conditions changed")
        form.verify_stop(signal, request["expiration"])
    finally:
        form.cancel()
    return (f"entry={signal.entry} lots={signal.lots} sl={signal.sl} tp={signal.tp} "
            f"expires_thai={event['expires_thai']}")


def history(broker, start):
    broker.account()
    ensure(mt5.positions_get() == () and mt5.orders_get() == (), "positions/orders open or unavailable")
    # Broker timestamps can differ from UTC. Keep the comparison interval fixed.
    orders = mt5.history_orders_get(start - 86400, start + 86400)
    deals = mt5.history_deals_get(start - 86400, start + 86400)
    ensure(orders is not None and deals is not None, "MT5 history unavailable")
    return tuple(frozenset(row.ticket for row in rows) for rows in (orders, deals))


FORMS = ("BUY", "SELL", "BUY STOP", "SELL STOP")


def run(kind, expected_identity=None, *, on_pass=None, before_form=None):
    from check_demo import check
    with worker_lock(STATE):
        ensure((STATE / "mt5-worker.stop").is_file(), "Press Stop Bot before preview")
        target = use_desktop_target(for_session=True)
        ensure(expected_identity is None or target.identity == expected_identity, "account changed")
        ensure((target.account_type, target.server, target.symbol) == ("demo", SERVER, SYMBOL),
               "Castle Market GOLD demo required")
        clock = TradingClock()
        clock.verify()
        broker = DemoTerminal()
        start = int(time.time())
        before = history(broker, start)
        for mode in ("market", "pending"):
            for side in ("BUY", "SELL"):
                label = side + (" STOP" if mode == "pending" else "")
                if kind not in (mode, "all", label.lower().replace(" ", "-")):
                    continue
                if before_form:
                    before_form(label)
                print("checking", label, flush=True)
                ensure((STATE / "mt5-worker.stop").is_file(), "stop state changed")
                clock.check(refresh=True)
                broker.account()
                try:
                    if mode == "pending":
                        details = pending_preview(broker, side)
                    else:
                        details = check(broker, (side,))[side]
                finally:
                    time.sleep(0.5)
                    ensure(history(broker, start) == before, "account history changed; inspect MT5")
                if on_pass:
                    on_pass(label)
                print("passed", label, details, "previewed, no new orders or deals", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=("all", "market", "pending",
                        *(f.lower().replace(" ", "-") for f in FORMS)), default="all")
    parser.add_argument("--expected-identity")
    try:
        args = parser.parse_args()
        run(args.kind, args.expected_identity)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
