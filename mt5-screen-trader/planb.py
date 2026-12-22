"""Parse PlanB alerts, including optional timestamped references for management."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime, time as clock_time, timedelta, timezone
import json
import hashlib
import re
import time

from signals import Signal, number


THAI = timezone(timedelta(hours=7))
BAR_SECONDS = 180
VERSION_PATHS = {"v2": "/v2", "v3": "/v3"}


def split_version(body, route_version):
    """Resolve the optional Pine header once for the whole alert, including same-bar blocks."""
    text = body.strip()
    if text.startswith('"') and text.endswith('"'):
        text = text[1:-1].strip()
    if not text.startswith("PlanB-Version:"):
        return body, route_version
    header, sep, message = text.partition("\n")
    version = header.removesuffix("\r").removeprefix("PlanB-Version: ").lower()
    if not sep or not message.strip() or version not in VERSION_PATHS:
        raise ValueError("invalid PlanB version header")
    if route_version and version != route_version:
        raise ValueError("PlanB version and route disagree")
    return message, version


def scoped_signal(signal, version):
    """Use one journal ID for JSON and text. External IDs cannot contain @."""
    if not version:
        return signal
    if version not in VERSION_PATHS or not signal.entry:
        raise ValueError("versioned Market alerts require Entry")
    source = signal.signal_id.removeprefix("market@")
    return replace(signal, signal_id=f"market@{version}@{source}")


def scoped_event(event, version):
    if not version:
        return event
    if version not in VERSION_PATHS:
        raise ValueError("unknown PlanB version")
    event = dict(event, version=version)
    # Match CANCEL / BREAKEVEN only to an entry in this same stream.
    if event.get("ref"):
        event["ref"] = version + "@" + event["ref"]
    return event


def expiry_utc(clock, received, now, bar_seconds=BAR_SECONDS):
    """Reconstruct the next chart close, including rollover at Thai midnight."""
    if type(bar_seconds) is not int or not 60 <= bar_seconds <= 3600 or bar_seconds % 60:
        raise ValueError("invalid chart interval")
    expected = (int(received) // bar_seconds + 1) * bar_seconds
    if datetime.fromtimestamp(expected, THAI).strftime("%H:%M:%S") != clock:
        raise ValueError("expiry does not match the next chart close")
    if not -5 <= now - received <= 60 or now >= expected:
        raise ValueError("late PREP")
    return expected


PRICE = r"[0-9]{1,12}(?:\.[0-9]{1,8})?"
LEVELS = rf" SL: (?P<sl>{PRICE}) TP: (?P<tp>{PRICE}) Lot Size: (?P<lots>{PRICE})"
PREP = re.compile(
    rf"PREP \((?P<bias>LONG|SHORT)\): XAUUSD ตั้ง (?P<stop>Buy|Sell) Stop "
    rf"\(ราคา (?P<quote>Ask|Bid)\): (?P<entry>{PRICE})" + LEVELS
    + r" หมดอายุ: (?P<expires>[0-9]{2}:[0-9]{2}:[0-9]{2}) \(เวลาไทย\) [—–-] ไม่เบรกให้ยกเลิก"
    + rf"(?: TV-Price: (?P<tv_price>{PRICE}))?"
)
FILLED = re.compile(
    rf"(?P<stop>BUY|SELL) STOP FILLED \(ออเดอร์เติมแล้ว ห้ามเข้าซ้ำ\): XAUUSD Entry: (?P<entry>{PRICE})"
    + rf"(?: (?:⚠️? )?เติมที่ Gap แย่กว่าราคาตั้ง (?P<gap>{PRICE}))?" + LEVELS
)
SIGNAL = re.compile(rf"(?P<stop>BUY|SELL) SIGNAL: XAUUSD Entry: (?P<entry>{PRICE})" + LEVELS)
EXIT = re.compile(rf"(?P<reason>TAKE PROFIT|STOP LOSS|BREAKEVEN) HIT: XAUUSD Closed at: (?P<closed>{PRICE}) Result: (?P<result>[+-]?{PRICE}) R")
CANCEL = re.compile(rf"CANCEL (?P<stop>Buy|Sell) Stop: XAUUSD ราคา (?P<entry>{PRICE}) ไม่ถูกเบรก → ยกเลิกออเดอร์")
BREAKEVEN = re.compile(rf"BREAKEVEN: XAUUSD Reached (?P<reached>{PRICE})R Move SL to Entry: (?P<target>{PRICE})")


def parse_event(body):
    text = " ".join(body.strip().lstrip("✅⏳⌛🚫❌🛑🔴🟢⚠🛡❎\ufe0f ").split())
    for stage, pattern in (("PREP", PREP), ("FILLED", FILLED), ("SIGNAL", SIGNAL)):
        match = pattern.fullmatch(text)
        if not match:
            continue
        fields = match.groupdict()
        side = fields["stop"].upper()
        event = {"stage": stage, "symbol": "XAUUSD", "side": side}
        if stage == "PREP":
            if (fields["bias"], fields["quote"]) != (("LONG", "Ask") if side == "BUY" else ("SHORT", "Bid")):
                raise ValueError("inconsistent stop direction")
            clock_time.fromisoformat(fields["expires"])
            event["expires_thai"] = fields["expires"]
            if fields["tv_price"] is not None:
                event["tv_price"] = str(number(fields["tv_price"]))
        entry, sl, tp, lots = (number(fields[key]) for key in ("entry", "sl", "tp", "lots"))
        planned = entry
        if fields.get("gap") is not None:
            gap = number(fields["gap"])
            planned = entry - gap if side == "BUY" else entry + gap
            event.update(gap=str(gap), planned_entry=str(planned))
        if not (sl < planned < tp if side == "BUY" else tp < planned < sl):
            raise ValueError("invalid stop prices")
        event.update(entry=str(entry), sl=str(sl), tp=str(tp), lots=str(lots))
        return event
    closed = EXIT.fullmatch(text)
    if closed:
        return {"stage": closed["reason"].replace(" ", "_") + "_HIT", "symbol": "XAUUSD",
                "closed": str(number(closed["closed"])), "result_r": closed["result"]}
    cancel = CANCEL.fullmatch(text)
    if cancel:
        return {"stage": "CANCEL", "symbol": "XAUUSD", "side": cancel["stop"].upper(),
                "entry": str(number(cancel["entry"]))}
    move = BREAKEVEN.fullmatch(text)
    if move:
        return {"stage": "BREAKEVEN", "symbol": "XAUUSD", "reached_r": str(number(move["reached"])),
                "move_sl_to": str(number(move["target"]))}
    raise ValueError("unrecognized PlanB message")


def parse_message(body):
    text = body.strip()
    if text.startswith('"') and text.endswith('"'):
        text = text[1:-1].strip()
    # Optional link to the original market Signal-ID or the PREP reference.
    lines = text.splitlines()
    if any(line.startswith("Ref-ID:") for line in lines):
        if (len(lines) < 3 or not re.fullmatch(r"Ref-ID: [A-Za-z0-9_.:/+-]{1,160}", lines[-2])
                or not lines[-1].startswith("Sent-At: ")):
            raise ValueError("invalid management metadata")
        stamp = datetime.fromisoformat(lines[-1][9:])
        event = parse_event("\n".join(lines[:-2]))
        if stamp.tzinfo is None or event["stage"] not in {"PREP", "FILLED", "CANCEL", "BREAKEVEN"}:
            raise ValueError("invalid management message")
        from signals import check_signal_time
        check_signal_time(stamp.timestamp())
        return dict(event, ref=lines[-2][8:], sent=stamp.timestamp())
    # A single call may contain both events for one bar. Parse the whole body before storing it.
    blocks = re.split(r"\r?\n(?:[ \t]*\r?\n)+", text)
    events = [parse_event(block) for block in blocks]
    if len(events) == 1:
        return events[0]
    stages = tuple(event["stage"] for event in events)
    if stages not in {("FILLED", "TAKE_PROFIT_HIT"), ("FILLED", "STOP_LOSS_HIT"),
                      ("BREAKEVEN", "BREAKEVEN_HIT")}:
        raise ValueError("unexpected PlanB event sequence")
    return {"stage": "SAME_BAR", "events": events}


def initialize(journal):
    with closing(journal.connect()) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS planb_receipts (
            id INTEGER PRIMARY KEY, received_utc REAL NOT NULL, event_json TEXT NOT NULL)""")


def parse_order_test(body, symbol):
    """A manually created Price Alert may append a one-use test ID and its UTC firing time."""
    lines = body.strip().splitlines()
    if not any(line.startswith("Test-ID:") for line in lines):
        return None
    if len(lines) < 3:
        raise ValueError("incomplete test metadata")
    key = re.fullmatch(r"Test-ID: ([0-9a-f]{32})", lines[-2])
    sent = re.fullmatch(r"Sent-At: (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)", lines[-1])
    if not key or not sent:
        raise ValueError("invalid test ID or UTC fire time")
    event = parse_message("\n".join(lines[:-2]))
    if event["stage"] != "SIGNAL":
        raise ValueError("expected one market signal")
    signal = Signal.parse(dict(signal_id=key[1], sent_at=sent[1], symbol=symbol,
                               **{k: event[k] for k in ("side", "entry", "lots", "sl", "tp")}),
                          symbol)
    # External JSON IDs cannot contain '@'. An ordinary alert cannot claim a test round.
    return replace(signal, signal_id="planb@" + signal.signal_id)


def received_market(event, symbol, version, received):
    """Only a complete, single PlanB SIGNAL with a known source qualifies.
    The local timestamp bounds queue age. It cannot prove when TradingView fired.
    """
    if (version not in VERSION_PATHS or event["stage"] != "SIGNAL"
            or event["symbol"] != "XAUUSD" or symbol != "GOLD"):
        raise ValueError("expected a versioned PlanB market alert")
    parsed = Signal.parse(dict(signal_id="local", symbol=symbol,
        sent_at=datetime.fromtimestamp(received, timezone.utc).isoformat(),
        **{k: event[k] for k in ("side", "entry", "lots", "sl", "tp")}), symbol)
    values = (parsed.symbol, parsed.side, parsed.entry, parsed.sl, parsed.tp, parsed.lots)
    fingerprint = hashlib.sha256("|".join(values).encode()).hexdigest()
    # '@' is forbidden in supplied IDs, so a managed Ref-ID cannot target this entry.
    key = f"market@{version}@local@{fingerprint}/{int(received) // BAR_SECONDS}"
    return replace(parsed, signal_id=key, sent=received)


def parse_market_alert(body, symbol):
    """A repeatable Market Alert must carry an event ID and original firing time."""
    lines = body.strip().splitlines()
    if not any(line.startswith("Signal-ID:") for line in lines):
        return None
    if len(lines) < 3 or not lines[-2].startswith("Signal-ID: ") or not lines[-1].startswith("Sent-At: "):
        raise ValueError("expected Signal-ID and Sent-At after the market signal")
    event = parse_message("\n".join(lines[:-2]))
    if event["stage"] != "SIGNAL":
        raise ValueError("expected one market signal")
    signal = Signal.parse(dict(signal_id=lines[-2][11:], sent_at=lines[-1][9:], symbol=symbol,
                               **{k: event[k] for k in ("side", "entry", "lots", "sl", "tp")}),
                          symbol)
    return replace(signal, signal_id="market@" + signal.signal_id)


def record(journal, event):
    # A receipt is not an instruction to trade, including on duplicate deliveries.
    with closing(journal.connect()) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("INSERT INTO planb_receipts(received_utc,event_json) VALUES (?,?)",
                         (time.time(), json.dumps(event, sort_keys=True)))
        journal.record_event(db, receipt=row.lastrowid)
        db.commit()
