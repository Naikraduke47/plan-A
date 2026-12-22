"""One-shot demo Market alternative to a price-blocked, never-sent PlanB stop."""
from dataclasses import asdict, dataclass, replace
import json
import time

import planb
from entry_price import DEFAULT_MAX_ADVERSE_POINTS, EntryPrice
from mt5_screen import OrderForm, dec, ensure, mt5
from signals import Signal, number

MAX_TRIGGER_AGE = 5


@dataclass
class Watch:
    receipt: int
    event: dict
    pending: Signal
    expiry: int
    last_tick: int
    recovery_only: bool
    last_poll: float


def market_state(db, broker, source):
    """A chart receipt never substitutes for a broker-confirmed Market deal."""
    row = db.execute("""SELECT s.status,s.payload FROM desktop_events e
        JOIN signals s ON s.id=e.signal_id WHERE e.receipt=? AND e.account_key=?""",
        (source["receipt"], source["account_key"])).fetchone()
    if not row or row["status"] != "filled":
        return "unsent" if row and row["status"] == "skipped" else "unverified"
    try:
        signal = Signal(**json.loads(row["payload"]))
        evidence = broker.confirm(signal)
        broker.account()
        return "market_filled" if evidence else "unverified"
    except Exception:
        return "unverified"


def fresh_tick(tick):
    ensure(tick and tick.bid > 0 and tick.ask >= tick.bid and tick.time_msc > 0, "invalid broker quote")
    # MT5 wall time can have a different UTC offset. Reject delayed or future ticks.
    delta = time.time() - tick.time_msc / 1000
    offset = round(delta / 900) * 900
    ensure(abs(offset) <= 14 * 3600 and -1 <= delta - offset <= 2, "no recent quote update observed")


def crossed(signal, tick):
    return (dec(tick.ask) >= number(signal.entry) if signal.side == "BUY"
            else dec(tick.bid) <= number(signal.entry))


def limit_for(signal, info):
    entry, sl, tp = map(number, (signal.entry, signal.sl, signal.tp))
    ensure(info and info.point > 0 and info.trade_tick_size > 0, "invalid broker quote")
    step = dec(info.trade_tick_size)
    ensure(all(x % step == 0 for x in (entry, sl, tp)), "price off tick grid")
    ensure(sl < entry < tp if signal.side == "BUY" else tp < entry < sl, "invalid SL/TP distances")
    # Bound both the increase in planned loss distance and the reduction in reward.
    return min(DEFAULT_MAX_ADVERSE_POINTS, min(abs(entry-sl), abs(entry-tp)) / (10 * dec(info.point)))


def check_quote(signal, tick, comparison, limit):
    fresh_tick(tick)
    ensure(crossed(signal, tick), "fallback retraced")
    ensure(comparison.spread_points <= limit, "fallback spread")
    ensure(comparison.adverse_points <= limit, "fallback beyond limit")


def no_broker_evidence(broker, tags, since):
    broker.account()
    start, end = int(since) - 86400, int(time.time()) + 86400
    for rows in (mt5.orders_get(symbol=broker.symbol), mt5.positions_get(symbol=broker.symbol),
                 mt5.history_orders_get(start, end, group=broker.symbol),
                 mt5.history_deals_get(start, end, group=broker.symbol)):
        ensure(rows is not None, "GOLD query failed")
        ensure(not any(row.comment in tags for row in rows), "fallback existing ticket")
    broker.account()


class StopFallback:
    def __init__(self, journal, broker, started, target, source_prep):
        ensure(target.account_type == "demo", "Virtual Stop requires demo account")
        self.journal, self.broker, self.started = journal, broker, started
        self.target, self.source_prep = target, source_prep
        self.watches = {}

    def arm(self, db, row, event, signal, trace, recovery_only):
        tick = getattr(trace, "tick_msc", None)
        if type(tick) is not int or tick <= 0 or "last" not in trace.data or len(self.watches) >= 16:
            return False
        try:
            expiry = planb.expiry_utc(event["expires_thai"], signal.sent, time.time())
            initial_bid, initial_ask, _ = trace.data["last"]
            low, high = sorted((number(signal.sl), number(signal.tp)))
            ensure(low < dec(initial_bid) <= dec(initial_ask) < high, "fallback exit price")
        except ValueError:
            return False
        status = "recoverable" if recovery_only else "watching"
        if db.execute("""UPDATE desktop_pending SET status=? WHERE tag=? AND account_key=?
                         AND status='skipped' AND receipt=?""",
                      (status, signal.tag, self.target.identity, row["id"])).rowcount != 1:
            return False
        self.watches[row["id"]] = Watch(row["id"], event, signal, expiry, tick, recovery_only, time.monotonic())
        return True

    def check_events(self, db, watch):
        """Read through the latest receipt, even when the worker has not polled it yet."""
        ensure(time.time() < watch.expiry, "late PREP")
        rows = db.execute("SELECT * FROM planb_receipts WHERE id>? ORDER BY id LIMIT 65",
                          (watch.receipt,)).fetchall()
        ensure(len(rows) <= 64, "pending backlog")
        filled = None
        for row in rows:
            later = json.loads(row["event_json"])
            if later.get("version") and watch.event.get("version") and later["version"] != watch.event["version"]:
                continue
            stage = later["stage"]
            ref = later.get("ref")
            if ref and watch.event.get("ref") and ref != watch.event["ref"]:
                continue
            if stage in ("SAME_BAR", "TAKE_PROFIT_HIT", "STOP_LOSS_HIT", "BREAKEVEN_HIT", "BREAKEVEN"):
                raise ValueError("fallback exit alert")
            if stage not in ("FILLED", "CANCEL"):
                continue
            if not (ref and ref == watch.event.get("ref")) and (
                    later["side"] != watch.pending.side or
                    number(later.get("planned_entry", later["entry"])) != number(watch.pending.entry)):
                continue
            ensure(stage != "CANCEL", "pending superseded by CANCEL")
            source, _ = self.source_prep(db, self.target.identity, self.started, row, later)
            ensure(source and source["receipt"] == watch.receipt, "fallback ambiguous")
            if filled is None:
                filled = row["received_utc"]
        return filled

    def claim(self, db, watch, signal, method):
        # No new desktop event and no replayable queue. Both paths consume the same PREP.
        db.execute("BEGIN IMMEDIATE")
        try:
            ensure(self.journal.worker_mode(db) == "demo", "service mode changed")
            if signal.signal_id.startswith(("market@v2@local@", "market@v3@local@")):
                ensure(self.journal._local_duplicate(db, signal) is None, "fallback existing ticket")
            ensure(not db.execute("""SELECT 1 FROM signals WHERE status IN ('preparing','submitting','uncertain')
                OR id IN (?,?) LIMIT 1""", (signal.signal_id, signal.signal_id.removeprefix("market@"))).fetchone(),
                "fallback existing ticket")
            ensure(not db.execute("SELECT 1 FROM desktop_pending WHERE status='submitting'").fetchone(),
                   "unconfirmed submission")
            ensure(db.execute("""UPDATE desktop_pending SET status='fallback',note=?
                WHERE tag=? AND account_key=? AND receipt=? AND status IN ('watching','recoverable')""",
                (method, watch.pending.tag, self.target.identity, watch.receipt)).rowcount == 1, "fallback existing ticket")
            ensure(db.execute("""UPDATE desktop_events SET signal_id=? WHERE receipt=? AND account_key=?
                AND signal_id IS NULL AND session=(SELECT session FROM desktop_session WHERE id=1 AND state='running'
                AND started=? AND json_extract(details,'$.account_key')=?)""",
                (signal.signal_id, watch.receipt, self.target.identity, self.started, self.target.identity)).rowcount == 1,
                "old worker session")
            db.execute("INSERT INTO signals VALUES(?,?,'demo','preparing','',?)",
                       (signal.signal_id, json.dumps(asdict(signal), sort_keys=True), time.time()))
            db.commit()
        except Exception:
            db.rollback()
            raise

    def advance(self, db, stopped, target):
        for receipt, watch in list(self.watches.items()):
            if stopped():
                return
            try:
                ensure(target == self.target, "account changed")
                ensure(time.monotonic() - watch.last_poll <= 5, "fallback interrupted")
                watch.last_poll = time.monotonic()
                filled = self.check_events(db, watch)
                if filled is not None:
                    ensure(0 <= time.time() - filled < MAX_TRIGGER_AGE, "fallback interrupted")
                tick = mt5.symbol_info_tick(self.broker.symbol)
                fresh_tick(tick)
                ensure(tick.time_msc >= watch.last_tick, "no recent quote update observed")
                if tick.time_msc == watch.last_tick:
                    continue
                watch.last_tick = tick.time_msc
                sig = watch.pending
                low, high = sorted((number(sig.sl), number(sig.tp)))
                ensure(low < dec(tick.bid) <= dec(tick.ask) < high, "fallback exit price")
                if not crossed(sig, tick):
                    continue
                info = mt5.symbol_info(self.broker.symbol)
                limit = limit_for(sig, info)
                comparison = EntryPrice.compare(sig.side, sig.entry, tick.bid, tick.ask, info.point)
                check_quote(sig, tick, comparison, limit)
                if watch.recovery_only and filled is None:
                    continue
                self.dispatch(db, watch, tick, filled, limit, stopped)
                self.refresh_notice(db, receipt)
                del self.watches[receipt]
                return
            except ValueError as exc:
                db.execute("""UPDATE desktop_pending SET status='skipped',note=? WHERE tag=?
                           AND status IN ('watching','recoverable')""", (str(exc), watch.pending.tag))
                self.refresh_notice(db, receipt)
                del self.watches[receipt]

    def refresh_notice(self, db, receipt):
        # A FILLED can precede the next tick. Refresh that already-visible notice.
        key = (self.target.identity, receipt)
        if not db.execute("SELECT 1 FROM pending_followups WHERE account_key=? AND prep=? AND state='watch'", key).fetchone():
            return
        source = db.execute("SELECT * FROM desktop_pending WHERE account_key=? AND receipt=?", key).fetchone()
        state = "unsent" if source["status"] == "skipped" else market_state(db, self.broker, source)
        db.execute("""UPDATE pending_followups SET state=?,checked=?
                   WHERE account_key=? AND prep=? AND state='watch'""", (state, time.time(), *key))

    def dispatch(self, db, watch, tick, filled, limit, stopped):
        from mt5_worker import process
        from demo_target import local_target
        event = watch.event
        now = time.time()
        trigger = now if filled is None else filled
        ensure(0 <= now - trigger < MAX_TRIGGER_AGE, "fallback interrupted")
        if event.get("ref"):
            sid = "market@" + event["ref"]
        elif event.get("version"):
            sid = planb.received_market(dict(event, stage="SIGNAL"), "GOLD", event["version"],
                                        watch.pending.sent).signal_id
        else:
            sid = "market@virtual@" + watch.pending.tag
        signal = replace(watch.pending, signal_id=sid, sent=trigger)
        tags = {signal.tag, watch.pending.tag}
        method = "virtual" if filled is None else "recovery"
        deadline = time.monotonic() + MAX_TRIGGER_AGE - (now - trigger)

        def halted():
            if stopped():
                return True
            ensure(local_target() == self.target, "account changed")
            ensure(self.journal.worker_mode(db) == "demo", "service mode changed")
            self.check_events(db, watch)
            ensure(time.monotonic() < deadline and 0 <= time.time() - trigger < MAX_TRIGGER_AGE, "fallback interrupted")
            return False

        def guard(quote, comparison):
            ensure(quote.time_msc >= tick.time_msc, "no recent quote update observed")
            check_quote(signal, quote, comparison, limit)
            no_broker_evidence(self.broker, tags, watch.pending.sent)
            # History may have taken time. Authorize only against a still-valid quote.
            latest, point = self.broker.validate(signal)
            ensure(latest.time_msc >= quote.time_msc, "no recent quote update observed")
            current = EntryPrice.compare(signal.side, signal.entry, latest.bid, latest.ask, point)
            check_quote(signal, latest, current, limit)
            return current

        no_broker_evidence(self.broker, tags, watch.pending.sent)
        ensure(not halted(), "worker stopped")
        self.claim(db, watch, signal, method)
        process(self.journal, signal, "demo", self.broker, OrderForm, halted,
                max_adverse_points=limit, desktop_target=self.target, entry_guard=guard)
        if self.journal.uncertain():
            raise RuntimeError("unconfirmed submission")
