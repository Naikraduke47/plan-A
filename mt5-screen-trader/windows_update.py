"""Apply a signed Windows update beside the existing installation. Never run first-time setup."""
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import shutil
import subprocess

import update_kit
from releases import VERSION

UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\NongZuus"


def idle(snapshot):
    return (snapshot.mode in ("stopped", "review") and snapshot.health == "offline"
            and snapshot.stop_set)


def reviewing(snapshot):
    return snapshot.mode == "review" or bool(snapshot.details.get("management_review"))


@contextmanager
def setup_lock():
    import win32event
    import win32api
    guard = win32event.CreateMutex(None, False, r"Local\NongZuus.Setup")
    try:
        if win32event.WaitForSingleObject(guard, 0) != win32event.WAIT_OBJECT_0:
            raise RuntimeError("another installer is running")
        try:
            yield
        finally:
            win32event.ReleaseMutex(guard)
    finally:
        win32api.CloseHandle(guard)


def register(root):
    subprocess.run([update_kit.powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                    "RemoteSigned", "-File", root/"uninstall.ps1", "-Register"],
                   cwd=root, check=True, timeout=60, capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)


def switch(root, exe, desktop, commit):
    """Change only the owned shortcut and uninstall entry, restoring both on failure."""
    import winreg
    import pythoncom
    from win32com.shell import shell

    def read_link(filename):
        # WScript.Shell converts Thai directories to '?' on non-Thai systems.
        iid = pythoncom.MakeIID("{000214F9-0000-0000-C000-000000000046}")  # IShellLinkW
        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, iid)
        link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(filename))
        return link

    def matches(link, folder):
        return (Path(link.GetPath(0)[0]) == exe
                and Path(link.GetWorkingDirectory()) == folder
                and link.GetArguments() == f'-B "{folder / "bot_status.py"}"')

    path = desktop/"NONG ZUUS..lnk"
    if not path.is_file() or path.is_symlink():
        raise ValueError("missing app shortcut")
    link = read_link(path)
    previous = Path(__file__).resolve().parent
    if not matches(link, previous):
        raise ValueError("shortcut changed")
    fresh = desktop/("ZUUS-"+secrets.token_hex(8)+".lnk")
    backup = fresh.with_suffix(".bak")
    try:
        link.SetWorkingDirectory(str(root))
        link.SetArguments(f'-B "{root / "bot_status.py"}"')
        link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(fresh), 0)
        if not matches(read_link(fresh), root):
            raise ValueError("invalid shortcut")
        shutil.copy2(path, backup)
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL)
        except FileNotFoundError:
            saved = None
        else:
            with key:
                saved = [winreg.EnumValue(key,i) for i in range(winreg.QueryInfoKey(key)[1])]
        try:
            register(root)
            os.replace(fresh, path)
            commit()
        except Exception:
            os.replace(backup, path)
            if saved is None:
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL)
                except FileNotFoundError:
                    pass
            else:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL) as key:
                    for name,value,kind in saved:
                        winreg.SetValueEx(key,name,0,kind,value)
            raise
    finally:
        fresh.unlink(missing_ok=True)
        backup.unlink(missing_ok=True)


def install(asset, state):
    import pythoncom
    from win32com.shell import shell, shellcon
    from bot_status import inspect_state
    from mt5_worker import worker_lock
    def guard():
        if not idle(inspect_state(state)):
            raise RuntimeError("bot or receiver busy")
        update_kit.idle_ports()

    # A stopped session can still have a worker reconciling an earlier order.
    with setup_lock(), worker_lock(state):
        guard()
        base = state.parent/"versions"
        base.mkdir(exist_ok=True)
        if base.resolve() != base.absolute():
            raise ValueError("unexpected install path")
        root = base/(asset.version+"-"+secrets.token_hex(5))
        update_kit.prepare(asset, root, "Windows", VERSION)
        # Never modify the shared interpreter behind the running panel.
        if ((root/"requirements-windows.txt").read_text(encoding="utf-8") !=
                Path(__file__).with_name("requirements-windows.txt").read_text(encoding="utf-8")):
            raise RuntimeError("runtime update required")
        exe = state.parent/"venv/Scripts/pythonw.exe"
        pythoncom.CoInitialize()
        try:
            desktop = Path(shell.SHGetFolderPath(0,shellcon.CSIDL_DESKTOPDIRECTORY,None,0))
            def activate(commit):
                guard()
                switch(root, exe, desktop, commit)
            update_kit.handover([exe, "-B", root/"bot_status.py"], root, activate)
        finally:
            pythoncom.CoUninitialize()
