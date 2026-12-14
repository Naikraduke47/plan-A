"""Replay the project's example alerts with synthetic broker evidence, entirely in memory."""
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import re

from planb import THAI, parse_message
from planb_actions import Trade, decide
from signals import number

FIXTURE = Path(__file__).with_name("test_fixtures") / "planb_examples.txt"
WHEN = datetime(2026, 1, 1, 10, 3, 1, tzinfo=THAI).timestamp()
CONTEXT = dict(account="demo", source="A", received=WHEN, now=WHEN)
EXPECTED = ("pending", "pending", "cancel", "cancel", "verify_fill", "verify_fill",
            "verify_exit", "verify_exit", "verify_exit", "verify_exit", "verify_exit", "verify_fill",
            "market", "market", "protect", "verify_exit", "verify_exit")
LABELS = {"pending": "ตั้งคำสั่งรอ", "market": "เข้าตลาด", "cancel": "ยกเลิกคำสั่งรอ",
          "verify_fill": "ตรวจการจับคู่ ไม่เปิดซ้ำ", "verify_exit": "ตรวจดีลปิด",
          "protect": "เลื่อน SL ไปที่ราคาเข้าและคง TP"}


def examples():
    chunks = re.split(r"(?m)^\[(\d{2})\] [^\n]+\n", FIXTURE.read_text(encoding="utf-8"))
    result = [(int(i), body.strip()) for i, body in zip(chunks[1::2], chunks[2::2], strict=True)]
    if [i for i, _ in result] != list(range(1, 18)):
        raise ValueError("Missing example")
    return dict(result)


def opened(event, ticket=101):
    return Trade("demo", "A", ticket, event["side"], number(event["entry"]), number(event["sl"]),
                 number(event["tp"]), number(event["lots"]), "pending")


def replay():
    events = {i: parse_message(body) for i, body in examples().items()}
    buy, sell = opened(events[1]), opened(events[2], 102)
    long = replace(buy, status="open", fill=buy.entry, position=201)
    short = replace(sell, status="open", fill=sell.entry, position=202)
    protected = replace(long, sl=long.fill)

    def closed(t, reason):
        return replace(t, status="closed", exit_reason=reason + "_HIT")

    # Each row is an independent case. A simulated deal, not a chart event,
    # supplies the ticket and the result of the broker-side fill.
    evidence = [None, None, buy, sell, long, short,
                closed(long, "TAKE_PROFIT"), closed(long, "STOP_LOSS"),
                closed(short, "TAKE_PROFIT"), closed(short, "STOP_LOSS"),
                closed(replace(long, fill=number("2650.70")), "STOP_LOSS"),
                replace(short, fill=number("2649.30")), None, None, long,
                closed(protected, "BREAKEVEN"), closed(protected, "BREAKEVEN")]
    rows = []
    for (i, event), trade, expected in zip(events.items(), evidence, EXPECTED, strict=True):
        result = decide(event, [] if trade is None else [trade], **CONTEXT)
        label = " + ".join(e["stage"] + " " + e.get("side", "") for e in event.get("events", [event]))
        rows.append((i, label.strip(), result.action == expected, LABELS.get(result.action, result.reason)))
    return rows


if __name__ == "__main__":
    results = replay()
    for row in results:
        print(*row)
    raise SystemExit(0 if all(row[2] for row in results) else 1)
