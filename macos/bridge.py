"""Private stdin/stdout bridge. Only the shared TradingView WSGI app listens on TCP."""
from contextlib import redirect_stdout
from contextlib import closing
import sqlite3
import io
import json
import os
import re
import secrets
import sys
import threading
import time

import bot_status
import first_run
import mt5_worker
import panel_state
import receiver
from receiver import STATE
from signals import Journal

STOP = STATE / "mt5-worker.stop"
DB = STATE / "alerts.sqlite3"
URL = STATE / "webhook-url.txt"
SESSION = STATE / "desktop-session.txt"


def check_account(identity):
    from demo_target import use_desktop_target
    from mt5_screen import DemoTerminal, mt5
    with mt5_worker.worker_lock(STATE):
        try:
            target = use_desktop_target(for_session=True)
            if not identity or target.identity != identity:
                raise ValueError("บัญชีเปลี่ยน กรุณาตรวจบัญชี MT5 อีกครั้ง")
            broker = DemoTerminal()
            info = mt5.terminal_info()
            account = broker.account()
            return bool(info and info.trade_allowed and not info.tradeapi_disabled and account.trade_expert)
        finally:
            mt5.shutdown()


def receipt(path, test_id, since):
    if not test_id or not path.is_file():
        return ""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        row = db.execute("""SELECT updated FROM signals WHERE id=? AND mode='capture'
            AND status='recorded' AND updated>=? AND json_extract(payload,'$.event')='TEST'""",
                         (test_id, since)).fetchone()
        return time.strftime("%H:%M:%S", time.localtime(row[0])) if row else ""


class Bridge:
    def __init__(self):
        self.serving = self.worker = None
        self.challenge = self.approval = self.address = ""
        self.last_poll = time.time()
        self.clock = None
        self.failure = ""
        self.test_id = ""
        self.since = 0
        self.managing = False
        STATE.mkdir(parents=True, exist_ok=True)
        with mt5_worker.worker_lock(STATE):
            STOP.touch()
        threading.Thread(target=self.monitor, daemon=True).start()

    def monitor(self):
        refresh = 0
        while True:
            now = time.time()
            if self.worker and self.worker.is_alive() and not -2 <= now - self.last_poll < 12:
                STOP.touch()
            if now >= refresh:
                self.clock = bot_status.clock_status()
                refresh = now + (120 if self.clock[0] == 1 else 10)
            time.sleep(0.5)

    def confirm(self, target, stop, heartbeat):
        self.approval = ""
        self.challenge = secrets.token_hex(16)
        deadline = time.monotonic() + 90
        try:
            while not stop.exists() and time.monotonic() < deadline:
                heartbeat()
                if self.approval == self.challenge:
                    return True
                time.sleep(0.25)
            return False
        finally:
            self.challenge = self.approval = ""

    def status(self):
        self.last_poll = time.time()
        s = bot_status.inspect_state(STATE)
        test = receipt(DB, self.test_id, self.since) if self.serving and not self.worker else ""
        active = bool(self.worker and self.worker.is_alive())
        mode = s.mode if active or s.mode == "review" else "stopped"
        return dict(mode=mode, active=active, account=s.terminal.account, issue=s.terminal.issue,
                    management_review=s.details.get("management_review"),
                    real=s.terminal.real, identity=s.terminal.identity, health=s.health,
                    bound=s.rows["บัญชีที่ตั้งไว้"][0] == 1, configured=s.configured, clock=self.clock,
                    counts=panel_state.counts(s), last=panel_state.last_order(s),
                    events=[e.line() + "   " + e.result for e in s.events or ()],
                    test=test, test_id=self.test_id, managing=self.managing and active,
                    challenge=self.challenge, failure=self.failure,
                    help=panel_state.help_text(s, self.clock, None))

    def receive(self):
        from waitress import create_server
        if self.serving or self.worker:
            raise ValueError("receiver busy")
        with mt5_worker.worker_lock(STATE):
            server = create_server(receiver.application(STATE), **receiver.server_options())
            Journal(DB).restart()
            self.serving = threading.Thread(target=server.run, daemon=True)
            self.serving.start()

    def link(self, public, save):
        if (not self.serving or not self.serving.is_alive() or self.worker
                or not re.fullmatch(r"https://[A-Za-z0-9.-]+", public)
                or receiver.receiver_public_url() != public):
            raise ValueError("ngrok endpoint unavailable")
        url = public + receiver.route(STATE)
        if save and not URL.exists():
            URL.write_text(url, encoding="utf-8")
        if not URL.exists() or URL.read_text(encoding="utf-8") != url:
            raise ValueError("Webhook เปลี่ยน กรุณาตรวจ ngrok และ URL เดิมก่อนเริ่ม")
        self.address = public

    def start(self, identity, manage=False):
        if type(manage) is not bool:
            raise ValueError("invalid management flag")
        if not self.address or self.worker:
            raise ValueError("Webhook not ready")
        self.link(self.address, False)
        s = bot_status.inspect_state(STATE)
        if (not identity or s.terminal.identity != identity or s.terminal.issue or not s.configured
                or s.health != "record-only" or not STOP.is_file() or not self.clock or self.clock[0] != 1):
            raise ValueError("ตรวจบัญชี เวลา และ Webhook ก่อนเริ่ม")
        if manage and not check_account(identity):
            raise ValueError("MT5 API ไม่อนุญาตให้จัดการคำสั่ง กรุณาตรวจสิทธิ์หรือนำเครื่องหมายถูกออก")
        self.managing = manage
        sid = secrets.token_hex(16)
        os.environ["NONG_ZUUS_EXPECTED_ACCOUNT"] = identity
        SESSION.write_text(sid, encoding="ascii")
        self.last_poll = time.time()
        STOP.unlink()

        def work():
            try:
                mt5_worker.run_desktop(STATE, sid, confirm=self.confirm, manage=manage)
            except Exception as exc:
                self.failure = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else "ตรวจสถานะ MT5"
            finally:
                STOP.touch()

        self.worker = threading.Thread(target=work)
        self.worker.start()

    def handle(self, msg):
        action = msg["action"]
        if action == "status":
            return self.status()
        if action == "account" and not self.serving and not self.worker:
            return check_account(msg["identity"])
        if action == "review_management" and not self.serving and not self.worker:
            from order_management import acknowledge_review
            return acknowledge_review(STATE, msg["identity"], msg["review"])
        if action == "bind" and not self.serving:
            return first_run.bind_open_demo()
        if action == "preview" and not self.serving:
            from preview_orders import run, mt5
            try:
                with redirect_stdout(io.StringIO()):
                    run("all")
                return "ผ่านทั้ง 4 ฟอร์ม ไม่มีออเดอร์หรือดีลใหม่"
            finally:
                mt5.shutdown()
        if action == "receive":
            self.receive()
        elif action == "link":
            save = msg.get("save") is True
            self.link(msg["public"], save)
            if save:
                self.since = time.time()
                self.test_id = f"tv-test-{secrets.randbits(96):029d}"
                return self.test_id
        elif action == "copy" and self.address:
            self.link(self.address, False)
            return self.address + receiver.route(STATE)
        elif action == "start":
            self.start(msg["identity"], msg.get("manage", False))
        elif action == "approve" and self.challenge and msg.get("challenge") == self.challenge:
            self.approval = self.challenge
        elif action == "stop":
            STOP.touch()
        else:
            raise ValueError("invalid command")

    def close(self):
        STOP.touch()
        if self.worker:
            self.worker.join()


def main():
    bridge = Bridge()
    try:
        for line in sys.stdin:
            msg = json.loads(line)
            try:
                reply = dict(result=bridge.handle(msg))
            except Exception as exc:
                error = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__
                reply = dict(error=error)
            print(json.dumps(dict(action=msg["action"], **reply)), flush=True)
    finally:
        bridge.close()


if __name__ == "__main__":
    main()
