"""Print CSV quote samples for newly received PlanB market signals on the pinned demo."""
import argparse
import csv
import json
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime, timezone

from entry_price import DEFAULT_MAX_ADVERSE_POINTS, EntryPrice, points_limit


def utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="milliseconds")


FIELDS = ("receipt", "received_utc", "sample_utc", "receipt_to_sample_ms", "side", "entry",
          "bid", "ask", "point", "spread_points", "adverse_points", "limit_points", "result")


def sample(receipt, event, quote, limit):
    identifier, received = receipt
    row = dict(receipt=identifier, received_utc=utc(received), side=event["side"],
               entry=event["entry"], limit_points=limit)
    try:
        bid, ask, point = quote()
        row.update(bid=bid, ask=ask, point=point)
        price = EntryPrice.compare(event["side"], event["entry"], bid, ask, point)
        row.update(spread_points=price.spread_points, adverse_points=price.adverse_points)
        row["result"] = "measured"
        if limit is not None:
            row["result"] = "over_limit" if price.adverse_points > limit else "within_limit"
    except ValueError as exc:
        row["result"] = str(exc)
    sampled = time.time()
    row.update(sample_utc=utc(sampled), receipt_to_sample_ms=round((sampled - received) * 1000))
    return row


def watch(db, quote, duration, limit, stream):
    # Baseline the existing journal before waiting; comparing old alerts to today's price is misleading.
    cursor = db.execute("SELECT COALESCE(MAX(id),0) FROM planb_receipts").fetchone()[0]
    writer = csv.DictWriter(stream, fieldnames=FIELDS)
    writer.writeheader()
    stream.flush()
    end = time.monotonic() + duration
    while time.monotonic() < end:
        rows = db.execute("SELECT id,received_utc,event_json FROM planb_receipts WHERE id>? ORDER BY id",
                          (cursor,)).fetchall()
        for cursor, received, payload in rows:
            event = json.loads(payload)
            if event.get("stage") == "SIGNAL" and event.get("symbol") == "XAUUSD":
                writer.writerow(sample((cursor, received), event, quote, limit))
                stream.flush()
        time.sleep(0.1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=180)
    parser.add_argument("--max-adverse-points", type=points_limit, default=DEFAULT_MAX_ADVERSE_POINTS)
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("--seconds must be positive")

    from mt5_screen import DemoTerminal, mt5
    from receiver import STATE

    def quote():
        broker.account()
        # Observe a new tick for this sample even if the preceding alert was hours ago.
        tick = broker.quote(wait=2, require_new=True)
        info = mt5.symbol_info(broker.symbol)
        if not info:
            raise ValueError("broker symbol unavailable")
        return tick.bid, tick.ask, info.point

    try:
        broker = DemoTerminal()
        uri = (STATE / "alerts.sqlite3").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            watch(db, quote, args.seconds, args.max_adverse_points, sys.stdout)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
