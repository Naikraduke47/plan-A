"""Private stdin/stdout bridge. Only the shared TradingView WSGI app listens on TCP."""
from contextlib import closing
import queue
import sqlite3
import json
import os
import re
import secrets
import sys
import threading
import time

from mac_accounts import Picker, AccountError, UNKNOWN, VERIFY, verify_active
import bot_status
from activity import reason_text
import mac_service as setup
from timed_demo import TimedDemo
import first_run
import mt5_worker
import panel_state
import session_review
import entry_report
import receiver
from planb import VERSION_PATHS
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
            screen = bot_status.mt5_status(target, identity)
            if screen.issue or screen.identity != identity:
                raise ValueError(screen.issue or "ตรวจบัญชี MT5 อีกครั้ง")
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


class PanelHealth:
    """Match one new native HTTPS result per request over the private panel pipes."""

    def __init__(self, emit):
        self.emit = emit
        self.lock = threading.Lock()
        self.pending = {}

    def answer(self, msg):
        with self.lock:
            result = self.pending.pop(msg.get("nonce"), None)
        if result is not None:
            result.put(msg.get("ok") is True)

    def check(self):
        nonce = secrets.token_hex(16)
        result = queue.Queue()
        with self.lock:
            self.pending[nonce] = result
        try:
            self.emit(dict(action="record_health", nonce=nonce))
            return result.get(timeout=7)
        except (queue.Empty, OSError):
            return False
        finally:
            with self.lock:
                self.pending.pop(nonce, None)


class Bridge:
    def __init__(self, health=None):
        self.panel_health = health
        self.serving = self.worker = self.server = None
        self.channels = {}
        self.challenge = self.approval = self.address = ""
        self.last_poll = time.time()
        self.clock = None
        self.failure = ""
        self.saved_probe = self.test_id = self.test_identity = ""
        self.demo = None
        self.tunnel = None
        self.outage = None
        self.test_error = ""
        self.previous_probe = setup.previous_probe(STATE)
        self.since = 0
        self.managing = False
        self.picker = Picker(STATE)
        self.check_required = False
        self.closed = threading.Event()
        STATE.mkdir(parents=True, exist_ok=True)
        with mt5_worker.worker_lock(STATE):
            STOP.touch()
        threading.Thread(target=self.monitor, daemon=True).start()
        threading.Thread(target=self.watch_tunnel, daemon=True).start()

    def update_tunnel(self, result):
        # Only a stopped, record-only rehearsal can survive a transient check.
        # Never restore an expired ID, retry an order or mask a changed route.
        if result == "unavailable" and not self.worker and (self.test_id or self.demo):
            now = time.monotonic()
            if self.outage is None:
                self.outage = now
            if now - self.outage < 60:
                result = "retrying"
        else:
            self.outage = None
        self.tunnel = result
        demo = self.demo
        if demo and result not in ("ready", "retrying"):
            demo.command(demo.key, demo.identity, "cancel_demo")

    def recording_health(self, timeout=8):
        # Use the same native TLS stack as startup. Wine still verifies the
        # local receiver, the pinned ngrok address and the saved private route.
        native = getattr(self, "panel_health", None)
        if native is None:
            return receiver.check_tunnel(STATE, timeout=timeout)
        try:
            address = self.address
            if not address or receiver.receiver_public_url() != address:
                return "url-changed"
            match = receiver.saved_route_status(STATE, address)
            if match != "ready":
                return match
            if self.closed.is_set() or not native.check() or self.closed.is_set():
                return "unavailable"
            if self.address != address or receiver.receiver_public_url() != address:
                return "url-changed"
            return receiver.saved_route_status(STATE, address)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError):
            return "unavailable"

    def watch_tunnel(self):
        while not self.closed.wait(4):
            if not self.address or not self.serving:
                continue
            try:
                s = bot_status.inspect_state(STATE)
                recording = not self.worker and bool(self.test_id or self.demo)
                if recording and (not s.stop_set or s.mode != "stopped" or
                                  s.health not in ("offline", "record-only")):
                    result = "mode-changed"
                elif recording and s.health == "offline":
                    result = "unavailable"
                elif recording:
                    result = self.recording_health()
                else:
                    result = receiver.check_tunnel(STATE, mode=s.health)
            except Exception:
                result = "unavailable"
            self.update_tunnel(result)

    def demo_connected(self, *, on_signal=False):
        # The watcher may be refreshing while the single inbound BUY is claimed.
        # Obtain a fresh result for this exact endpoint, never retry the order.
        allowed = ("ready", "retrying") if on_signal else ("ready",)
        attempts = 1 if getattr(self, "panel_health", None) else 3
        for attempt in range(attempts):
            if self.tunnel not in allowed or not STOP.is_file():
                return False
            result = self.recording_health(timeout=2)
            if result == "ready":
                return self.tunnel in allowed and STOP.is_file()
            if result != "unavailable":
                return False
            if attempt + 1 < attempts:
                time.sleep(0.2)
        return False

    def monitor(self):
        refresh = 0
        while not self.closed.is_set():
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
        identity = s.terminal.identity
        if self.test_id:
            if self.test_identity != identity or s.terminal.issue:
                self.test_error = "บัญชี MT5 เปลี่ยนหรืออ่านไม่ได้ • ตรวจบัญชีก่อนเปิดตัวรับใหม่"
            elif not 0 <= time.time() - self.since <= 1800:
                self.test_error = "TEST หมดอายุ 30 นาที • เปิดตัวรับใหม่"
            elif self.tunnel in ("url-changed", "url-not-saved"):
                self.test_error = "Webhook เปลี่ยน • ตรวจ URL ก่อนเปิดตัวรับใหม่"
            elif self.tunnel == "unavailable":
                self.test_error = "ตรวจ HTTPS ไม่สำเร็จภายใน 60 วินาที • ตรวจเครือข่ายแล้วเปิดตัวรับใหม่"
            elif self.tunnel == "mode-changed" or not s.stop_set or s.mode != "stopped":
                self.test_error = "สถานะตัวรับเปลี่ยน • ตรวจสถานะหยุดก่อนเริ่มใหม่"
            if self.test_error:
                self.test_id = ""
        test = receipt(DB, self.test_id, self.since) if self.serving and not self.worker else ""
        if test and identity and self.test_id != self.saved_probe and self.tunnel == "ready":
            proof = setup.test_proof(STATE, identity)
            if (proof and self.address and not s.terminal.issue and s.health == "record-only"
                    and URL.read_text(encoding="utf-8") == self.address + receiver.route(STATE)
                    and setup.save_test(STATE, identity, proof)):
                self.saved_probe = self.test_id
        if (not self.test_id or self.saved_probe != self.test_id or self.tunnel != "ready"
                or s.health != "record-only" or s.terminal.issue):
            test = ""
        issue = panel_state.system_issue(s, self.clock, self.tunnel).replace("Windows","Mac")
        if self.tunnel == "url-changed":
            issue = "Webhook URL เปลี่ยน • ตรวจ TradingView ก่อนเริ่มใหม่"
        active = bool(self.worker and self.worker.is_alive())
        mode = s.mode
        stale = self.picker.invalidate(s.terminal.identity)
        return dict(mode=mode, connected=bool(self.serving and self.address and self.tunnel == "ready"
                    and s.health in ("record-only", "demo", "live")), needs_verification=s.terminal.issue == VERIFY, stop_set=s.stop_set, stale_list=stale, active=active, account=s.terminal.account, issue=s.terminal.issue,
                    management_review=s.details.get("management_review"),
                    session_review=session_review.describe(STATE, s),
                    fallback=bool(active and s.details.get("fallback")),
                    real=s.terminal.real, identity=s.terminal.identity, health=s.health,
                    bound=s.rows["บัญชีที่ตั้งไว้"][0] == 1, configured=s.configured, clock=self.clock,
                    counts=panel_state.counts(s), last=panel_state.last_order(s),
                    same_order=bool(s.entry and s.order and s.entry.key == s.order.key),
                    entry=panel_state.latest_entry(s), system_issue=issue,
                    chart_notice=panel_state.chart_notice(s),
                    entry_prices=s.entry.prices if s.entry and (not active or s.entry.session == s.session) else "",
                    progress=dict(setup.progress(STATE, identity), previous=self.previous_probe), demo=self.demo.view() if self.demo else None,
                    events=[" • ".join(filter(None, (e.line(), e.result, e.points, e.prices))) for e in s.events or ()],
                    test=test, test_id=self.test_id, test_error=self.test_error,
                    retrying=self.tunnel == "retrying", managing=self.managing and active,
                    challenge=self.challenge, failure=self.failure,
                    help=panel_state.help_text(s, self.clock, self.tunnel).replace("Windows","Mac"))

    def receive(self):
        from waitress import create_server
        if self.serving or self.worker or self.challenge or self.check_required:
            raise ValueError("ตรวจบัญชีและสถานะหยุดก่อนเปิดตัวรับ")
        with mt5_worker.worker_lock(STATE):
            # Journal.restart may retire an expired worker. Do not bypass its review.
            s = bot_status.inspect_state(STATE)
            if (s.mode != "stopped" or not s.stop_set or s.health != "offline"
                    or s.details.get("management_review") or s.terminal.issue or not s.terminal.identity):
                raise ValueError("ตรวจบัญชีและผลรอบก่อนให้เรียบร้อยก่อนเปิดตัวรับ")
            self.picker.clear()
            server = create_server(receiver.application(STATE, allow_received_market=True), map=self.channels, **receiver.server_options())
            self.server = server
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
        self.tunnel = "ready"

    def start(self, identity, manage=False, fallback=False):
        if type(manage) is not bool:
            raise ValueError("invalid management flag")
        if not self.address or self.worker:
            raise ValueError("Webhook not ready")
        self.link(self.address, False)
        s = bot_status.inspect_state(STATE)
        if type(fallback) is not bool or (fallback and s.terminal.real):
            raise ValueError("Virtual Stop ใช้กับบัญชีเดโมเท่านั้น")
        if (not identity or s.terminal.identity != identity or s.terminal.issue or not s.configured
                or s.health != "record-only" or not STOP.is_file() or not self.clock or self.clock[0] != 1):
            raise ValueError("ตรวจบัญชี เวลา และ Webhook ก่อนเริ่ม")
        if self.check_required or s.details.get("management_review"):
            raise ValueError("กดตรวจสอบบัญชี MT5 และตรวจผลค้างก่อนเริ่ม")
        setup.prestart(STATE, identity, "record-only")
        allowed = check_account(identity)
        if manage and not allowed:
            raise ValueError("MT5 API ไม่อนุญาตให้จัดการคำสั่ง กรุณาตรวจสิทธิ์หรือนำเครื่องหมายถูกออก")
        self.managing = manage
        sid = secrets.token_hex(16)
        os.environ["NONG_ZUUS_EXPECTED_ACCOUNT"] = identity
        SESSION.write_text(sid, encoding="ascii")
        self.last_poll = time.time()
        STOP.unlink()

        def work():
            try:
                mt5_worker.run_desktop(STATE, sid, confirm=self.confirm, manage=manage, fallback=fallback)
            except Exception as exc:
                self.failure = reason_text(str(exc)).replace("Windows","Mac")
            finally:
                STOP.touch()

        self.worker = threading.Thread(target=work)
        self.worker.start()

    def handle(self, msg):
        action = msg["action"]
        if action == "status":
            return self.status()
        if action == "report":
            snapshot = bot_status.inspect_state(STATE)
            if not msg.get("identity") or msg["identity"] != snapshot.terminal.identity or snapshot.terminal.issue:
                return None
            return entry_report.view(DB, snapshot, msg["period"], msg["offset"])
        if self.demo:
            if action in ("close_demo","cancel_demo"):
                self.demo.command(msg.get("key"), msg.get("identity"), action)
                return
            if action == "stop":
                self.demo.command(self.demo.key, self.demo.identity, "cancel_demo")
                return
            raise ValueError("ตรวจ Trade และ History แล้วปิดตัวรับทดสอบก่อน")
        if action == "quote_test" and self.serving and not self.worker:
            if (not self.test_id or msg.get("test_id") != self.test_id
                    or self.test_identity != msg.get("identity") or self.tunnel != "ready"):
                raise ValueError("รอการเชื่อมต่อก่อนคัดลอก TEST")
            levels = setup.quote_test(STATE, self.test_identity)
            if self.tunnel != "ready" or not 0 <= time.time()-self.since <= 1800:
                raise ValueError("ตรวจการเชื่อมต่ออีกครั้ง")
            return dict(event="TEST", signal_id=self.test_id, sent_at="{{timenow}}", **levels)
        if action == "diagnose" and not self.worker:
            valid = bool(self.test_id and self.test_id == self.saved_probe and self.test_identity == msg["identity"]
                         and 0 <= time.time() - self.since <= 1800 and receipt(DB, self.test_id, self.since))
            return setup.diagnose(STATE, msg["identity"], msg["native"], valid)
        if action == "skip_demo" and not self.worker:
            h = setup.History(STATE, msg["identity"])
            if "demo" not in h.times and not h.save(("skip",)):
                raise ValueError("บันทึกผลไม่ได้ ให้ตรวจบัญชีก่อน")
            return "ข้ามเดโมรอบนี้ • เก็บประวัติเดิมไว้"
        if action == "demo_once" and self.serving and not self.worker:
            identity = msg["identity"]
            if (msg.get("confirmed") is not True or not self.test_id or msg.get("test_id") != self.test_id
                    or self.test_identity != identity or not 0 <= time.time() - self.since <= 1800
                    or self.test_id != self.saved_probe or not receipt(DB, self.test_id, self.since)):
                raise ValueError("ตรวจ TEST รอบนี้และ URL ก่อน • ห้ามส่งซ้ำเมื่อไม่ทราบผล")
            if not self.demo_connected(on_signal=True):
                # The helper has not started and this probe has not been consumed.
                return {"pending": True}
            setup.prestart(STATE, identity, "record-only", demo=True)
            self.link(self.address, False)
            self.demo = TimedDemo(STATE, identity, self.test_id, connected=lambda: self.demo_connected(on_signal=True))
            self.test_id = ""
            self.demo.thread.start()
            return self.demo.key
        if action in ("list_accounts", "switch_account"):
            if self.serving or self.worker or self.challenge:
                self.picker.clear()
                raise ValueError("หยุดบอทและปิดตัวรับก่อน")
            try:
                if action == "list_accounts":
                    return self.picker.scan()
                self.check_required = True
                self.managing = False
                self.approval = self.challenge = ""
                return self.picker.switch(msg.get("token"), msg.get("confirmed"))
            except AccountError:
                raise
            except Exception:
                raise AccountError(UNKNOWN if action == "switch_account" else
                                   "อ่านบัญชีไม่ได้ ตรวจ MT5 และการผูกเดโม แล้วกดรีเฟรช") from None
        if action == "verify_active" and not self.serving and not self.worker and not self.challenge:
            self.check_required = True
            identity = verify_active(STATE)
            allowed = check_account(identity)
            self.check_required = False
            return dict(identity=identity, allowed=allowed)
        if action == "account" and not self.serving and not self.worker:
            self.check_required = True
            result = check_account(msg["identity"])
            self.check_required = False
            return result
        if action == "review_management" and not self.serving and not self.worker:
            from order_management import acknowledge_review
            return acknowledge_review(STATE, msg["identity"], msg["review"])
        if action == "review_session":
            if self.serving or self.worker or self.challenge or self.check_required or msg.get("confirmed") is not True:
                raise ValueError("หยุดบอท ปิดตัวรับ และยืนยันการตรวจรอบก่อนในบัญชีเดิม")
            return session_review.acknowledge(STATE, msg.get("identity"), msg.get("token"))
        if action == "bind" and not self.serving:
            from first_run_ui import terminal_windows
            with mt5_worker.worker_lock(STATE):
                windows = terminal_windows()
                if len(windows) != 1:
                    raise ValueError("เปิด MT5 เพียงตัวเดียวและล็อกอินเดโมครั้งแรก")
                if not first_run.needs_setup(STATE.parent):
                    raise ValueError("ผูกเดโมแล้ว ให้กดตรวจสอบบัญชี MT5")
                from mac_accounts import confirm_first_demo
                target = first_run.inspect_demo_account(next(iter(windows)))
                confirm_first_demo(target, windows[target.terminal])
                screen = bot_status.mt5_status(target, target.identity)
                if screen.issue or screen.real or screen.identity != target.identity:
                    raise ValueError(screen.issue or "ตรวจบัญชีเดโมอีกครั้ง")
                first_run.save_confirmed_demo(target)
                setup.History(STATE, target.identity).save(("bound",))
                return "bound"
        if action == "preview" and not self.serving and not self.worker:
            return setup.preview(STATE, msg["identity"], msg["kind"])
        if action == "receive":
            self.receive()
        elif action == "link":
            save = msg.get("save") is True
            if save and (not msg.get("identity") or
                         msg["identity"] != bot_status.inspect_state(STATE).terminal.identity):
                raise ValueError("บัญชีเปลี่ยน กรุณาเริ่มทดสอบใหม่")
            self.link(msg["public"], save)
            if save:
                terminal = bot_status.inspect_state(STATE).terminal
                proof = setup.test_proof(STATE, terminal.identity)
                if terminal.identity != msg["identity"] or terminal.issue or not proof:
                    raise ValueError("ตรวจบัญชีและ Webhook แล้วลองอีกครั้ง")
                self.test_error = ""
                self.outage = None
                self.test_identity = terminal.identity
                self.saved_probe = ""
                self.since = time.time()
                self.test_id = f"tv-test-{secrets.randbits(96):029d}"
                return self.test_id
        elif action in ("copy", "copy_v2", "copy_v3") and self.address and not self.worker:
            self.link(self.address, False)
            suffix = "" if action == "copy" else VERSION_PATHS[action.removeprefix('copy_')]
            return self.address + receiver.route(STATE) + suffix
        elif action == "start":
            self.start(msg["identity"], msg.get("manage", False), msg.get("fallback", False))
        elif action == "approve" and self.challenge and msg.get("challenge") == self.challenge:
            self.approval = self.challenge
        elif action == "stop":
            STOP.touch()
        else:
            raise ValueError("invalid command")

    def close(self):
        self.closed.set()
        if self.demo:
            self.demo.command(self.demo.key, self.demo.identity, "cancel_demo")
            self.demo.thread.join()
        STOP.touch()
        if self.worker:
            self.worker.join()
        if self.server:
            # Shut down only this bridge's private Waitress loop and wait for
            # requests to release SQLite before recycling the bridge.
            server, self.server = self.server, None
            if self.serving and self.serving.is_alive():
                from waitress import wasyncore
                server.trigger.pull_trigger(lambda: wasyncore.close_all(self.channels))
                self.serving.join(5)
            else:
                server.close()
            server.task_dispatcher.shutdown()


def main():
    output = threading.Lock()
    commands = queue.Queue()

    def emit(data):
        with output:
            print(json.dumps(data), flush=True, file=sys.__stdout__)

    health = PanelHealth(emit)

    def read_commands():
        # A synchronous preflight may be waiting for its own health reply.
        # Dispatch all actual MT5 operations serially on the original thread.
        try:
            for line in sys.stdin:
                msg = json.loads(line)
                if msg["action"] == "record_health_reply":
                    health.answer(msg)
                else:
                    commands.put(msg)
        finally:
            commands.put(None)

    bridge = Bridge(health)
    threading.Thread(target=read_commands, daemon=True).start()
    try:
        for msg in iter(commands.get, None):
            try:
                reply = dict(result=bridge.handle(msg))
            except Exception as exc:
                error = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else ""
                if not re.search("[ก-๙]", error) or re.search(r"https?://|[A-Za-z]:\\|[0-9]{7,}", error):
                    error = "ตรวจบัญชี สถานะ MT5 และการเชื่อมต่อก่อนทำต่อ"
                reply = dict(error=error)
            emit(dict(action=msg["action"], request=msg.get("request"), **reply))
    finally:
        bridge.close()


if __name__ == "__main__":
    main()
