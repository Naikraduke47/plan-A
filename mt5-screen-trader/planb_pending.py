"""Handle fresh M3 PREP alerts in a user-started session, with broker-side expiration."""
from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3
import time
import os

if os.environ.get("NONG_ZUUS_MAC") == "1":
    from wine_controls import ComboBoxWrapper
else:
    from pywinauto.controls.win32_controls import ComboBoxWrapper
import win32con
import win32gui

import planb
import mt5_labels as labels
from demo_target import local_target
from mt5_screen import checked_button, FIELD_IDS, OrderForm, Desktop, dec, ensure, mt5
from planb_demo_check import BAR_SECONDS, StopCrossed, StopTooClose, expiry_utc, pending_request
from stop_fallback import StopFallback, market_state
from signals import Signal, check_signal_time, number


def setup_levels(event):
    return tuple(format(number(event[k]).normalize(), "f") for k in ("entry", "sl", "tp", "lots"))


class PendingTrace:
    """Times relative to local receipt. The receiver itself has no MT5 connection."""
    def __init__(self, received):
        self.start = time.monotonic()
        self.delay = max(0, time.time() - received)
        self.data = {"worker_ms": self.elapsed(), "rechecks": 0}

    def elapsed(self):
        return round((self.delay + time.monotonic() - self.start) * 1000)

    def observe(self, tick):
        if "first" not in self.data:
            self.data["first"] = [str(tick.bid), str(tick.ask), self.elapsed()]

    def record(self, tick, info):
        self.observe(tick)
        self.tick_msc = getattr(tick, "time_msc", None) if info else None
        if info:
            self.data.update(last=[str(tick.bid), str(tick.ask), self.elapsed()],
                             point=str(info.point), minimum=info.trade_stops_level)
            if "initial" not in self.data:
                self.data["initial"] = self.data["last"]

    def save(self, db, account, receipt):
        # Never wait on the ingress writer or change the dispatch outcome for diagnostics.
        try:
            db.execute("PRAGMA busy_timeout=0")
            db.execute("INSERT INTO pending_diagnostics VALUES(?,?,?)",
                       (account, receipt, json.dumps(self.data)))
        except sqlite3.Error:
            pass
        finally:
            db.execute("PRAGMA busy_timeout=1000")


def same_setup(prep, later):
    if later.get("ref") and prep.get("ref") and later["ref"] != prep["ref"]:
        return False
    return (later["side"] == prep["side"] and
            number(later.get("planned_entry", later["entry"])) == number(prep["entry"]))


def check_followups(db, receipt, event, *, allow_fill_check=False):
    """Look ahead without consuming the management queue or authorizing any action."""
    rows = db.execute("SELECT event_json FROM planb_receipts WHERE id>? ORDER BY id LIMIT 65",
                      (receipt,)).fetchall()
    ensure(len(rows) <= 64, "pending backlog")
    for row in rows:
        later = json.loads(row[0])
        if later.get("version") and event.get("version") and later["version"] != event["version"]:
            continue
        for item in later.get("events", [later]):
            if item["stage"] not in ("CANCEL", "FILLED"):
                continue
            if allow_fill_check and later["stage"] == "FILLED":
                # Only inspect the price. Never open a Stop form after a chart fill.
                continue
            if same_setup(event, item) or (item.get("ref") and item["ref"] == event.get("ref")):
                raise ValueError("pending superseded by " + item["stage"])


def source_prep(db, account, started, row, event):
    """A chart alert is evidence only about a unique PREP in this session."""
    item = event["events"][0] if event["stage"] == "SAME_BAR" else event
    received = row["received_utc"]
    matches = []
    for prior in db.execute("""SELECT p.*,r.event_json,r.received_utc FROM planb_receipts r
            JOIN desktop_pending p ON p.receipt=r.id WHERE p.account_key=? AND r.id<?
            AND r.received_utc BETWEEN ? AND ? AND p.note NOT LIKE 'duplicate PREP%'""",
            (account, row["id"], max(started, received - BAR_SECONDS - 60), received)):
        prep = json.loads(prior["event_json"])
        close = (int(prior["received_utc"]) // BAR_SECONDS + 1) * BAR_SECONDS
        if (received > close + 60 or prep.get("version") != event.get("version")
                or (item.get("ref") and item["ref"] != prep.get("ref")) or not same_setup(prep, item)):
            continue
        if item["stage"] == "FILLED" and any(number(item[k]) != number(prep[k]) for k in ("sl","tp","lots")):
            continue
        matches.append(prior)
    if not matches:
        return None, "missing"
    if len(matches) > 1:
        return None, "ambiguous"
    source = matches[0]
    if source["status"] in ("watching", "recoverable"):
        return source, "watch"
    if source["status"] == "skipped":
        return source, "unsent"
    return source, "check" if source["status"] == "placed" else "unverified"


def ticket_state(api, broker, source):
    """Read the broker ticket bound at placement. Never infer a fill from a flat book."""
    ticket = int(source["note"])
    if ticket <= 0:
        return "unverified"
    prep = json.loads(source["event_json"])
    broker.account()
    active = api.orders_get(ticket=ticket)
    if active is None:
        return "unverified"
    rows = active or api.history_orders_get(ticket=ticket)
    if not rows or len(rows) != 1:
        return "unverified"
    order = rows[0]
    lots = number(prep["lots"])
    expected = api.ORDER_TYPE_BUY_STOP if prep["side"] == "BUY" else api.ORDER_TYPE_SELL_STOP
    if (order.ticket != ticket or order.comment != source["tag"] or order.symbol != broker.symbol
            or order.type != expected or dec(order.volume_initial) != lots
            or dec(order.price_open) != number(prep["entry"])):
        return "unverified"
    if order.state == api.ORDER_STATE_PARTIAL or (order.state != api.ORDER_STATE_FILLED
            and 0 < dec(order.volume_current) < lots):
        return "partial"
    if active:
        return "waiting" if order.state == api.ORDER_STATE_PLACED else "unverified"
    if order.state != api.ORDER_STATE_FILLED:
        if order.position_id or dec(order.volume_current) != lots:
            return "unverified"
        return {api.ORDER_STATE_CANCELED: "canceled", api.ORDER_STATE_EXPIRED: "expired",
                api.ORDER_STATE_REJECTED: "failed"}.get(order.state, "unverified")
    if not order.position_id:
        return "unverified"
    deals = api.history_deals_get(position=order.position_id)
    positions = api.positions_get(symbol=broker.symbol)
    if not deals or positions is None or any(d.position_id != order.position_id
                                            or d.symbol != broker.symbol for d in deals):
        return "unverified"
    entries = [d for d in deals if d.entry == api.DEAL_ENTRY_IN]
    if not entries or any(d.order != ticket for d in entries) or sum(dec(d.volume) for d in entries) != lots:
        return "unverified"
    exits = sum(dec(d.volume) for d in deals if d.entry in (api.DEAL_ENTRY_OUT, api.DEAL_ENTRY_OUT_BY))
    opened = [p for p in positions if p.identifier == order.position_id and p.symbol == broker.symbol]
    if not opened and exits == lots:
        return "closed"
    if len(opened) == 1 and dec(opened[0].volume) == lots - exits:
        return "open"
    return "unverified"


def mixed_delivery(db, account, bar, event):
    """Identical PREP with and without Ref-ID is ambiguous. Keep independent IDs distinct."""
    rows = db.execute("""SELECT r.event_json FROM desktop_pending p
        JOIN planb_receipts r ON r.id=p.receipt
        WHERE p.account_key=? AND p.status IN ('placed','submitting','preparing','watching','recoverable','fallback')
          AND r.received_utc>=? AND r.received_utc<?""", (account, bar, bar + BAR_SECONDS))
    for row in rows:
        prior = json.loads(row[0])
        if (prior.get("version") == event.get("version")
                and bool(prior.get('ref')) != bool(event.get('ref'))
                and prior['side'] == event['side'] and prior['symbol'] == event['symbol']
                and setup_levels(prior) == setup_levels(event)):
            return True
    return False


class StopForm(OrderForm):
    def stop_fields(self):
        # Market and Stop tabs reuse control IDs but have distinct edit handles.
        dlg = Desktop(backend="uia").window(handle=self.dialog)
        fields = {key: dlg.child_window(auto_id=str(cid), control_type="Edit",
                                        visible_only=True).wrapper_object()
                  for key, cid in {**FIELD_IDS, "entry": 10424}.items()}
        fields["tag"] = dlg.child_window(auto_id="10339", control_type="ComboBox", visible_only=True).child_window(
            auto_id="1001", control_type="Edit", visible_only=True).wrapper_object()
        ensure(all(win32gui.IsWindowVisible(f.handle) and win32gui.IsChild(self.dialog, f.handle)
                   and f.is_enabled() for f in fields.values()), "pending fields unavailable")
        ensure(fields["symbol"].get_value().split(",")[0] == self.symbol, "pending symbol changed")
        return fields

    def setup_stop(self, signal, expiration):
        dlg = Desktop(backend="uia").window(handle=self.dialog)
        self.guard()
        tab, _ = checked_button(dlg, self.dialog, 11118)
        tab.invoke()
        self.original = {}
        self.controls = self.stop_fields()
        self.original = {k: self.controls[k].get_value() for k in ("lots", "sl", "tp", "tag", "entry")}
        self.limit_price = dlg.child_window(auto_id="10342", control_type="Edit").wrapper_object()
        self.expiration_box = ComboBoxWrapper(dlg.child_window(auto_id="10360", control_type="ComboBox").wrapper_object().handle)
        self.expiration_label = labels.expiration(self.expiration_box.item_texts())
        self.expiration_box.select(self.expiration_label)
        self.date_field = dlg.child_window(auto_id="10363", class_name="MQDateTimeCtrlEx").wrapper_object()
        self.change_expiration(expiration)
        self.write_field("entry", signal.entry)
        self.fill(signal)
        ensure(signal.side in ("BUY", "SELL"), "unexpected stop side")
        self.submit_id = 11135 if signal.side == "BUY" else 11134
        button, self.label = checked_button(dlg, self.dialog, self.submit_id)
        self.submit = button.handle
        # Commit the final edit, then verify the independently rendered order parameters.
        self.focus(self.controls["entry"].handle)

    def focus(self, hwnd):
        win32gui.SendMessageTimeout(self.dialog, win32con.WM_NEXTDLGCTL, hwnd, 1, win32con.SMTO_ABORTIFHUNG, 1000)

    def change_expiration(self, expiration):
        target = datetime.fromtimestamp(expiration, timezone.utc).replace(tzinfo=None)
        field = self.date_field
        self.focus(field.handle)

        def press(key):
            for message in (win32con.WM_KEYDOWN, win32con.WM_KEYUP):
                win32gui.SendMessageTimeout(field.handle, message, key, 1, win32con.SMTO_ABORTIFHUNG, 500)

        def parts():
            date = datetime.strptime(field.window_text(), "%d.%m.%y %H:%M")
            return [date.year, date.month, date.day, date.hour, date.minute]

        wanted = [target.year, target.month, target.day, target.hour, target.minute]
        # This is MT5's segmented date control. Determine the selected part from its
        # displayed change instead of depending on its initial caret position or locale order.
        for _ in range(10):
            before = parts()
            if before == wanted:
                return
            press(win32con.VK_UP)
            after = parts()
            press(win32con.VK_DOWN)
            ensure(parts() == before, "expiration control did not reverse selection")
            changed = [i for i in range(5) if before[i] != after[i]]
            if len(changed) == 1:
                i = changed[0]
                diff = wanted[i] - before[i]
                ensure(abs(diff) < 60, "unexpected default expiration")
                for _ in range(abs(diff)):
                    press(win32con.VK_UP if diff > 0 else win32con.VK_DOWN)
            press(win32con.VK_RIGHT)
        ensure(parts() == wanted, "expiration readback differs")

    def verify_stop(self, signal, expiration):
        self.guard()
        current = self.stop_fields()
        ensure(all(f.handle == self.controls[k].handle for k, f in current.items()), "pending tab changed")
        ensure(self.controls["entry"].is_enabled() and self.controls["entry"].is_visible()
               and not self.limit_price.is_enabled(), "unexpected pending order type")
        ensure(self.expiration_box.selected_text() == self.expiration_label and self.date_field.is_enabled()
               and self.date_field.window_text() == datetime.fromtimestamp(expiration, timezone.utc).strftime("%d.%m.%y %H:%M"),
               "pending expiration readback differs")
        for key in ("entry", "lots", "sl", "tp"):
            ensure(dec(current[key].get_value()) == dec(getattr(signal, key)), f"pending {key} readback differs")
        ensure(current["tag"].get_value() == signal.tag, "comment readback differs")
        ensure(win32gui.IsChild(self.dialog, self.submit) and win32gui.GetDlgCtrlID(self.submit) == self.submit_id
               and win32gui.GetWindowText(self.submit) == self.label and win32gui.IsWindowVisible(self.submit)
               and win32gui.IsWindowEnabled(self.submit), "wrong or disabled stop button")


def matching_order(broker, tag, req):
    broker.account()
    active = mt5.orders_get(symbol=broker.symbol)
    history = mt5.history_orders_get(req["expiration"] - 86400, req["expiration"] + 86400, group=broker.symbol)
    if active is None or history is None:
        return None
    matches = {order.ticket: order for order in (*history, *active) if order.comment == tag}
    if len(matches) != 1:
        return None
    order, = matches.values()
    if (order.symbol == req["symbol"] and order.type == req["type"] and order.type_time == req["type_time"]
            and order.time_expiration == req["expiration"] and order.state in (mt5.ORDER_STATE_PLACED,
                mt5.ORDER_STATE_FILLED, mt5.ORDER_STATE_PARTIAL, mt5.ORDER_STATE_EXPIRED, mt5.ORDER_STATE_CANCELED)
            and all(dec(actual) == dec(req[name]) for name, actual in (
                ("volume", order.volume_initial), ("price", order.price_open), ("sl", order.sl), ("tp", order.tp)))):
        return order.ticket
    return None


class PendingFeed:
    def __init__(self, journal, broker, started, *, fallback=False):
        self.journal, self.broker, self.started = journal, broker, started
        self.account_key = local_target().identity
        self.fallback = StopFallback(journal, broker, started, local_target(), source_prep) if fallback else None
        self.reviews = {}
        planb.initialize(journal)
        with closing(journal.connect()) as db:
            db.execute("CREATE INDEX IF NOT EXISTS prep_receipt_time ON planb_receipts(received_utc)")
            db.execute("""CREATE TABLE IF NOT EXISTS desktop_pending (
                tag TEXT PRIMARY KEY, account_key TEXT NOT NULL, receipt INTEGER NOT NULL,
                status TEXT NOT NULL, request TEXT NOT NULL, note TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS pending_by_account ON desktop_pending(account_key,status,receipt)")
            db.execute("CREATE INDEX IF NOT EXISTS pending_by_receipt ON desktop_pending(receipt,account_key)")
            db.execute("""UPDATE desktop_pending SET status='skipped',note='old worker session'
                WHERE account_key=? AND status IN ('watching','recoverable')""", (self.account_key,))
            db.execute("""CREATE TABLE IF NOT EXISTS pending_diagnostics (
                account_key TEXT NOT NULL, receipt INTEGER NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY(account_key,receipt))""")
            db.execute("""CREATE TABLE IF NOT EXISTS pending_followups (
                account_key TEXT NOT NULL, receipt INTEGER NOT NULL, prep INTEGER,
                state TEXT NOT NULL, checked REAL NOT NULL, PRIMARY KEY(account_key,receipt))""")
            db.execute("""UPDATE pending_followups SET state='unverified',checked=?
                          WHERE account_key=? AND state='watch'""", (time.time(), self.account_key))
            # Row IDs also exclude old observations stamped in the future by a bad clock.
            self.cursor = db.execute("SELECT COALESCE(MAX(id),0) FROM planb_receipts").fetchone()[0]
            for row in db.execute("SELECT * FROM desktop_pending WHERE status='submitting'"):
                if row["account_key"] != self.account_key:
                    raise RuntimeError(f"Check the original MT5 account for pending order {row['tag']}")
                ticket = matching_order(broker, row["tag"], json.loads(row["request"]))
                if not ticket:
                    raise RuntimeError(f"Check MT5 history for unconfirmed pending order {row['tag']}")
                db.execute("UPDATE desktop_pending SET status='placed',note=? WHERE tag=?", (str(ticket), row["tag"]))

    def poll(self, stopped):
        with closing(self.journal.connect()) as db:
            rows = db.execute("SELECT * FROM planb_receipts WHERE id>? ORDER BY id LIMIT 16", (self.cursor,)).fetchall()
            for row in rows:
                if stopped():
                    return
                self.cursor = row["id"]
                event = json.loads(row["event_json"])
                if row["received_utc"] < self.started:
                    continue
                if event["stage"] == "PREP":
                    self.prepare(db, row, event, stopped)
                    continue
                if event["stage"] in ("CANCEL", "BREAKEVEN"):
                    book = vars(self.broker).get("desktop_book")
                    if book is not None:
                        book.handle(db, row, event, self.started, stopped)
                if event["stage"] in ("CANCEL", "FILLED") or (
                        event["stage"] == "SAME_BAR" and event["events"][0]["stage"] == "FILLED"):
                    self.reviews[row["id"]] = (0, row, event, 0)
            if self.fallback and self.fallback.watches:
                self.fallback.advance(db, stopped, local_target())
            # Read one ticket per pass, yielding to Stop, management and new entries.
            now = time.monotonic()
            key = next((k for k, review in self.reviews.items() if review[0] <= now), None)
            if key is not None and not stopped():
                _, row, event, attempt = self.reviews.pop(key)
                try:
                    self.review(db, row, event, attempt)
                except (sqlite3.Error, ValueError, KeyError, TypeError):
                    # A missing diagnostic leaves the chart notice unconfirmed.
                    pass

    def review(self, db, row, event, attempt):
        from activity import remember_outcome
        source, state = source_prep(db, self.account_key, self.started, row, event)
        if source and source["status"] == "fallback":
            state = market_state(db, self.broker, source)
        elif state == "check":
            try:
                state = ticket_state(mt5, self.broker, source)
                self.broker.account()
            except Exception:
                state = "unverified"
            if state in ("unverified", "waiting", "partial") and attempt < 2:
                due = time.monotonic() + (1, 3)[attempt]
                self.reviews[row["id"]] = (due, row, event, attempt + 1)
            if state in ("open", "closed", "expired", "canceled", "failed"):
                entry = db.execute("SELECT id FROM desktop_events WHERE receipt=? AND account_key=?",
                                   (source["receipt"], self.account_key)).fetchone()
                if entry:
                    remember_outcome(self.journal.path, self.account_key, entry["id"], state)
        db.execute("INSERT OR REPLACE INTO pending_followups VALUES(?,?,?,?,?)",
                   (self.account_key, row["id"], source["receipt"] if source else None, state, time.time()))

    def preflight(self, db, row, event, lots, stopped, trace):
        received = row["received_utc"]
        check_followups(db, row["id"], event, allow_fill_check=bool(self.fallback))
        try:
            return pending_request(self.broker, event, received, lots, trace=trace)
        except StopTooClose:
            if self.fallback or local_target().account_type != "demo":
                raise

        # No form, click or broker submission exists yet. Never persist a retry.
        deadline = trace.start + 2 - trace.delay

        def guard():
            ensure(not stopped(), "worker stopped")
            target = local_target()
            ensure(target.identity == self.account_key and target.account_type == "demo", "account changed")
            expiry_utc(event["expires_thai"], received, time.time())
            if event.get("ref"):
                check_signal_time(event["sent"])
            check_followups(db, row["id"], event)
            ensure(time.monotonic() < deadline and 0 <= time.time() - received < 2, "stop entry too close")

        for attempt in (1, 2):
            guard()
            trace.data["rechecks"] = attempt
            try:
                req = pending_request(self.broker, event, received, lots, trace=trace,
                                      wait=min(0.5, deadline - time.monotonic()), guard=guard)
            except StopTooClose:
                continue
            except ValueError as exc:
                if str(exc) == "no recent quote update observed":
                    raise StopTooClose("stop entry too close without new quote") from exc
                raise
            guard()
            return req
        raise StopTooClose("stop entry too close")

    def prepare(self, db, row, event, stopped):
        received = row["received_utc"]
        trace = PendingTrace(received)
        bar = int(received) // BAR_SECONDS * BAR_SECONDS
        def skip(reason):
            db.execute("""INSERT OR IGNORE INTO desktop_pending
                          VALUES(?,?,?,'skipped','{}',?)""",
                       (f"skip-{row['id']}", self.account_key, row["id"], reason))

        if bar < self.started:
            skip("bar before start")
            return
        try:
            expiry_utc(event["expires_thai"], received, time.time())
            lots = number(event["lots"])
            if event.get("ref"):
                check_signal_time(event["sent"])
                ensure(event["sent"] >= self.started and int(event["sent"]) // BAR_SECONDS == bar // BAR_SECONDS,
                       "stale management alert")
                key = f"pending@{self.account_key}/ref/{event['ref']}"
            else:
                # Legacy PREP has no event ID. Equivalent prices and volume in this
                # M3 bar are one setup, even when trailing decimal zeros differ.
                levels = setup_levels(event)
                stream = event["version"] + "/" if event.get("version") else ""
                key = f"pending@{self.account_key}/{stream}{bar}/{event['side']}/" + "/".join(levels)
            if mixed_delivery(db, self.account_key, bar, event):
                skip("duplicate PREP mixed reference")
                return
        except ValueError as exc:
            skip(str(exc))
            return
        signal = Signal(key, "GOLD", event["side"], received, str(lots), event["sl"], event["tp"], event["entry"])
        tag = signal.tag
        if db.execute("INSERT OR IGNORE INTO desktop_pending VALUES(?,?,?,'preparing','{}','')",
                      (tag, self.account_key, row["id"])).rowcount != 1:
            skip("duplicate PREP")
            return
        form, dispatched = None, False
        try:
            if event.get("ref"):
                from trade_policy import bindings
                ensure(all(b.source != event["ref"] for b in bindings(db, self.account_key).values()),
                       "duplicate management reference")
            req = self.preflight(db, row, event, lots, stopped, trace)
            checked = mt5.order_check(req)
            ensure(checked and checked.retcode == 0, "broker pending preflight rejected")
            check_followups(db, row["id"], event)
            ensure(not stopped(), "worker stopped")
            form = StopForm()
            form.open()
            form.setup_stop(signal, req["expiration"])
            form.verify_stop(signal, req["expiration"])
            ensure(pending_request(self.broker, event, received, lots, trace=trace) == req, "pending conditions changed")
            form.verify_stop(signal, req["expiration"])
            if vars(self.broker).get("desktop_book") is not None:
                self.broker.desktop_book.check_entry()
            self.broker.account()
            ensure(not stopped(), "worker stopped")
            db.execute("UPDATE desktop_pending SET status='submitting',request=? WHERE tag=?", (json.dumps(req), tag))
            form.verify_stop(signal, req["expiration"])
            ensure(pending_request(self.broker, event, received, lots, trace=trace, at_click=True) == req,
                   "pending conditions changed")
            ensure(not stopped(), "worker stopped")
            check_followups(db, row["id"], event)
            expiry_utc(event["expires_thai"], received, time.time())
            if event.get("ref"):
                check_signal_time(event["sent"])
            trace.data["click_ms"] = trace.elapsed()
            dispatched = True
            win32gui.SendMessageTimeout(form.submit, win32con.BM_CLICK, 0, 0, win32con.SMTO_ABORTIFHUNG, 1500)
            deadline = time.monotonic() + 8
            while True:
                ticket = matching_order(self.broker, tag, req)
                if ticket:
                    db.execute("UPDATE desktop_pending SET status='placed',note=? WHERE tag=?", (str(ticket), tag))
                    form.close_receipt(ticket)
                    return
                if time.monotonic() >= deadline:
                    raise ValueError("pending order not confirmed by broker")
                time.sleep(0.2)
        except Exception as exc:
            if dispatched:
                raise RuntimeError(f"Check MT5 for pending order {tag}: {exc}") from exc
            db.execute("UPDATE desktop_pending SET status='skipped',note=? WHERE tag=?", (str(exc), tag))
            if form:
                form.cancel()
            if (self.fallback and isinstance(exc, (StopTooClose, StopCrossed)) and not stopped()
                    and self.fallback.arm(db, row, event, signal, trace, isinstance(exc, StopCrossed))):
                return
            trace.data["skip_ms"] = trace.elapsed()
        finally:
            trace.save(db, self.account_key, row["id"])
