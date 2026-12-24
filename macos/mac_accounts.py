"""Wine-side account discovery and one-shot, owner-confirmed switching."""
from collections import Counter
from dataclasses import dataclass
import os
from pathlib import Path
import re
import secrets
import time

import MetaTrader5 as mt5
import win32gui
import win32process
from bot_status import inspect_state, mt5_status
import mt5_labels as labels
from demo_target import DemoTarget, SERVER
from first_run_ui import terminal_windows
from mt5_accounts import Account, AccountError, AccountList, can_switch, configured_target
from mt5_worker import worker_lock
from wine_navigator import navigator

STALE = "รายการหรือบัญชีเปลี่ยนไป กรุณารีเฟรชแล้วเลือกใหม่"
UNKNOWN = "ยังยืนยันบัญชีปลายทางไม่ได้ ตรวจ MT5 แล้วกดรีเฟรช • หากไม่มีรหัสที่บันทึกไว้ ให้เข้าสู่ระบบใน MT5 เอง"
ACTIVE = "ใช้งานอยู่"
LIFETIME = 120


def local(path):
    # Wine maps Z: to the host filesystem. Never follow a junction or symlink
    # out of the prefix to search for accounts.
    return (path.is_absolute() and path.drive.lower() == "c:" and ".." not in path.parts
            and all(not p.is_symlink() and not p.is_junction() for p in (path, *path.parents)))


def history(terminal):
    root = Path(os.environ["APPDATA"]) / "MetaQuotes/Terminal"
    folders = [terminal.parent]
    if local(root) and root.is_dir():
        for folder in root.glob("?" * 32):
            if not re.fullmatch("[0-9a-fA-F]{32}", folder.name):
                continue
            origin = folder / "origin.txt"
            if not local(origin) or not origin.is_file() or origin.stat().st_size > 4096:
                continue
            try:
                name = origin.read_text(encoding="utf-16-le").strip("\ufeff\0\r\n ")
                if Path(name) == terminal.parent:
                    folders.append(folder)
            except (OSError, UnicodeError):
                continue
    found = {}
    for folder in folders:
        trades = folder / "bases" / SERVER / "trades"
        if local(trades) and trades.is_dir():
            for item in trades.iterdir():
                if re.fullmatch("[1-9][0-9]{0,17}", item.name) and local(item) and item.is_dir():
                    found[int(item.name)] = item.stat().st_mtime_ns
    return sorted(found, key=found.get, reverse=True)


def window(path):
    hwnd = terminal_windows().get(path)
    return (hwnd, win32process.GetWindowThreadProcessId(hwnd)[1]) if hwnd else (None, None)


@dataclass(frozen=True)
class Listing(AccountList):
    pid: int | None = None
    history_read: bool = True


# A missing account label is not proof of a real account. Only an explicit
# check or a confirmed switch may establish the type, never a background poll.
VERIFY = "กดตรวจสอบบัญชี MT5 เพื่อยืนยันประเภทบัญชี"
_proof = None


def title_key(title):
    english = labels.ACCOUNT.match(title)
    if english and english[3] in ("Demo Account", "Real Account") and title[english.end():].startswith("Hedge - "):
        return None
    m = re.match(r"^([1-9][0-9]{0,17}) - " + re.escape(SERVER) +
                 r"(?:: (" + "|".join(labels.KINDS) + r"))? - (?:" + "|".join(labels.HEDGES) + r") - ", title)
    return (int(m[1]), labels.KINDS.get(m[2]), m[0]) if m else None


def verified_title(path, hwnd, title):
    global _proof
    key = title_key(title)
    if _proof and key:
        target, handle, pid, prefix = _proof
        if (path == target.terminal and handle == hwnd and prefix == key[2]
                and win32process.GetWindowThreadProcessId(hwnd)[1] == pid):
            return target
    _proof = None
    return None


def attest(target, handle, pid):
    global _proof
    _proof = None
    if window(target.terminal) != (handle, pid):
        return False
    key = title_key(win32gui.GetWindowText(handle))
    if (not key or target.server != SERVER or target.login != key[0]
            or key[1] and target.account_type != key[1]):
        return False
    current, account = api_identity(target.terminal)
    if (current != target or not account.trade_allowed
            or account.margin_mode != mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING
            or window(target.terminal) != (handle, pid)
            or title_key(win32gui.GetWindowText(handle)) != key):
        return False
    _proof = (target, handle, pid, key[2])
    return True


def confirm_first_demo(target, handle):
    """The initial binding has no stored identity to verify against yet."""
    if target.account_type != "demo":
        raise AccountError(STALE)
    if not title_key(win32gui.GetWindowText(handle)):
        return
    pid = win32process.GetWindowThreadProcessId(handle)[1]
    try:
        if (window(target.terminal) != (handle, pid) or not mt5.initialize(path=str(target.terminal), timeout=8000)
                or not attest(target, handle, pid)):
            raise AccountError(STALE)
    finally:
        mt5.shutdown()


def verify_active(state):
    """Confirm the open account without clearing a previous session's review."""
    global _proof

    def snapshot():
        s = inspect_state(state)
        if s.mode not in ("stopped", "review") or not s.stop_set:
            raise AccountError("รอให้บอทหยุดก่อนตรวจสอบบัญชี MT5")
        if s.health != "offline":
            raise AccountError("ปิดตัวรับสัญญาณก่อนตรวจสอบบัญชี MT5")
        return s

    with worker_lock(state):
        profile = configured_target(state)
        path = profile.terminal
        before = snapshot()
        handle, pid = window(path)
        if not handle:
            raise AccountError("เปิด MT5 ตัวที่ใช้ติดตั้ง แล้วเข้าสู่ระบบ")
        if before.terminal.issue != VERIFY:
            raise AccountError(before.terminal.issue or "สถานะบัญชีเปลี่ยน กรุณาตรวจบัญชี MT5 อีกครั้ง")
        key = title_key(win32gui.GetWindowText(handle))
        if not key:
            raise AccountError("ตรวจบัญชีและเซิร์ฟเวอร์ใน MT5 แล้วลองอีกครั้ง")
        try:
            if not mt5.initialize(path=str(path), timeout=8000):
                raise AccountError("เชื่อมต่อ MT5 ไม่ได้ กรุณาตรวจการเข้าสู่ระบบ")
            target, _ = api_identity(path)
            if not target or not attest(target, handle, pid):
                raise AccountError("ข้อมูลบัญชีหรือสิทธิ์ไม่ตรงกับ MT5 กรุณาตรวจอีกครั้ง")
            after = snapshot()
            if (before.mode, before.session, before.stop_token) != (after.mode, after.session, after.stop_token):
                raise AccountError("สถานะบอทเปลี่ยน กรุณาตรวจสถานะหยุดอีกครั้ง")
            if (configured_target(state) != profile or window(path) != (handle, pid)
                    or title_key(win32gui.GetWindowText(handle)) != key or after.terminal.identity != target.identity):
                raise AccountError("บัญชีหรือหน้าต่าง MT5 เปลี่ยน กรุณาตรวจบัญชีอีกครั้ง")
            if after.terminal.issue:
                raise AccountError(after.terminal.issue)
            return target.identity
        except Exception:
            # attest publishes a proof for inspect_state. Discard it if any recheck fails.
            _proof = None
            raise
        finally:
            mt5.shutdown()


def discover(state):
    from first_run import needs_setup
    try:
        target = None if needs_setup(state.parent) else configured_target(state)
    except (OSError, ValueError, TypeError, KeyError):
        raise AccountError("การตั้งค่า MT5 เดิมเสีย กรุณาซ่อมการติดตั้งก่อน") from None
    if not target:
        opened = terminal_windows()
        if not opened:
            raise AccountError("ยังไม่เปิด MT5 • เปิดแล้วล็อกอินเดโมและกดรีเฟรช")
        if len(opened) != 1:
            raise AccountError("เปิด MT5 เพียงตัวเดียวก่อนผูกเดโม")
    path = target.terminal if target else next(iter(opened))
    if not local(path):
        raise AccountError("ตรวจตำแหน่ง MT5 ภายใน Wine ของ MetaTrader 5")
    hwnd, pid = window(path)
    rows, identity, nav, complete = {}, "", [], True
    issue = ""
    if not hwnd:
        issue = "เปิด MT5 คนละตัว • เปิดตัวที่ผูกไว้" if terminal_windows() else "ยังไม่เปิด MT5"
    else:
        pattern = labels.ACCOUNT
        title = win32gui.GetWindowText(hwnd)
        match = pattern.match(title)
        verified = verified_title(path, hwnd, title)
        if verified:
            active = verified
            identity = active.identity
            rows[active.login] = Account(active.login, active.account_type, ACTIVE)
        elif title_key(title):
            issue = VERIFY
        elif not match:
            issue = ("ตรวจชื่อบัญชีและเซิร์ฟเวอร์ใน MT5" if re.match(r"^\d+ - ", title)
                     else "ยังไม่พบการล็อกอิน • เข้าสู่ระบบใน MT5")
        elif match[2] != SERVER:
            issue = "เซิร์ฟเวอร์ไม่ตรง • เลือก CastleMarket-Server"
        else:
            active = DemoTarget(int(match[1]), path, SERVER, labels.KINDS[match[3]])
            identity = active.identity
            rows[active.login] = Account(active.login, active.account_type, ACTIVE)
        try:
            nav = navigator(hwnd, pid)
        except Exception:
            nav = []
        for login in nav:
            kind = target.account_type if target and login == target.login else ""
            rows.setdefault(login, Account(login, kind, "Navigator"))
        if identity and active.login not in nav:
            complete = False
    if target:
        rows.setdefault(target.login, Account(target.login, target.account_type, "ตั้งค่าไว้"))
    try:
        for login in history(path):
            rows.setdefault(login, Account(login, "", "ประวัติ MT5"))
    except OSError:
        complete = False
    if window(path) != (hwnd, pid):
        raise AccountError(STALE)
    if hwnd:
        latest = win32gui.GetWindowText(hwnd)
        if title_key(latest) != title_key(title):
            raise AccountError(STALE)
        again = pattern.match(latest)
        if (match.groups() if match else ()) != (again.groups() if again else ()):
            raise AccountError(STALE)
    return Listing(path, hwnd, identity, tuple(rows.values()), navigator_read=bool(nav), issue=issue,
                   bound=bool(target), pid=pid, history_read=complete)


def api_identity(path):
    info, account = mt5.terminal_info(), mt5.account_info()
    kinds = {mt5.ACCOUNT_TRADE_MODE_DEMO: "demo", mt5.ACCOUNT_TRADE_MODE_REAL: "real"}
    if (not info or not info.connected or Path(info.path) != path.parent or not account
            or account.server != SERVER or account.trade_mode not in kinds):
        return None, None
    return DemoTarget(account.login, path, SERVER, kinds[account.trade_mode]), account


class Picker:
    def __init__(self, state):
        self.state = state
        self.clear()

    def clear(self):
        self.listing = None
        self.tokens = {}
        self.until = 0

    def invalidate(self, identity):
        current = self.listing
        if current and ((current.bound and current.identity and current.identity != identity) or time.monotonic() >= self.until
                        or window(current.terminal) != (current.hwnd, current.pid)):
            self.clear()
            return True
        return False

    def scan(self):
        self.clear()
        listing = discover(self.state)
        counts = Counter(row.suffix for row in listing.rows)
        rows = []
        for row in listing.rows:
            collision = counts[row.suffix] > 1
            token = ""
            if (listing.bound and listing.identity and listing.navigator_read and listing.history_read
                    and row.source != ACTIVE and row.suffix and not collision):
                token = secrets.token_urlsafe(24)
                self.tokens[token] = row
            label = row.label if row.kind else "ยังไม่ทราบประเภท  ••••" + row.suffix
            rows.append(dict(label=label, suffix=row.suffix, source=row.source,
                             token=token, collision=collision))
        self.listing = listing
        self.until = time.monotonic() + LIFETIME
        return dict(identity=listing.identity, issue=listing.issue, checked=time.strftime("%H:%M:%S"), opened=bool(listing.hwnd), rows=rows,
                    complete=listing.navigator_read and listing.history_read)

    def switch(self, token, confirmed):
        listing, item, until = self.listing, self.tokens.get(token), self.until
        self.clear()  # Consume before any API call, including unsuccessful attempts.
        if not listing or not item or confirmed is not True:
            raise AccountError(STALE)

        def guard():
            now = inspect_state(self.state)
            if (not can_switch(now, listing, item) or now.terminal.issue
                    or configured_target(self.state).terminal != listing.terminal
                    or window(listing.terminal) != (listing.hwnd, listing.pid)
                    or time.monotonic() >= until):
                raise AccountError(STALE)

        with worker_lock(self.state):
            guard()
            try:
                if not mt5.initialize(path=str(listing.terminal), timeout=8000):
                    raise AccountError("ติดต่อ MT5 ไม่ได้ กรุณารีเฟรช")
                if discover(self.state) != listing:
                    raise AccountError(STALE)
                before, _ = api_identity(listing.terminal)
                if not before or before.identity != listing.identity or before.login == item.login:
                    raise AccountError(STALE)
                guard()
                if not mt5.login(item.login, server=SERVER, timeout=12000):
                    raise AccountError(UNKNOWN)
                for _ in range(20):
                    if window(listing.terminal) != (listing.hwnd, listing.pid):
                        break
                    target, actual = api_identity(listing.terminal)
                    if (target and target.login == item.login
                            and (not item.kind or item.kind == target.account_type)):
                        if title_key(win32gui.GetWindowText(listing.hwnd)):
                            if not attest(target, listing.hwnd, listing.pid):
                                time.sleep(.15)
                                continue
                        screen = mt5_status(target)
                        if (screen.identity == target.identity
                                and window(listing.terminal) == (listing.hwnd, listing.pid)):
                            issue = screen.issue
                            if actual.margin_mode != mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING:
                                issue = "ต้องใช้บัญชี Hedging"
                            elif not actual.trade_allowed:
                                issue = "บัญชีไม่มีสิทธิ์เทรด"
                            return "สลับเป็น" + screen.account + " แล้ว • " + (
                                "ยังไม่พร้อมเริ่ม • " + issue if issue else "กดตรวจสอบบัญชี MT5 ก่อนเริ่ม")
                    time.sleep(.15)
                raise AccountError(UNKNOWN)
            finally:
                mt5.shutdown()
