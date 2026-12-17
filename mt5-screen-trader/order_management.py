"""MT5 adapter for the desktop worker. No new position can be opened by this module."""
from contextlib import closing
from dataclasses import asdict, replace
from decimal import Decimal
import json
import sqlite3
import time

from trade_policy import Item, bindings, classify, follow_up, management_target


def price(x):
    return Decimal(str(x))


def pending_review(path, account):
    """Read one account-scoped action without starting a terminal or creating a journal."""
    if not path.is_file() or not account:
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='management'").fetchone():
            return None
        row = db.execute("""SELECT receipt,action,note,tag FROM management WHERE account_key=?
            AND status IN ('submitting','uncertain') ORDER BY receipt LIMIT 1""", (account,)).fetchone()
        if not row:
            return None
        receipt, action, note, tag = row
        item = json.loads(note or "{}")
        if not item:
            # Older releases saved only the tag. Resolve it in the same account.
            binding = bindings(db, account).get(tag)
            if binding:
                item["ticket"] = binding.position or binding.ticket
        ticket = str(item.get("ticket", ""))
        tail = "••••" + ticket[-4:] if ticket.isdigit() else "ตรวจจากประวัติ"
        label = "CANCEL" if action == "cancel" else "BREAKEVEN"
        if action == "protect" and item.get("price"):
            label += f" • SL {price(item['price'])} • TP {price(item['tp'])}"
        return {"receipt": receipt, "label": f"{label} • ไม้ {tail}"}


def acknowledge_review(state, identity, review):
    """Owner acknowledgement only. Never turn an unknown result into broker confirmation."""
    from bot_status import inspect_state
    from mt5_worker import worker_lock
    from signals import Journal
    with worker_lock(state):
        current = inspect_state(state)
        if (not identity or not review or current.terminal.identity != identity or current.terminal.issue
                or current.mode not in ("stopped", "review") or current.health != "offline"
                or not current.stop_set or current.details.get("management_review") != review):
            raise ValueError("สถานะเปลี่ยน กรุณาตรวจ MT5 อีกครั้ง")
        with closing(Journal(state / "alerts.sqlite3").connect()) as db:
            if db.execute("""UPDATE management SET status='owner_reviewed' WHERE receipt=? AND account_key=?
                    AND status IN ('submitting','uncertain')""", (review["receipt"], identity)).rowcount != 1:
                raise ValueError("รายการเปลี่ยนแล้ว")
    return "บันทึกว่าเจ้าของตรวจแล้ว • บอทยังหยุดอยู่"


def read_book(api, broker, *, orders=None, positions=None):
    broker.account()
    # Reading pending first lets us detect ambiguous transitions during management.
    if orders is None:
        orders = api.orders_get(symbol=broker.symbol)
    if positions is None:
        positions = api.positions_get(symbol=broker.symbol)
    if orders is None or positions is None:
        raise ValueError("GOLD query failed")
    book = []
    for kind, rows in (("pending", orders), ("open", positions)):
        prefix = "ORDER" if kind == "pending" else "POSITION"
        manual = {getattr(api, prefix + "_REASON_" + s) for s in ("CLIENT", "MOBILE", "WEB")}
        for row in rows:
            if row.symbol != broker.symbol:
                raise ValueError("wrong GOLD book")
            if kind == "pending":
                side = {api.ORDER_TYPE_BUY_STOP: "BUY", api.ORDER_TYPE_SELL_STOP: "SELL"}.get(row.type, "")
                volume, identifier = row.volume_current, 0
            else:
                side = {api.POSITION_TYPE_BUY: "BUY", api.POSITION_TYPE_SELL: "SELL"}.get(row.type, "")
                volume, identifier = row.volume, row.identifier
            book.append(Item(kind, row.ticket, identifier, row.comment,
                             row.reason in manual and row.magic == 0, side, price(volume),
                             price(row.price_open), price(row.sl), price(row.tp)))
    broker.account()
    return book


class DesktopBook:
    def __init__(self, api, journal, broker, target, enabled):
        self.api, self.journal, self.broker = api, journal, broker
        self.account, self.enabled = target.identity, enabled
        self._display_key = None
        with closing(journal.connect()) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS management (
                receipt INTEGER PRIMARY KEY, account_key TEXT NOT NULL, tag TEXT,
                action TEXT, status TEXT NOT NULL, note TEXT NOT NULL,
                UNIQUE(account_key,tag,action))""")
            db.execute("CREATE INDEX IF NOT EXISTS management_status ON management(account_key,status)")
            db.execute("UPDATE management SET status='uncertain' WHERE account_key=? AND status='submitting'",
                       (self.account,))
            for row in db.execute("SELECT * FROM management WHERE account_key=? AND status='uncertain'",
                                  (self.account,)).fetchall():
                if not row["note"]:
                    raise RuntimeError("Check MT5 history for unconfirmed management action")
                saved = json.loads(row["note"])
                for field in ("price","lots","sl","tp"):
                    saved[field] = price(saved[field])
                item = Item(**saved)
                if item.tag != row["tag"] or not self._confirmed(item, row["action"]):
                    raise RuntimeError("Check MT5 history for unconfirmed management action")
                self.broker.account()
                db.execute("UPDATE management SET status=? WHERE receipt=? AND status='uncertain'",
                           ("canceled" if row["action"] == "cancel" else "protected", row["receipt"]))

    def check_entry(self):
        # Verify the account and book are readable. Other trades do not consume an alert.
        read_book(self.api, self.broker)

    def counts(self, orders, positions):
        items = read_book(self.api, self.broker, orders=orders, positions=positions)
        if not items:
            return 0, 0
        with closing(self.journal.connect()) as db:
            # Display only. The single worker updates counts between submissions.
            # Never authorize a management request from this cache.
            key = (self.account, db.execute("SELECT max(rowid) FROM desktop_submissions WHERE account_key=?",
                                            (self.account,)).fetchone()[0],
                   db.execute("SELECT max(receipt) FROM desktop_pending WHERE account_key=? AND status='placed'",
                              (self.account,)).fetchone()[0])
            if key != self._display_key:
                self._display_records = bindings(db, self.account)
                self._display_key = key
            owned, manual = classify(items, self._display_records)
            return len(owned), manual

    def _timed_target(self, target, event, received, started):
        # Filling the order can precede local journal completion. Only accept a
        # follow-up in that gap with exact MT5 entry evidence on the same clock.
        item, binding = target
        if (event.get("stage") != "BREAKEVEN" or item.kind != "open" or not binding.position
                or binding.sent is None or binding.received <= received):
            return target
        self.broker.account()
        entries = [d for d in self.api.history_deals_get(position=item.position) or ()
                   if d.entry == self.api.DEAL_ENTRY_IN]
        if not entries or sum(price(d.volume) for d in entries) != item.lots:
            raise ValueError("unverified bot ticket")
        for d in entries:
            if (d.order != binding.ticket or d.comment != binding.tag or d.position_id != item.position
                    or d.symbol != self.broker.symbol or not getattr(d, "time_msc", None)
                    or not started <= binding.sent <= d.time_msc / 1000 <= received <= binding.received
                    or d.time_msc / 1000 > event["sent"]):
                raise ValueError("stale management alert")
        return item, replace(binding, received=max(d.time_msc for d in entries) / 1000)

    def _request(self, item, binding, action):
        api = self.api
        info = api.terminal_info()
        account = self.broker.account()
        if not (info and info.trade_allowed and not info.tradeapi_disabled and account.trade_expert):
            raise ValueError("management API unavailable")
        if action == "cancel":
            active = api.orders_get(ticket=item.ticket)
            if (not active or len(active) != 1 or active[0].state != api.ORDER_STATE_PLACED
                    or active[0].comment != binding.tag or active[0].ticket != binding.ticket
                    or price(active[0].volume_initial) != binding.lots):
                raise ValueError("wrong pending ticket")
            return dict(action=api.TRADE_ACTION_REMOVE, order=item.ticket, symbol=self.broker.symbol)
        deals = api.history_deals_get(position=item.position)
        entries = [d for d in deals or () if d.entry == api.DEAL_ENTRY_IN]
        if (not entries or any(d.order != binding.ticket or d.comment != binding.tag
                               or d.position_id != item.position or d.symbol != self.broker.symbol
                               for d in entries) or sum(price(d.volume) for d in entries) != item.lots):
            raise ValueError("unverified bot ticket")
        return dict(action=api.TRADE_ACTION_SLTP, position=item.ticket, symbol=self.broker.symbol,
                    sl=float(item.price), tp=float(item.tp))

    def _confirmed(self, item, action):
        self.broker.account()
        api = self.api
        if action == "cancel":
            history = api.history_orders_get(ticket=item.ticket)
            return (api.orders_get(ticket=item.ticket) == () and history and len(history) == 1
                    and history[0].ticket == item.ticket and history[0].comment == item.tag
                    and history[0].symbol == self.broker.symbol and history[0].state == api.ORDER_STATE_CANCELED)
        active = api.positions_get(ticket=item.ticket)
        return (active and len(active) == 1 and active[0].ticket == item.ticket
                and active[0].symbol == self.broker.symbol and active[0].identifier == item.position
                and active[0].comment == item.tag and price(active[0].sl) == item.price
                and price(active[0].tp) == item.tp)

    def handle(self, db, row, event, started, stopped):
        receipt = row["id"]
        if not self.enabled:
            return
        dispatched = False
        try:
            records = bindings(db, self.account)
            def current_target():
                target = management_target(read_book(self.api, self.broker), records, event.get("ref"))
                return self._timed_target(target, event, row["received_utc"], started)
            target = current_target()
            def decide():
                return follow_up(event, target, now=time.time(), received=row["received_utc"], started=started)
            action = decide()
            item, binding = target
            request = self._request(item, binding, action)
            checked = self.api.order_check(request)
            if checked is None or checked.retcode != 0:
                raise ValueError("management check failed")
            if current_target() != target or stopped() or decide() != action:
                raise ValueError("management target changed")
            if db.execute("""INSERT OR IGNORE INTO management VALUES(?,?,?,?,'submitting',?)""",
                          (receipt, self.account, item.tag, action, json.dumps(asdict(item), default=str))).rowcount != 1:
                raise ValueError("duplicate management alert")
            if stopped() or self._request(item, binding, action) != request:
                raise ValueError("worker stopped")
            if current_target() != target or stopped() or decide() != action:
                raise ValueError("management target changed")
            dispatched = True
            result = self.api.order_send(request)
            if not result or result.retcode != self.api.TRADE_RETCODE_DONE:
                raise RuntimeError("management outcome unknown")
            deadline = time.monotonic() + 4
            while not self._confirmed(item, action):
                if time.monotonic() >= deadline:
                    raise RuntimeError("management outcome unknown")
                time.sleep(.15)
            self.broker.account()
            db.execute("UPDATE management SET status=? WHERE receipt=?",
                       ("canceled" if action == "cancel" else "protected", receipt))
        except Exception as exc:
            if dispatched:
                db.execute("UPDATE management SET status='uncertain' WHERE receipt=?", (receipt,))
                raise RuntimeError("Check MT5 for unconfirmed management action") from exc
            db.execute("""INSERT INTO management VALUES(?,?,NULL,NULL,'skipped',?)
                ON CONFLICT(receipt) DO UPDATE SET status='skipped',note=excluded.note
                WHERE management.status='submitting'""", (receipt, self.account, str(exc)[:180]))
