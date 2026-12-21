"""TradingView ingress. TEST is always recorded. A local worker opts in to new trade signals."""
import argparse
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener, urlopen

import planb
from signals import Journal, Signal, SignalTimeError, check_signal_time, number

STATE = Path(os.environ["LOCALAPPDATA"]) / "MT5ScreenTrader" / "receiver"
PORT = 8765
SYMBOL = "GOLD"
# TradingView's official webhook sender list. Match the client IP appended by ngrok.
SENDERS = {"52.89.214.238", "34.212.75.30", "54.218.53.128", "52.32.178.7"}


def route(state):
    state.mkdir(parents=True, exist_ok=True)
    keyfile = state / "route.key"
    if not keyfile.exists():
        try:
            with keyfile.open("x", encoding="ascii") as f:
                f.write(secrets.token_urlsafe(32))
        except FileExistsError:
            pass
    key = keyfile.read_text(encoding="ascii")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", key):
        raise RuntimeError("Invalid private route file")
    return "/tv/" + key


@dataclass(frozen=True)
class Probe:
    signal_id: str
    sent: float
    event: str = "TEST"

    @classmethod
    def parse(cls, obj):
        base = {"event", "signal_id", "sent_at"}
        priced = set(obj) == base | {"entry", "sl", "tp"}
        if obj.get("event") != "TEST" or (not priced and set(obj) != base):
            raise ValueError("expected event, signal_id, sent_at")
        if not isinstance(obj["signal_id"], str) or not re.fullmatch(r"[A-Za-z0-9_:/+.-]{1,160}", obj["signal_id"]):
            raise ValueError("invalid signal_id")
        if not isinstance(obj["sent_at"], str):
            raise ValueError("invalid sent_at")
        stamp = datetime.fromisoformat(obj["sent_at"])
        if stamp.tzinfo is None:
            raise ValueError("sent_at needs a timezone")
        if priced:
            entry, sl, tp = (number(obj[k]) for k in ("entry","sl","tp"))
            if not sl < entry < tp:
                raise ValueError("invalid TEST levels")
            return PricedProbe(obj["signal_id"], stamp.timestamp(),
                               entry=str(entry), sl=str(sl), tp=str(tp))
        return cls(obj["signal_id"], stamp.timestamp())

    def fresh(self):
        check_signal_time(self.sent)


@dataclass(frozen=True)
class PricedProbe(Probe):
    # Still a TEST, never a Signal. Keep prices for the operator's local log.
    entry: str = ""
    sl: str = ""
    tp: str = ""


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def reply(start, status, result, mode="record-only"):
    data = {"service": "mt5-demo-receiver", "result": result, "mode": mode}
    if result == "online":
        data["planb_text"] = "observe"
        data["planb_format"] = 2
        data["planb_order_test"] = 1
        data["desktop_alerts"] = 1
    body = json.dumps(data).encode()
    start(status, [("Content-Type", "application/json"), ("Cache-Control", "no-store"),
                   ("Content-Length", str(len(body)))])
    return [body]


def application(state, *, on_probe=None, allow_received_market=False):
    private_path = route(state).encode()
    routes = {**planb.VERSION_PATHS, "": ""}
    journal = Journal(state / "alerts.sqlite3")
    planb.initialize(journal)
    with closing(journal.connect()) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS webhook_rejections (
            id INTEGER PRIMARY KEY, received_utc REAL NOT NULL, reason TEXT NOT NULL)""")

    def handle(env, start):
        received = time.time()
        path = env.get("PATH_INFO", "")
        if path == "/healthz" and env["REQUEST_METHOD"] == "GET":
            with closing(journal.connect()) as db:
                mode = journal.worker_mode(db)
            return reply(start, "200 OK", "online", "record-only" if mode == "capture" else mode)
        # Select the stream per request, never from the most recent Alert.
        raw_path = path.encode("utf-8")
        version = next((v for v, suffix in routes.items()
                        if hmac.compare_digest(private_path + suffix.encode(), raw_path)), None)
        if version is None:
            return reply(start, "404 Not Found", "not found")
        if env.get("REMOTE_ADDR") not in SENDERS or env["wsgi.url_scheme"] != "https":
            return reply(start, "403 Forbidden", "source not allowed")
        if env["REQUEST_METHOD"] != "POST":
            return reply(start, "405 Method Not Allowed", "POST required")
        media = env.get("CONTENT_TYPE", "").partition(";")[0].strip().lower()
        if media not in {"application/json", "text/plain"}:
            return reply(start, "415 Unsupported Media Type", "JSON or PlanB text required")
        try:
            size = int(env.get("CONTENT_LENGTH") or 0)
            if size < 1 or size > 8192:
                return reply(start, "413 Payload Too Large", "body must be 1 to 8192 bytes")
            body = env["wsgi.input"].read(size).decode("utf-8-sig")
            obj = json.loads(body, object_pairs_hook=unique_keys) if media == "application/json" else body
            if isinstance(obj, str):
                obj, version = planb.split_version(obj, version)
                order_test = planb.parse_order_test(obj, SYMBOL)
                if order_test is not None:
                    if version:
                        raise ValueError("demo tests use the base route")
                    outcome, _ = journal.receipt(order_test, "capture")
                    return reply(start, "200 OK", "planb_test_" + outcome)
                market_alert = planb.parse_market_alert(obj, SYMBOL)
                if market_alert is not None:
                    outcome, mode = journal.receipt(planb.scoped_signal(market_alert, version), "desktop")
                    return reply(start, "200 OK", outcome, "record-only" if mode == "capture" else mode)
                observed = planb.parse_message(obj)
                if allow_received_market and version and observed["stage"] == "SIGNAL":
                    signal = planb.received_market(observed, SYMBOL, version, received)
                    outcome, mode = journal.receipt(signal, "desktop")
                    return reply(start, "200 OK", outcome, "record-only" if mode == "capture" else mode)
                planb.record(journal, planb.scoped_event(observed, version))
                return reply(start, "200 OK", "planb_observed_" + observed["stage"].lower())
            if not isinstance(obj, dict):
                raise ValueError("expected a JSON object")
            event = Probe.parse(obj) if obj.get("event") == "TEST" else Signal.parse(obj, SYMBOL)
            if version:
                if isinstance(event, Probe):
                    raise ValueError("TEST uses the base route")
                outcome, mode = journal.receipt(planb.scoped_signal(event, version), "desktop")
            else:
                outcome, mode = journal.receipt(event, "capture" if isinstance(event, Probe) else "worker")
            if on_probe and isinstance(event, Probe) and (outcome, mode) == ("recorded", "capture"):
                try:
                    on_probe(env.get("HTTP_HOST"), path)
                except Exception:
                    # Receipt is already committed. Do not cause a webhook replay.
                    print("Could not bind TEST to the Mac demo. Verify in the panel.", flush=True)
        except FileExistsError:
            return reply(start, "409 Conflict", "signal_id already used with different data")
        except SignalTimeError as exc:
            return reply(start, "400 Bad Request", str(exc).split(":")[0])
        except (ValueError, OverflowError, OSError, RecursionError):
            # Never retain malformed request bodies, URLs or unvalidated IDs.
            try:
                with closing(journal.connect()) as db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("INSERT INTO webhook_rejections(received_utc,reason) VALUES(?,?)",
                               (datetime.now().timestamp(), "invalid_message"))
                    db.execute("DELETE FROM webhook_rejections WHERE id <= (SELECT MAX(id)-200 FROM webhook_rejections)")
                    db.commit()
            except sqlite3.Error:
                return reply(start, "503 Service Unavailable", "storage unavailable")
            return reply(start, "400 Bad Request", "invalid_message")
        except sqlite3.Error:
            return reply(start, "503 Service Unavailable", "storage unavailable")
        return reply(start, "200 OK", outcome, "record-only" if mode == "capture" else mode)

    return handle


def receiver_public_url():
    opener = build_opener(ProxyHandler({}))
    with opener.open("http://127.0.0.1:4040/api/tunnels", timeout=3) as response:
        tunnels = json.load(response)["tunnels"]
    local = f"127.0.0.1:{PORT}"
    urls = {t["public_url"] for t in tunnels if t["config"]["addr"] in (local, "http://" + local)
            and urlsplit(t["public_url"]).scheme == "https"}
    if len(urls) != 1:
        raise RuntimeError("Expected one ngrok HTTPS endpoint for the receiver")
    return urls.pop().rstrip("/")


def verify_public_health(public_url, mode="record-only", *, timeout=8):
    health_url = public_url + "/healthz"
    try:
        with urlopen(health_url, timeout=timeout) as response:
            health = json.load(response)
            if response.geturl() != health_url:
                raise ValueError("Unexpected redirect")
    except (OSError, ValueError):
        raise RuntimeError("Could not verify receiver health through ngrok HTTPS") from None
    expected = {"service": "mt5-demo-receiver", "result": "online",
                "mode": mode, "planb_text": "observe"}
    if mode in ("demo", "live"):
        expected["desktop_alerts"] = 1
    if not isinstance(health, dict) or any(health.get(key) != value for key, value in expected.items()):
        raise RuntimeError(f"ngrok HTTPS did not return the expected {mode} receiver")


def save_url(state, *, verify_https=False):
    public_url = receiver_public_url()
    if verify_https:
        verify_public_health(public_url)
    path = state / "webhook-url.txt"
    path.write_text(public_url + route(state), encoding="utf-8")
    print("Private URL saved on this PC:", path)


def check_tunnel(state, mode="record-only", *, timeout=8):
    try:
        public_url = receiver_public_url()
        verify_public_health(public_url, mode, timeout=timeout)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        return "unavailable"
    return saved_route_status(state, public_url)


def saved_route_status(state, public_url):
    try:
        saved_url = (state / "webhook-url.txt").read_text(encoding="utf-8")
        key = (state / "route.key").read_text(encoding="ascii")
    except (OSError, UnicodeError):
        return "url-not-saved"
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", key) or saved_url != public_url + "/tv/" + key:
        return "url-changed"
    return "ready"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("serve", "url", "status", "planb-status", "check-tunnel"))
    parser.add_argument("--verify-https", action="store_true", help="Check public record-only health before saving the URL")
    parser.add_argument("--mode", choices=("record-only", "demo", "live"), default="record-only",
                        help="expected receiver mode for check-tunnel")
    args = parser.parse_args()
    if args.command == "url":
        save_url(STATE, verify_https=args.verify_https)
    elif args.command == "check-tunnel":
        print(check_tunnel(STATE, args.mode))
    elif args.command == "status":
        for entry in Journal(STATE / "alerts.sqlite3").recent():
            print(entry["status"], entry["id"], entry["note"])
    elif args.command == "planb-status":
        journal = Journal(STATE / "alerts.sqlite3")
        planb.initialize(journal)
        with closing(journal.connect()) as db:
            recent = db.execute("SELECT * FROM planb_receipts ORDER BY id DESC LIMIT 20").fetchall()
        if not recent:
            print("No PlanB messages recorded.")
        for row in recent:
            received = datetime.fromtimestamp(row["received_utc"]).astimezone().isoformat(timespec="seconds")
            print(received, "observed", row["event_json"])
    else:
        from waitress import serve
        on_probe = None
        if os.environ.get("NONG_ZUUS_MAC") == "1":
            from mac_service import cli_recorder
            on_probe = cli_recorder(STATE)
        serve(application(STATE, on_probe=on_probe), **server_options())


def server_options():
    return dict(
        host="127.0.0.1", port=PORT,
        trusted_proxy="127.0.0.1", trusted_proxy_count=1,
        trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto"},
        max_request_body_size=8192, max_request_header_size=16384,
        channel_timeout=15, threads=4, expose_tracebacks=False,
    )


if __name__ == "__main__":
    main()

