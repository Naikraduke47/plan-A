"""Locate the same Wine server as MetaQuotes' macOS application."""
import errno
import os
import socket
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".venv"
CORE = ROOT / "mt5-screen-trader"
APP = Path("/Applications/MetaTrader 5.app")
PREFIX = Path.home() / "Library/Application Support/net.metaquotes.wine.metatrader5"
WINE = APP / "Contents/SharedSupport/wine/bin/wine"
PYTHON = ENV / "win/python.exe"


def check_loopback_port(port):
    """Allow a quick restart after TCP close, but never take over a listener."""
    addr = ("127.0.0.1", port)
    with socket.socket() as sock:
        try:
            sock.bind(addr)
            return
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
            # macOS can allow a specific bind over a wildcard listener with
            # SO_REUSEADDR. Only retry after a definite refusal on loopback.
            with socket.socket() as probe:
                probe.settimeout(0.2)
                if probe.connect_ex(addr) != errno.ECONNREFUSED:
                    raise
    with socket.socket() as retry:
        retry.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        retry.bind(addr)
        retry.listen(1)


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
