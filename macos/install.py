"""User-scoped, guarded setup for a checkout or a read-only installer disk."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile

from runtime import ROOT, wine_env, APP, PREFIX, WINE

SUPPORT = Path.home() / "Library/Application Support/NONG ZUUS"
MT5_URL = "https://www.metatrader5.com/en/terminal/help/start_advanced/install_mac"


@contextmanager
def exclusive(lock):
    lock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with lock.open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def ensure_idle():
    for port in (8765, 4040):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))


def prepare(source, destination):
    # Keep the active version and its private runtime intact on a failed upgrade.
    destination.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix="mac-", dir=destination))
    shutil.copytree(source, stage, dirs_exist_ok=True)
    return stage


def setup(root):
    py = root / ".venv/mac/bin/python"
    subprocess.run([sys.executable, "-m", "venv", ".venv/mac"], cwd=root, check=True)
    subprocess.run([py, "-m", "pip", "install", "-r", "macos/requirements.txt"], cwd=root, check=True)
    subprocess.run([py, "-B", "macos/setup.py"], cwd=root, check=True)
    return py


def main():
    os.umask(0o077)
    bundled = "--bundle" in sys.argv
    if bundled and (ROOT.name != "source" or ROOT.parent.name != "Resources" or (ROOT / ".git").exists()):
        raise ValueError("bundle mode requires a packaged application")
    if not APP.is_dir():
        subprocess.run(["/usr/bin/open", MT5_URL])
        print("ติดตั้ง MetaTrader 5 ใน Applications แล้วเปิดครั้งแรกก่อนติดตั้งบอท")
        return 21
    if not WINE.is_file() or not (PREFIX / "system.reg").is_file():
        subprocess.run(["/usr/bin/open", str(APP)])
        print("รอ MT5 เตรียม Wine แล้วเปิดตัวติดตั้งอีกครั้ง")
        return 22
    wine_env()
    try:
        with exclusive(SUPPORT / "panel.lock"):
            ensure_idle()
            if not bundled:
                with exclusive(ROOT / ".venv/panel.lock"):
                    py = setup(ROOT)
            else:
                root = prepare(ROOT, SUPPORT / "versions")
                py = setup(root)
    except (BlockingIOError, OSError) as exc:
        print("ตรวจว่าออกจากบอทแล้วและพอร์ตว่าง", type(exc).__name__)
        return 23
    if not bundled and "--install-only" not in sys.argv:
        os.chdir(ROOT)
        os.execv(py, [str(py), "-B", "macos/panel.py", "--settings"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
