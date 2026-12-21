"""User-scoped, guarded setup for a checkout or a read-only installer disk."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import json
import platform
from distribution import check, copy_payload, digest, payload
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


def setup(root):
    py = root / ".venv/mac/bin/python"
    subprocess.run([sys.executable, "-m", "venv", ".venv/mac"], cwd=root, check=True)
    subprocess.run([py, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                    "--only-binary=:all:", "-r", "macos/requirements.txt"], cwd=root, check=True, timeout=420)
    # Reuse only pinned installer downloads, never application data. setup.py
    # revalidates every digest before extracting and fetches missing files.
    import shutil
    cache = ROOT / ".venv/cache"
    if cache.is_dir() and not cache.is_symlink():
        target = root / ".venv/cache"
        target.mkdir(exist_ok=True)
        for file in cache.iterdir():
            if file.suffix in (".whl", ".zip") and not file.is_symlink() and file.is_file():
                shutil.copyfile(file, target / file.name)
    subprocess.run([py, "-B", "macos/setup.py", "--stage"], cwd=root, check=True, timeout=420)
    (root / ".venv/panel.lock").touch()
    return py


def activate(root, commit=None):
    import setup as mac_setup
    from distribution import icon_files, fingerprint, record
    check(SUPPORT / "launcher.json")
    check(SUPPORT / "launcher.new")
    original = mac_setup.ROOT
    paths = icon_files()
    for path in paths:
        check(path)
    previous_manifest = SUPPORT / "launcher.json"
    known = 2
    if previous_manifest.exists():
        expected = json.loads(previous_manifest.read_text())
        if not isinstance(expected, list) or len(expected) not in (2, len(paths)) or any(
                path.exists() and fingerprint(path) != value for path,value in zip(paths, expected)):
            raise ValueError("modified shortcut")
        known = len(expected)
    # An older receipt covers only the original Desktop files. Do not take over
    # a user-created ICNS or an unrelated Applications bundle during migration.
    if any(p.exists() for p in paths[known:]):
        raise ValueError("untracked launcher files")
    previous = [p.read_bytes() if p.exists() else None for p in paths]
    missing_dirs = {folder for p in paths for folder in p.parents
                    if folder.name in ("NONG ZUUS.app", "Contents", "MacOS", "Resources") and not folder.exists()}
    record(root)
    marker = SUPPORT / "launcher.new"
    if marker.exists():
        raise ValueError("launcher file conflict")
    try:
        mac_setup.ROOT = root
        mac_setup.shortcut()
        marker.write_text(json.dumps([fingerprint(path) for path in paths]))
        saved = previous_manifest.read_bytes() if previous_manifest.exists() else None
        marker.replace(previous_manifest)
        if commit:
            try:
                commit()
            except Exception:
                if saved is None:
                    previous_manifest.unlink()
                else:
                    previous_manifest.write_bytes(saved)
                raise
    except Exception:
        for path, data in zip(paths, previous):
            if data is not None:
                if not path.exists() or path.read_bytes() != data:
                    path.write_bytes(data)
            elif path.is_file():
                path.unlink()
        for folder in sorted(missing_dirs, key=lambda d: -len(d.parts)):
            try:
                folder.rmdir()
            except OSError:
                pass
        raise
    finally:
        mac_setup.ROOT = original


def deploy(source, *, switch=None):
    destination = SUPPORT / "versions"
    check(destination)
    destination.mkdir(mode=0o700, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="mac-", dir=destination))
    try:
        copy_payload(source, root)
        py = setup(root)
        for name in payload(source):
            if digest(root / name) != digest(source / name):
                raise ValueError("incomplete installation")
        if switch:
            switch(root, py)
        else:
            activate(root)
    except Exception:
        # A partially prepared private runtime is still removable by the owner.
        from distribution import receipt, record
        if not receipt(root).exists():
            record(root)
        raise
    return root, py


@contextmanager
def maintenance():
    check(SUPPORT)
    for name in ("panel.lock", "demo.lock"):
        check(SUPPORT / name)
    with exclusive(SUPPORT / "panel.lock"), exclusive(SUPPORT / "demo.lock"):
        ensure_idle()
        yield


def supported():
    arch = platform.machine()
    if (sys.platform != "darwin" or not (3,11) <= sys.version_info[:2] <= (3,14)
            or int(platform.mac_ver()[0].split(".")[0]) < 13 or arch not in {"x86_64","arm64"}):
        return False
    return arch != "arm64" or subprocess.run(["/usr/bin/arch", "-x86_64", "/usr/bin/true"]).returncode == 0


def main():
    os.umask(0o077)
    bundled = "--bundle" in sys.argv
    if bundled and (ROOT.name != "source" or ROOT.parent.name != "Resources" or (ROOT / ".git").exists()):
        raise ValueError("bundle mode requires a packaged application")
    if not supported():
        print("ต้องใช้ macOS 13 ขึ้นไป และ Rosetta บน Apple Silicon")
        subprocess.run(["/usr/bin/open", "https://support.apple.com/102527"])
        return 24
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
        with maintenance():
            root, py = deploy(ROOT)
    except (ValueError, RuntimeError, subprocess.CalledProcessError):
        print("ยังติดตั้งไม่สำเร็จ ตรวจไฟล์และส่วนประกอบแล้วลองใหม่")
        return 25
    except (BlockingIOError, OSError) as exc:
        print("ตรวจว่าออกจากบอทแล้วและพอร์ตว่าง", type(exc).__name__)
        return 23
    if not bundled and "--install-only" not in sys.argv:
        os.chdir(root)
        os.execv(py, [str(py), "-B", "macos/panel.py", "--settings"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
