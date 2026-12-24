"""TradingView signal contract, durable idempotency and order journal."""
import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation

MAX_AGE = 60


class SignalTimeError(ValueError):
    pass


def check_signal_time(sent):
    age = time.time() - sent
    if age < -5:
        raise SignalTimeError(f"signal_in_future: ahead by {-age:.3f}s (limit 5s)")
    if age > MAX_AGE:
        raise SignalTimeError(f"signal_expired: age {age:.3f}s (limit {MAX_AGE}s)")


def number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError("expected a decimal number")
    raw = str(value)
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,8})?", raw):
        raise ValueError("expected a positive decimal without separators")
    try:
        result = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError("invalid number") from exc
    if result <= 0:
        raise ValueError("numbers must be positive")
    return result


@dataclass(frozen=True)
class Signal:
    signal_id: str
    symbol: str
    side: str
    sent: float
    lots: str
    sl: str
    tp: str
    entry: str | None = None

    @property
    def tag(self):
        return "tv-" + hashlib.sha256(self.signal_id.encode()).hexdigest()[:20]

    def fresh(self):
        check_signal_time(self.sent)

    @classmethod
    def parse(cls, data, symbol):
        keys = {"signal_id", "symbol", "side", "sent_at", "lots", "sl", "tp"}
        if not isinstance(data, dict) or set(data) not in (keys, keys | {"entry"}):
            raise ValueError("required fields: " + ", ".join(sorted(keys)))
        sid = data["signal_id"]
        if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_.:/+-]{1,160}", sid):
            raise ValueError("invalid signal_id")
        if data["symbol"] != symbol or data["side"] not in ("BUY", "SELL"):
            raise ValueError("unsupported symbol or side")
        if not isinstance(data["sent_at"], str):
            raise ValueError("sent_at must be an ISO timestamp")
        sent = datetime.fromisoformat(data["sent_at"])
        if sent.tzinfo is None:
            raise ValueError("sent_at needs a timezone")
        lots, sl, tp = (number(data[k]) for k in ("lots", "sl", "tp"))
        if (data["side"] == "BUY" and sl >= tp) or (data["side"] == "SELL" and tp >= sl):
            raise ValueError("invalid protective price order")
        entry = number(data["entry"]) if "entry" in data else None
        if entry is not None and not min(sl, tp) < entry < max(sl, tp):
            raise ValueError("entry reference must be between SL and TP")
        return cls(sid, symbol, data["side"], sent.timestamp(),
                   *(format(n.normalize(), "f") for n in (lots, sl, tp)),
                   entry=format(entry.normalize(), "f") if entry is not None else None)


class Journal:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS signals
                (id TEXT PRIMARY KEY, payload TEXT NOT NULL, mode TEXT NOT NULL,
                 status TEXT NOT NULL, note TEXT NOT NULL, updated REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS worker
                (id INTEGER PRIMARY KEY CHECK(id=1), mode TEXT NOT NULL, expires REAL NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS signal_status ON signals(status)")
            db.execute("""CREATE TABLE IF NOT EXISTS desktop_session
                (id INTEGER PRIMARY KEY CHECK(id=1), session TEXT NOT NULL, started REAL NOT NULL,
                 heartbeat REAL NOT NULL, state TEXT NOT NULL, details TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS desktop_submissions
                (signal_id TEXT PRIMARY KEY, account_key TEXT NOT NULL, lots TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS submitted_by_account ON desktop_submissions(account_key)")
            db.execute("""CREATE TABLE IF NOT EXISTS desktop_events (
                id INTEGER PRIMARY KEY, session TEXT NOT NULL, account_key TEXT NOT NULL,
                received REAL NOT NULL, signal_id TEXT, receipt INTEGER)""")
            db.execute("CREATE INDEX IF NOT EXISTS account_events ON desktop_events(account_key,id)")

    @staticmethod
    def record_event(db, *, signal_id=None, receipt=None):
        # Bind observations (including skipped alerts) to the session at receipt, never to
        # the account visible later. Keep this separate from authorization to submit.
        db.execute("""INSERT INTO desktop_events(session,account_key,received,signal_id,receipt)
                    SELECT session,json_extract(details,'$.account_key'),?,?,? FROM desktop_session
                    WHERE state IN ('running','clock-paused') AND heartbeat BETWEEN ? AND ?
                    AND length(json_extract(details,'$.account_key'))=64""",
                   (time.time(), signal_id, receipt, time.time()-30, time.time()+2))

    def submit_desktop(self, signal, target, note):
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            # PREP and Market share the Ref-ID used by subsequent management alerts.
            if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_pending'").fetchone()
                    and db.execute("""SELECT 1 FROM desktop_pending p JOIN planb_receipts r ON r.id=p.receipt
                        WHERE p.account_key=? AND p.status IN ('placed','submitting')
                        AND json_extract(r.event_json,'$.ref')=? LIMIT 1""",
                        (target.identity, signal.signal_id.removeprefix("market@"))).fetchone()):
                raise ValueError("duplicate management reference")
            if db.execute("UPDATE signals SET status='submitting',note=?,updated=? WHERE id=? AND status='preparing'",
                          (note[:500], time.time(), signal.signal_id)).rowcount != 1:
                raise RuntimeError("unexpected desktop submission state")
            db.execute("INSERT INTO desktop_submissions VALUES(?,?,?)",
                       (signal.signal_id, target.identity, signal.lots))
            db.commit()

    def bound_signal(self, signal, target=None):
        with closing(self.connect()) as db:
            row = db.execute("SELECT account_key,lots FROM desktop_submissions WHERE signal_id=?",
                             (signal.signal_id,)).fetchone()
        if not row:
            return None
        if target is None:
            from demo_target import local_target
            target = local_target()
        if row["account_key"] != target.identity:
            raise ValueError("Unconfirmed order belongs to a different pinned account")
        return replace(signal, lots=row["lots"])

    @staticmethod
    def end_watches(db, account_key, now, reason):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_pending'").fetchone():
            return
        db.execute("""UPDATE desktop_pending SET status='skipped',note=?
                      WHERE account_key=? AND status IN ('watching','recoverable')""", (reason, account_key))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_followups'").fetchone():
            db.execute("""UPDATE pending_followups SET state='unverified',checked=?
                          WHERE account_key=? AND state='watch'""", (now, account_key))

    def desktop_update(self, session, started, state, details, worker_mode="capture"):
        now = time.time()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR REPLACE INTO desktop_session VALUES(1,?,?,?,?,?)",
                       (session, started, now, state, json.dumps(details)))
            if state in ("stopped", "review", "clock-paused"):
                self.end_watches(db, details.get("account_key"), now,
                                 "clock paused" if state == "clock-paused" else "worker stopped")
            if state == "clock-paused":
                db.execute("UPDATE signals SET status='skipped',note='clock verification interrupted session',updated=? WHERE status='queued'", (now,))
            db.execute("INSERT OR REPLACE INTO worker VALUES(1,?,?)", (worker_mode, now + 30))
            db.commit()

    @staticmethod
    def heartbeat_expired(state, heartbeat):
        return state in ("starting", "confirming", "running", "clock-paused") and not -2 <= time.time() - heartbeat < 30

    @staticmethod
    def desktop_status(path, session):
        waiting = {"state": "starting", "reason": ""}
        if not path.is_file():
            return waiting
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_session'").fetchone():
                return waiting
            row = db.execute("SELECT * FROM desktop_session WHERE session=?", (session,)).fetchone()
            if not row:
                return waiting
            data = json.loads(row["details"])
            data["state"] = row["state"]
            # Older buttons reported a missing first-use profile as an order requiring review.
            # Only classify a stopped, never-used installation. Preserve the recorded reason.
            if data["state"] == "review" and data.get("account") == "" and (path.parent / "mt5-worker.stop").is_file():
                profile = path.parent.parent / "demo-target.json"
                if (data.get("reason") == f"Configure the demo login and full MT5 terminal64.exe path in {profile}"
                        and not db.execute("SELECT 1 FROM signals LIMIT 1").fetchone()
                        and not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_pending'").fetchone()):
                    data["state"] = "stopped"
        if Journal.heartbeat_expired(data["state"], row["heartbeat"]):
            data.update(state="review", reason="Worker heartbeat expired")
        return data

    def announce(self, mode):
        if mode not in ("preview", "demo", "capture"):
            raise ValueError("invalid worker mode")
        with closing(self.connect()) as db:
            db.execute("INSERT OR REPLACE INTO worker VALUES(1,?,?)", (mode, time.time() + 30))

    @staticmethod
    def worker_mode(db):
        now = time.time()
        row = db.execute("""SELECT mode FROM worker WHERE id=1 AND expires>? AND expires<=?
                         AND NOT EXISTS (SELECT 1 FROM signals WHERE status='uncertain')""",
                         (now, now + 32)).fetchone()
        return row["mode"] if row else "capture"

    def connect(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=1)
        db.row_factory = sqlite3.Row
        return db

    def accept(self, signal, mode):
        return self.receipt(signal, mode)[0]

    @staticmethod
    def _local_duplicate(db, signal):
        # Caller holds BEGIN IMMEDIATE. Same setup, same M3 bucket, even after
        # restart. Also guard against redelivery near either side of a boundary.
        stem, bucket = signal.signal_id.rsplit("/", 1)
        bar = int(bucket)
        for offset in (0, -1, 1):
            old = db.execute("SELECT payload,mode FROM signals WHERE id=?",
                             (f"{stem}/{bar + offset}",)).fetchone()
            if old and (offset == 0 or abs(json.loads(old["payload"])["sent"] - signal.sent) <= MAX_AGE):
                return old["mode"]
        return None

    def receipt(self, signal, mode):
        data = asdict(signal)
        if data.get("entry") is None:
            data.pop("entry", None)  # Preserve the serialized form of pre-existing receipts.
        body = json.dumps(data, sort_keys=True)
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            if isinstance(signal, Signal) and signal.signal_id.startswith(("market@v2@local@", "market@v3@local@")):
                if mode != "desktop":
                    raise ValueError("local signals require desktop mode")
                previous = self._local_duplicate(db, signal)
                if previous is not None:
                    return "duplicate", previous
            row = db.execute("SELECT * FROM signals WHERE id=?", (signal.signal_id,)).fetchone()
            # Preserve existing journal IDs and broker tags, but deduplicate the two
            # encodings of a Market event within the same write transaction.
            if not row and isinstance(signal, Signal) and not signal.signal_id.startswith("planb@"):
                sid = signal.signal_id
                alias = sid.removeprefix("market@") if sid.startswith("market@") else "market@" + sid
                row = db.execute("SELECT * FROM signals WHERE id=?", (alias,)).fetchone()
                if row:
                    body = json.dumps(dict(data, signal_id=alias), sort_keys=True)
            if row:
                if body != row["payload"]:
                    raise FileExistsError("signal_id already used with different data")
                if row["status"] == "rejected":
                    raise SignalTimeError(row["note"])
                return "duplicate", row["mode"]
            try:
                signal.fresh()
            except SignalTimeError as exc:
                db.execute("INSERT INTO signals VALUES(?,?,'capture','rejected',?,?)",
                           (signal.signal_id, body, str(exc), time.time()))
                if mode in ("worker", "desktop"):
                    self.record_event(db, signal_id=signal.signal_id)
                db.commit()
                raise
            note = ""
            if mode in ("worker","desktop"):
                self.record_event(db, signal_id=signal.signal_id)
                session = db.execute("SELECT started,state FROM desktop_session WHERE id=1").fetchone()
                if mode == "desktop" and (not session or session["state"] != "running"):
                    mode = "capture"
                else:
                    mode = self.worker_mode(db)
                    if session and session["state"] == "running" and signal.sent < session["started"]:
                        mode = "capture"
                        note = "before session"
                if mode == "capture" and not note:
                    note = "clock paused" if session and session["state"] == "clock-paused" else "capture only"
            status = "recorded" if mode == "capture" else "queued"
            db.execute("INSERT INTO signals VALUES(?,?,?,?,?,?)",
                       (signal.signal_id, body, mode, status, note, time.time()))
            db.commit()
            return status, mode

    def restart(self, *, planb_only=False):
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""UPDATE signals
                SET status=CASE status WHEN 'submitting' THEN 'uncertain' ELSE 'skipped' END,
                    note=CASE status WHEN 'submitting' THEN 'restart during submit' ELSE 'restart before click' END
                WHERE status IN ('submitting','preparing') AND (NOT ? OR id GLOB 'planb@*')""", (planb_only,))
            if not planb_only:
                db.execute("UPDATE signals SET status='skipped',note='old worker session' WHERE status='queued'")
                db.execute("DELETE FROM worker")
                db.execute("UPDATE desktop_session SET state='stopped' WHERE state IN ('running','starting')")
            db.commit()

    def uncertain(self):
        with closing(self.connect()) as db:
            return [Signal(**json.loads(row["payload"])) for row in
                    db.execute("SELECT payload FROM signals WHERE status='uncertain' ORDER BY rowid")]

    def next(self, mode):
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM signals WHERE status IN ('submitting','uncertain','preparing')").fetchone():
                return None
            row = db.execute("SELECT * FROM signals WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone()
            if not row:
                return None
            same = row["mode"] == mode
            db.execute("UPDATE signals SET status=?,note=?,updated=? WHERE id=?",
                       ("preparing" if same else "skipped", "" if same else "service mode changed",
                        time.time(), row["id"]))
            db.commit()
            return Signal(**json.loads(row["payload"])) if same else None

    def mark(self, sid, previous, status, note=""):
        with closing(self.connect()) as db:
            changed = db.execute("UPDATE signals SET status=?,note=?,updated=? WHERE id=? AND status=?",
                                 (status, note[:500], time.time(), sid, previous)).rowcount
            if changed != 1:
                raise RuntimeError("unexpected journal state")

    def recent(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT id,status,note FROM signals ORDER BY rowid DESC LIMIT 20").fetchall()

