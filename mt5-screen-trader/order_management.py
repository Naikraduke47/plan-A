"""MT5 adapter for the desktop worker. No new position can be opened by this module."""
from contextlib import closing
from decimal import Decimal
import time

from trade_policy import Item, bindings, classify, follow_up, require_free


def price(x):
    return Decimal(str(x))


def read_book(api, broker, *, orders=None, positions=None):
    broker.account()
    # Pending first: if it fills between snapshots, never mistake the transition for a free slot.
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
        with closing(journal.connect()) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS management (
                receipt INTEGER PRIMARY KEY, account_key TEXT NOT NULL, tag TEXT,
                action TEXT, status TEXT NOT NULL, note TEXT NOT NULL,
                UNIQUE(account_key,tag,action))""")
            if db.execute("SELECT 1 FROM management WHERE status='submitting'").fetchone():
                db.execute("UPDATE management SET status='uncertain' WHERE status='submitting'")
                raise RuntimeError("Check MT5 history for unconfirmed management action")

    def check_entry(self):
        with closing(self.journal.connect()) as db:
            book = read_book(self.api, self.broker)
            if book:
                require_free(book, bindings(db, self.account))

    def counts(self, orders, positions):
        with closing(self.journal.connect()) as db:
            items = read_book(self.api, self.broker, orders=orders, positions=positions)
            owned, manual = classify(items, bindings(db, self.account))
            return len(owned), manual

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
        return (active and len(active) == 1 and active[0].identifier == item.position
                and active[0].comment == item.tag and price(active[0].sl) == item.price
                and price(active[0].tp) == item.tp)

    def handle(self, db, row, event, started, stopped):
        receipt = row["id"]
        if not self.enabled:
            return
        dispatched = False
        try:
            records = bindings(db, self.account)
            owned, _ = classify(read_book(self.api, self.broker), records)
            def decide():
                return follow_up(event, owned, now=time.time(), received=row["received_utc"], started=started)
            action = decide()
            item, binding = owned[0]
            if any(b.tag != binding.tag and b.source == binding.source for b in records.values()):
                raise ValueError("wrong management reference")
            request = self._request(item, binding, action)
            checked = self.api.order_check(request)
            if checked is None or checked.retcode != 0:
                raise ValueError("management check failed")
            again, _ = classify(read_book(self.api, self.broker), records)
            if again != owned or decide() != action or stopped():
                raise ValueError("management target changed")
            if db.execute("""INSERT OR IGNORE INTO management VALUES(?,?,?,?,'submitting','')""",
                          (receipt, self.account, item.tag, action)).rowcount != 1:
                raise ValueError("duplicate management alert")
            if stopped() or self._request(item, binding, action) != request:
                raise ValueError("worker stopped")
            final, _ = classify(read_book(self.api, self.broker), records)
            if final != owned or decide() != action or stopped():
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
