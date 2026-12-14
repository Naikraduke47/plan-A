"""Check TradingView parsing, queue and real MT5 demo form readback in an isolated preview."""
import io
import json
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from mt5_screen import DemoTerminal, OrderForm, SYMBOL, mt5
from mt5_worker import process
from receiver import SENDERS, application, route
from signals import Journal


def send(app, path, body):
    payload = json.dumps(body).encode()
    env = {"PATH_INFO": path, "REQUEST_METHOD": "POST", "REMOTE_ADDR": sorted(SENDERS)[0],
           "wsgi.url_scheme": "https", "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(payload)),
           "wsgi.input": io.BytesIO(payload)}
    return json.loads(b"".join(app(env, lambda status, headers: None)))["result"]


def check(broker=None, sides=("BUY", "SELL")):
    broker = broker or DemoTerminal()
    results = {}
    with TemporaryDirectory() as name:
        state = Path(name)
        journal = Journal(state / "alerts.sqlite3")
        app = application(state)
        path = route(state)
        for side in sides:
            stamp = datetime.now(timezone.utc).isoformat()
            tick = broker.quote(6)
            info = mt5.symbol_info(broker.symbol)
            gap = max(Decimal(10), Decimal(str(info.point)) * (info.trade_stops_level + 100))
            low = Decimal(str(tick.bid)) - gap
            high = Decimal(str(tick.ask)) + gap
            sl, tp = (low, high) if side == "BUY" else (high, low)
            body = {"signal_id": "ui-check-" + side, "sent_at": stamp, "symbol": SYMBOL, "side": side,
                    "lots": "0.02" if side == "BUY" else "0.01", "sl": str(sl), "tp": str(tp)}
            journal.announce("preview")
            if send(app, path, body) != "queued" or send(app, path, body) != "duplicate":
                raise RuntimeError("queue/dedup check failed")
            signal = journal.next("preview")
            process(journal, signal, "preview", broker, OrderForm, lambda: False)
            row = journal.recent()[0]
            print(row["status"], row["note"], flush=True)
            if row["status"] != "previewed":
                raise RuntimeError("form check did not pass")
            results[side] = f"lots={signal.lots} sl={signal.sl} tp={signal.tp}"
            if mt5.positions_get(symbol=broker.symbol) != () or mt5.orders_get(symbol=broker.symbol) != ():
                raise RuntimeError("account changed during preview")
            time.sleep(0.3)
    return results


if __name__ == "__main__":
    from preview_orders import main
    main()
