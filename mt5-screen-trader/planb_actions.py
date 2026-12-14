"""Interpret PlanB against a single verified order. No broker connection or side effects."""
from dataclasses import dataclass
from decimal import Decimal

from planb import BAR_SECONDS, expiry_utc
from signals import number


@dataclass(frozen=True)
class Trade:
    account: str
    source: str
    ticket: int
    side: str
    entry: Decimal
    sl: Decimal
    tp: Decimal
    lots: Decimal
    status: str  # pending, open, expired, canceled, closed
    fill: Decimal | None = None
    position: int | None = None
    exit_reason: str = ""


@dataclass(frozen=True)
class Decision:
    action: str
    ticket: int | None = None
    reason: str = ""
    expires: int | None = None


def decide(message, trades, *, account, source, received, now, bar_seconds=BAR_SECONDS):
    """A chart claim alone cannot establish broker ownership, a fill or an exit."""
    events = message.get("events", [message])
    event, last = events[0], events[-1]
    stage = event["stage"]
    if not account or not source or any(e.get("symbol") != "XAUUSD" for e in events):
        return Decision("review", reason="wrong_source")
    if not -5 <= now - received <= 60:
        return Decision("skip", reason="stale")
    if stage in ("PREP", "SIGNAL"):
        if any(t.status not in ("canceled", "expired", "closed") for t in trades):
            return Decision("skip", reason="exposure")
        if stage == "PREP":
            try:
                expiry = expiry_utc(event["expires_thai"], received, now, bar_seconds)
            except ValueError:
                return Decision("skip", reason="expiry")
            return Decision("pending", expires=expiry)
        return Decision("market")

    if len(trades) != 1:
        return Decision("review", reason="no_unique_trade")
    trade, = trades
    if (not trade.ticket or (trade.account, trade.source) != (account, source)
            or event.get("side", trade.side) != trade.side):
        return Decision("review", reason="wrong_trade")
    if stage == "CANCEL":
        if trade.entry != number(event["entry"]):
            return Decision("review", reason="wrong_entry")
        if trade.status != "pending":
            return Decision("skip", reason="no_longer_pending")
        return Decision("cancel", trade.ticket)
    if stage == "FILLED":
        planned = number(event.get("planned_entry", event["entry"]))
        if (trade.status not in ("open", "closed") or not trade.fill or not trade.position
                or (planned, number(event["lots"]), number(event["tp"])) !=
                (trade.entry, trade.lots, trade.tp)):
            return Decision("review", reason="unconfirmed_fill")
        if len(events) == 1:
            return Decision("verify_fill", trade.ticket)
    if stage == "BREAKEVEN":
        target = number(event["move_sl_to"])
        if not trade.position or target != trade.fill:
            return Decision("review", reason="different_fill")
        if len(events) == 1:
            if trade.status != "open":
                return Decision("skip", reason="not_open")
            if trade.sl == target:
                return Decision("skip", reason="protected")
            if not (trade.sl < target < trade.tp if trade.side == "BUY" else trade.tp < target < trade.sl):
                return Decision("review", reason="weaker_stop")
            return Decision("protect", trade.position)
    # Combined messages are reconciled against the final state. Never move a
    # stop after a reported exit or submit a market order to force a close.
    if last["stage"] in ("TAKE_PROFIT_HIT", "STOP_LOSS_HIT", "BREAKEVEN_HIT"):
        if not trade.position or trade.status != "closed" or trade.exit_reason != last["stage"]:
            return Decision("review", reason="unconfirmed_exit")
        return Decision("verify_exit", trade.position)
    return Decision("review", reason="unknown_event")
