"""Load the explicitly selected local demo account and executable once per worker."""
from dataclasses import dataclass
from functools import lru_cache
import json
import os
from pathlib import Path


@dataclass(frozen=True)
class DemoTarget:
    login: int
    terminal: Path


def read_target(path):
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(obj, dict) or set(obj) != {"login", "terminal"}:
            raise ValueError
        login = obj["login"]
        terminal = Path(obj["terminal"])
        if type(login) is not int or login <= 0 or not terminal.is_absolute():
            raise ValueError
        if terminal.name.lower() != "terminal64.exe" or not terminal.is_file():
            raise ValueError
    except (OSError, TypeError, ValueError) as exc:
        raise ValueError(f"Configure the demo login and full MT5 terminal64.exe path in {path}") from exc
    return DemoTarget(login, terminal)


@lru_cache(maxsize=1)
def local_target():
    return read_target(Path(os.environ["LOCALAPPDATA"]) / "MT5ScreenTrader" / "demo-target.json")
