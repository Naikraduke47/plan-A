"""Windows account picker. Only an explicit owner action may call MT5 login."""
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import time

from bot_status import account_label, inspect_state, mt5_status
import mt5_labels as labels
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
    issue: str = ""
    bound: bool = True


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
        names = ("Accounts", "บัญชี", "บัญชีซื้อขาย")
        for node in ([root] if root.text().strip() in names else root.children()):
            if node.text().strip() not in names:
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
    from pywinauto.controls.common_controls import TreeViewWrapper

    trees = []
    def collect(child, _):
        if "systreeview32" in win32gui.GetClassName(child).lower().split("."):
            trees.append(child)
        return True

    win32gui.EnumChildWindows(hwnd, collect, None)
    found = False
    for handle in trees:
        try:
            entries = tuple(navigator_ids(TreeViewWrapper(handle).roots()))
        except Exception:
            # Charts and plug-ins can own unrelated trees. Keep checking the others.
            continue
        for login in entries:
            found = True
            yield login
    if not found:
        raise AccountError("อ่าน Navigator ไม่ได้")


def discover(state):
    import win32gui
    windows = terminal_windows()
    try:
        target = configured_target(state)
    except (ValueError, OSError):
        from first_run import needs_setup
        try:
            unbound = needs_setup(state.parent)
        except (ValueError, OSError):
            unbound = False
        if not unbound:
            raise AccountError("ไม่พบ MT5 ตามตำแหน่งที่ผูกไว้ ตรวจการติดตั้งเดิมก่อน") from None
        if len(windows) != 1:
            raise AccountError("เปิด MT5 เพียงตัวที่ต้องการ แล้วล็อกอินเดโมและกดรีเฟรช")
        target = None
    path = target.terminal if target else next(iter(windows))
    hwnd = windows.get(path)
    rows = {}
    identity = ""
    navigator_read = False
    issue = ("เปิด MT5 คนละตัว • กดเปิด MT5 ในหน้านี้" if windows else
             "ยังไม่เปิด MT5 • กดเปิด MT5 แล้วล็อกอินและรีเฟรช")
    if hwnd:
        title = win32gui.GetWindowText(hwnd)
        pattern = labels.ACCOUNT
        match = re.match(pattern, title)
        issue = "ตรวจการเข้าสู่ระบบและประเภทบัญชีใน MT5 แล้วกดรีเฟรช"
        if match and match[2] != SERVER:
            issue = "เซิร์ฟเวอร์ไม่ตรง • เลือก CastleMarket-Server ใน MT5"
        elif match:
            active = DemoTarget(int(match[1]), path, SERVER, labels.KINDS[match[3]])
            identity = active.identity
            rows[active.login] = Account(active.login, active.account_type, "ใช้งานอยู่")
            issue = ""
        try:
            ids = tuple(navigator_logins(hwnd))
            for login in ids:
                kind = target.account_type if target and login == target.login else ""
                rows.setdefault(login, Account(login, kind, "Navigator"))
            navigator_read = bool(ids) and (not identity or active.login in ids)
        except Exception:
            # Navigator can be hidden, unavailable or closed while enumerating.
            pass
        if identity and not navigator_read:
            issue = "พบบัญชีปัจจุบัน • หากรายชื่อไม่ครบ กด Ctrl+N ใน MT5 เปิด Accounts แล้วรีเฟรช"
    if target:
        rows.setdefault(target.login, Account(target.login, target.account_type, "ตั้งค่าไว้"))
    if os.environ.get("APPDATA"):
        root = Path(os.environ["APPDATA"]) / "MetaQuotes" / "Terminal"
        try:
            for login in history_logins(path, root):
                rows.setdefault(login, Account(login, "", "ประวัติ MT5"))
        except OSError:
            pass  # History is optional. Keep the results from this open terminal.
    if hwnd:
        again = re.match(pattern, win32gui.GetWindowText(hwnd))
        if (terminal_windows().get(path) != hwnd or
                (match.groups() if match else ()) != (again.groups() if again else ())):
            raise AccountError("หน้าต่างหรือบัญชี MT5 เปลี่ยนระหว่างอ่าน กดรีเฟรชอีกครั้ง")
    return AccountList(path, hwnd, identity, tuple(rows.values()), navigator_read, issue, bool(target))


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
    return bool(listing and listing.bound and listing.hwnd and listing.identity and item and item.suffix and item in listing.rows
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
