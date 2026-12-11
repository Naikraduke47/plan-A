"""Compare a market-entry signal with the executable quote, in broker points."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


DEFAULT_MAX_ADVERSE_POINTS = Decimal("150")


def points_limit(value):
    try:
        limit = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("point limit must be a finite non-negative number") from exc
    if not limit.is_finite() or limit < 0:
        raise ValueError("point limit must be a finite non-negative number")
    return limit


@dataclass(frozen=True)
class EntryPrice:
    executable: Decimal
    adverse_points: Decimal
    spread_points: Decimal

    @classmethod
    def compare(cls, side, entry, bid, ask, point):
        if entry is None:
            raise ValueError("entry reference is required for the price check")
        reference, bid, ask, point = (Decimal(str(v)) for v in (entry, bid, ask, point))
        if not all(n.is_finite() and n > 0 for n in (reference, bid, ask, point)) or bid > ask:
            raise ValueError("invalid quote, point size or entry reference")
        if side == "BUY":
            executable, difference = ask, ask - reference
        elif side == "SELL":
            executable, difference = bid, reference - bid
        else:
            raise ValueError("expected BUY or SELL")
        return cls(executable, max(Decimal(0), difference) / point, (ask - bid) / point)

    def check(self, maximum):
        limit = points_limit(maximum)
        note = (f"quote={self.executable:f} adverse_points={self.adverse_points:f} "
                f"limit={limit:f} spread_points={self.spread_points:f}")
        if self.adverse_points > limit:
            raise ValueError("entry price moved beyond limit: " + note)
        return note
