"""Windows account picker. Only an explicit owner action may call MT5 login."""
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import time

from bot_status import account_label, inspect_state, mt5_status
from demo_target import SERVER, DemoTarget, read_target, read_trade_target
from first_run_ui import terminal_windows
from mt5_worker import worker_lock


class AccountError(ValueError):
    """Safe to display in the setup panel."""


@dataclass(frozen=True)
class Account:
    login: int = field(repr=False)
    kind: str
    source: str

    @property
    def label(self):
        if self.kind:
            return account_label(self.login, self.kind)
        return "บัญชี  ••••" + self.suffix

    @property
    def suffix(self):
        digits = str(self.login)
        return digits[-4:] if len(digits) > 4 else digits[-2:] if len(digits) > 2 else ""


@dataclass(frozen=True)
class AccountList:
    terminal: Path
    hwnd: int | None
    identity: str
    rows: tuple[Account, ...]
    navigator_read: bool = True


def configured_target(state):
    trade = state.parent / "trade-target.json"
    return read_trade_target(trade) if trade.exists() else read_target(state.parent / "demo-target.json")


def history_logins(terminal, root):
    """Only inspect numeric folder names under the matching installation and server."""
    folders = [terminal.parent]
    for folder in root.glob("?" * 32):
        if not re.fullmatch("[0-9a-fA-F]{32}", folder.name):
            continue
        try:
            origin = (folder / "origin.txt").read_text(encoding="utf-16-le").strip("\ufeff\0\r\n ")
            if Path(origin) == terminal.parent:
                folders.append(folder)
        except (OSError, UnicodeError):
            continue
    found = {}
    for folder in folders:
        try:
            for item in (folder / "bases" / SERVER / "trades").iterdir():
                if re.fullmatch("[1-9][0-9]{0,17}", item.name) and item.is_dir():
                    found[int(item.name)] = item.stat().st_mtime_ns
        except OSError:
            continue
    return sorted(found, key=found.get, reverse=True)


def navigator_ids(roots):
    # The Navigator can have a product root above Accounts. Ignore all other servers.
    for root in roots:
        for node in ([root] if root.text().strip() == "Accounts" else root.children()):
            if node.text().strip() != "Accounts":
                continue
            for server in node.children():
                if server.text().strip() != SERVER:
                    continue
                for entry in server.children():
                    match = re.match(r"^([1-9][0-9]{0,17})(?:\s*[:\-]|\s|$)", entry.text().strip())
                    if match:
                        yield int(match[1])


def navigator_logins(hwnd):
    import win32gui
    from pywinauto import Desktop

    trees = []
    def collect(child, _):
        if win32gui.GetClassName(child) == "SysTreeView32":
            trees.append(child)
        return True

    win32gui.EnumChildWindows(hwnd, collect, None)
    desktop = Desktop(backend="win32")
    found = False
    for handle in trees:
        tree = desktop.window(handle=handle).wrapper_object()
        for login in navigator_ids(tree.roots()):
            found = True
            yield login
    if not found:
        raise AccountError("อ่าน Navigator ไม่ได้")


def discover(state):
    import win32gui
    target = configured_target(state)
    hwnd = terminal_windows().get(target.terminal)
    rows = {}
    identity = ""
    navigator_read = False
    if hwnd:
        title = win32gui.GetWindowText(hwnd)
        match = re.match(r"^([0-9]+) - " + re.escape(SERVER) + r": (Demo|Real) Account - ", title)
        if match:
            active = DemoTarget(int(match[1]), target.terminal, SERVER, match[2].lower())
            identity = active.identity
            rows[active.login] = Account(active.login, active.account_type, "ใช้งานอยู่")
        try:
            for login in navigator_logins(hwnd):
                kind = target.account_type if login == target.login else ""
                rows.setdefault(login, Account(login, kind, "Navigator"))
            navigator_read = True
        except Exception:
            # Navigator can be hidden, unavailable or closed while enumerating.
            pass
    rows.setdefault(target.login, Account(target.login, target.account_type, "ตั้งค่าไว้"))
    root = Path(os.environ["APPDATA"]) / "MetaQuotes" / "Terminal"
    for login in history_logins(target.terminal, root):
        rows.setdefault(login, Account(login, "", "ประวัติ MT5"))
    return AccountList(target.terminal, hwnd, identity, tuple(rows.values()), navigator_read)


def check_management(state, identity):
    """Only the explicit account check may attach to an already open terminal."""
    from first_run import inspect_connected_account
    with worker_lock(state):
        def ready():
            s = inspect_state(state)
            return (s.mode == "stopped" and s.stop_set and s.health == "offline" and identity
                    and s.terminal.identity == identity and not s.terminal.issue)
        if not ready():
            return False
        path = configured_target(state).terminal
        hwnd = terminal_windows().get(path)
        if not hwnd:
            return False
        target = inspect_connected_account(path, demo_only=False, require_management=True)
        return target.identity == identity and terminal_windows().get(path) == hwnd and ready()


def can_switch(snapshot, listing, item):
    return bool(listing and listing.hwnd and listing.identity and item and item.suffix and item in listing.rows
                and item.source != "ใช้งานอยู่" and snapshot.terminal.identity == listing.identity
                and snapshot.mode == "stopped" and snapshot.stop_set and snapshot.health == "offline"
                and not snapshot.details.get("management_review"))


def switch_account(state, listing, item):
    """Switch the existing terminal only. Do not change the saved demo pin or start a worker."""
    import MetaTrader5 as mt5

    def guard():
        if (not can_switch(inspect_state(state), listing, item)
                or configured_target(state).terminal != listing.terminal
                or terminal_windows().get(listing.terminal) != listing.hwnd):
            raise AccountError("สถานะเปลี่ยนแล้ว หยุดบอท ปิดตัวรับ แล้วรีเฟรชบัญชีอีกครั้ง")

    with worker_lock(state):
        guard()
        try:
            if not mt5.initialize(path=str(listing.terminal), timeout=8000):
                raise AccountError("ติดต่อ MT5 ไม่ได้ กรุณาเปิด MT5 แล้วรีเฟรช")
            info, before = mt5.terminal_info(), mt5.account_info()
            kinds = {mt5.ACCOUNT_TRADE_MODE_DEMO: "demo", mt5.ACCOUNT_TRADE_MODE_REAL: "real"}
            if (not info or Path(info.path) != listing.terminal.parent or not before
                    or before.server != SERVER or before.trade_mode not in kinds
                    or before.login == item.login
                    or DemoTarget(before.login, listing.terminal, SERVER, kinds[before.trade_mode]).identity
                    != listing.identity):
                raise AccountError("บัญชีต้นทางไม่ตรงกับหน้าจอ กรุณารีเฟรชก่อนสลับ")
            guard()
            # No password parameter. MT5 alone manages its remembered credentials.
            if not mt5.login(item.login, server=SERVER, timeout=12000):
                raise AccountError("สลับไม่สำเร็จ ให้เข้าสู่ระบบใน MT5 แล้วกดรีเฟรช")
            for _ in range(20):
                info, actual = mt5.terminal_info(), mt5.account_info()
                if (info and info.connected and Path(info.path) == listing.terminal.parent
                        and actual and actual.server == SERVER and actual.login == item.login
                        and actual.trade_mode in kinds):
                    target = DemoTarget(actual.login, listing.terminal, SERVER, kinds[actual.trade_mode])
                    screen = mt5_status(target)
                    if screen.identity == target.identity and terminal_windows().get(listing.terminal) == listing.hwnd:
                        issue = screen.issue
                        if actual.margin_mode != mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING or not actual.trade_allowed:
                            issue = "ต้องใช้บัญชี Hedging ที่มีสิทธิ์เทรด"
                        return "สลับเป็น" + screen.account + " แล้ว • " + (issue or "บอทยังหยุดอยู่")
                time.sleep(.15)
            raise AccountError("ยังยืนยันบัญชีปลายทางไม่ได้ ตรวจ MT5 แล้วกดรีเฟรช")
        finally:
            mt5.shutdown()
