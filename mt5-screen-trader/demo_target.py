"""Pin the account, instrument and MT5 executable for a worker session."""
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path


SERVER = "CastleMarket-Server"
SYMBOL = "GOLD"


@dataclass(frozen=True)
class DemoTarget:
    login: int
    terminal: Path
    server: str = SERVER
    account_type: str = "demo"
    broker_symbol: str | None = None

    @property
    def symbol(self):
        return self.broker_symbol or SYMBOL

    @property
    def identity(self):
        # Store the binding, without writing another copy of the account number into logs.
        fields = (self.login, self.account_type, self.server, self.symbol, str(self.terminal).casefold())
        return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def read_target(path):
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(obj, dict) or set(obj) not in ({"login", "terminal"}, {"login", "terminal", "server"}):
            raise ValueError
        login = obj["login"]
        terminal = Path(obj["terminal"])
        server = obj.get("server", SERVER)
        if server != SERVER:
            raise ValueError
        if type(login) is not int or login <= 0 or not terminal.is_absolute():
            raise ValueError
        if terminal.name.lower() != "terminal64.exe" or not terminal.is_file():
            raise ValueError
    except (OSError, TypeError, ValueError) as exc:
        raise ValueError(f"Configure the demo login and full MT5 terminal64.exe path in {path}") from exc
    return DemoTarget(login, terminal, server)


@lru_cache(maxsize=1)
def _demo_target():
    return read_target(Path(os.environ["LOCALAPPDATA"]) / "MT5ScreenTrader" / "demo-target.json")


def read_trade_target(path):
    """An explicit desktop-only account pin. Reject invalid profiles without fallback."""
    obj = json.loads(path.read_text(encoding="utf-8-sig"))
    required = {"login", "server", "terminal", "account_type", "symbol"}
    # Older profiles include max_lot. Keep their account binding across upgrades.
    if not isinstance(obj, dict) or set(obj) not in (required, required | {"max_lot"}):
        raise ValueError("invalid trade-target.json fields")
    terminal = Path(obj["terminal"])
    if (type(obj["login"]) is not int or obj["login"] <= 0 or obj["account_type"] not in ("real", "demo")
            or obj["server"] != SERVER
            or obj["symbol"] != SYMBOL
            or not terminal.is_absolute() or terminal.name.lower() != "terminal64.exe" or not terminal.is_file()):
        raise ValueError("invalid account, terminal or gold symbol in trade-target.json")
    return DemoTarget(obj["login"], terminal, obj["server"], obj["account_type"], obj["symbol"])


_desktop_target = None


def use_desktop_target(*, for_session=False):
    """Demo tools retain their saved pin. Only an interactive Start selects a new session."""
    global _desktop_target
    path = Path(os.environ["LOCALAPPDATA"]) / "MT5ScreenTrader" / "trade-target.json"
    target = read_trade_target(path) if path.exists() else _demo_target()
    if for_session:
        from first_run import inspect_connected_account
        from first_run_ui import terminal_windows
        if target.terminal not in terminal_windows():
            raise ValueError("เปิด MT5 ตัวที่ใช้ติดตั้ง ล็อกอินบัญชีที่ต้องการ แล้วเปิดกราฟ GOLD")
        target = inspect_connected_account(target.terminal, demo_only=False)
    _desktop_target = target
    return _desktop_target


def local_target():
    return _desktop_target or _demo_target()
