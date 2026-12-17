"""Portable ownership and follow-up policy. No broker, OS, or GUI calls."""
from dataclasses import dataclass
from decimal import Decimal
import json
import re

from planb import BAR_SECONDS
from signals import Signal, number


@dataclass(frozen=True)
class Binding:
    account: str
    tag: str
    ticket: int
    position: int
    source: str
    side: str
    lots: Decimal
    entry: Decimal | None
    sl: Decimal
    tp: Decimal
    received: float
    sent: float | None = None


def bindings(db, account):
    """Only terminal-confirmed tickets, never a comment or Alert alone."""
    records = {}
    for row in db.execute("""SELECT s.payload,s.note,s.updated,d.lots FROM desktop_submissions d
            JOIN signals s ON d.signal_id=s.id WHERE d.account_key=? AND s.status='filled'""", (account,)):
        payload, note, stamp, lots = row
        match = re.match(r"order=(\d+) deal=\d+ position=(\d+)\b", note)
        if not match:
            raise ValueError("unverified bot ticket")
        signal = Signal(**json.loads(payload))
        ticket, position = map(int, match.groups())
        records[signal.tag] = Binding(account, signal.tag, ticket, position,
            signal.signal_id.removeprefix("market@"), signal.side, number(lots),
            number(signal.entry) if signal.entry else None, number(signal.sl), number(signal.tp), stamp, signal.sent)
    for tag, ticket, payload, stamp in db.execute("""SELECT p.tag,p.note,r.event_json,r.received_utc
            FROM desktop_pending p JOIN planb_receipts r ON p.receipt=r.id
            WHERE p.account_key=? AND p.status='placed'""", (account,)):
        e = json.loads(payload)
        records[tag] = Binding(account, tag, int(ticket), 0, e.get("ref", ""), e["side"],
            number(e["lots"]), number(e["entry"]), number(e["sl"]), number(e["tp"]), stamp)
    return records


@dataclass(frozen=True)
class Item:
    kind: str  # pending or open
    ticket: int
    position: int
    tag: str
    manual: bool
    side: str
    lots: Decimal
    price: Decimal
    sl: Decimal
    tp: Decimal


def classify(items, records):
    """Only report verified ownership. A third-party EA is not a manual trade."""
    owned, manual = [], 0
    known_ids = {n for b in records.values() for n in (b.ticket, b.position) if n}
    for item in items:
        bound = records.get(item.tag)
        if not bound:
            if (not item.manual or item.tag.startswith("tv-") or item.ticket in known_ids
                    or item.position in known_ids):
                raise ValueError("unknown GOLD owner")
            manual += 1
            continue
        if (item.side != bound.side or item.lots != bound.lots or item.ticket <= 0
                or (item.kind == "pending" and (item.ticket != bound.ticket or bound.position
                                               or item.price != bound.entry))
                or (item.kind == "open" and item.position != (bound.position or bound.ticket))):
            raise ValueError("unverified bot ticket")
        owned.append((item, bound))
    return owned, manual


def management_target(items, records, ref):
    """Resolve exactly one source before validating its ticket, ignoring unrelated trades."""
    matches = [b for b in records.values() if ref and b.source == ref]
    if len(matches) != 1:
        raise ValueError("wrong management reference")
    binding = matches[0]
    ids = {binding.ticket, binding.position} - {0}
    candidates = [item for item in items if item.tag == binding.tag
                  or item.ticket in ids or item.position in ids]
    owned, _ = classify(candidates, {binding.tag: binding})
    if len(owned) != 1:
        raise ValueError("no unique bot ticket")
    return owned[0]


def follow_up(event, target, *, now, received, started):
    if event.get("symbol") != "XAUUSD":
        raise ValueError("no unique bot ticket")
    item, b = target
    if not started <= b.received <= received <= now + 5 or now - received > 60:
        raise ValueError("stale management alert")
    if (not event.get("ref") or event["ref"] != b.source
            or not b.received - 1 <= event["sent"] <= received + 5 or now - event["sent"] > 60):
        raise ValueError("wrong management reference")
    if item.tp != b.tp or item.sl != b.sl:
        raise ValueError("protective levels changed")
    if event["stage"] == "CANCEL":
        if (item.kind != "pending" or item.side != event["side"] or item.price != number(event["entry"])
                or int(b.received) // BAR_SECONDS != int(now) // BAR_SECONDS):
            raise ValueError("wrong pending ticket")
        return "cancel"
    if event["stage"] != "BREAKEVEN" or item.kind != "open":
        raise ValueError("wrong position")
    target = number(event["move_sl_to"])
    # Old PlanB has no source identifier. Never infer an SL from a different price.
    if target != item.price or not (item.sl < target < item.tp if item.side == "BUY"
                                    else item.tp < target < item.sl):
        raise ValueError("breakeven price mismatch")
    return "protect"
