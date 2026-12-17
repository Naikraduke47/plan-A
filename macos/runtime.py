"""Locate the same Wine server as MetaQuotes' macOS application."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".venv"
CORE = ROOT / "mt5-screen-trader"
APP = Path("/Applications/MetaTrader 5.app")
PREFIX = Path.home() / "Library/Application Support/net.metaquotes.wine.metatrader5"
WINE = APP / "Contents/SharedSupport/wine/bin/wine"
PYTHON = ENV / "win/python.exe"


def wine_env():
    if not WINE.is_file() or not (PREFIX / "system.reg").is_file():
        raise RuntimeError("ติดตั้ง MetaTrader 5 จาก MetaQuotes และเปิดแอปอย่างน้อยหนึ่งครั้งก่อน")
    env = os.environ.copy()
    for key in ("NONG_ZUUS_MANAGE", "NGROK_AUTHTOKEN", "NONG_ZUUS_EXPECTED_ACCOUNT", "LOCALAPPDATA"):
        env.pop(key, None)
    env.update(WINEPREFIX=str(PREFIX), WINEDEBUG="-all", OPENBLAS_NUM_THREADS="1", NONG_ZUUS_MAC="1",
               NONG_ZUUS_MAC_USER=Path.home().name)
    return env


def command(*args):
    if args[:2] in (("-m", "bridge"), ("-m", "agent_demo")):
        args = ("-m", "wine_profile", *args)
    return [str(WINE), str(PYTHON), "-X", "utf8", "-B", "-u", *args]
