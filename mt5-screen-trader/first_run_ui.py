"""Windows dialogs for selecting a terminal and confirming the demo account shown in MT5."""
import os
from pathlib import Path
import subprocess

import pywintypes
import win32api
import win32con as wc
import win32gui
import win32process

from first_run import inspect_demo_account, save_confirmed_demo


def terminal_windows():
    """Find main MT5 windows on this desktop, including minimized terminals."""
    windows = {}

    def collect(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.GetClassName(hwnd) != "MetaQuotes::MetaTrader::5.00":
                return True
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            proc = win32api.OpenProcess(wc.PROCESS_QUERY_INFORMATION | wc.PROCESS_VM_READ, False, pid)
            try:
                path = Path(win32process.GetModuleFileNameEx(proc, 0))
            finally:
                proc.Close()
            if path.name.lower() == "terminal64.exe":
                windows[path] = hwnd
        except pywintypes.error:
            pass  # A window can close during enumeration.
        return True

    win32gui.EnumWindows(collect, None)
    return windows


def message(text, style):
    # Leave MT5 usable behind the dialog while the owner signs in or switches accounts.
    return win32gui.MessageBox(0, text, "Start Bot · ผูกบัญชีเดโม", style | wc.MB_SETFOREGROUND)


def browse_terminal(directory):
    while True:
        try:
            filename, _, _ = win32gui.GetOpenFileNameW(
                Title="เลือก terminal64.exe ของ MetaTrader 5 ที่ต้องการใช้",
                InitialDir=str(directory), Filter="MetaTrader 5 (terminal64.exe)\0terminal64.exe\0",
                Flags=wc.OFN_EXPLORER | wc.OFN_FILEMUSTEXIST | wc.OFN_PATHMUSTEXIST | wc.OFN_NOCHANGEDIR,
            )
        except pywintypes.error as exc:
            if exc.winerror in (0, 1223):
                return None
            raise
        if not filename:
            return None
        executable = Path(filename)
        if executable.name.lower() == "terminal64.exe" and executable.is_file():
            return executable
        message("กรุณาเลือกไฟล์ terminal64.exe ของ MetaTrader 5", wc.MB_OK | wc.MB_ICONWARNING)


def choose_terminal():
    running = terminal_windows()
    if len(running) == 1:
        return next(iter(running))
    program_files = Path(os.environ["ProgramFiles"])
    if not running:
        roots = {program_files, Path(os.environ.get("ProgramW6432") or program_files)}
        installed = {p for root in roots for p in root.glob("*/terminal64.exe") if p.is_file()}
        if len(installed) == 1:
            return installed.pop()
    return browse_terminal(program_files)


def open_terminal(terminal):
    hwnd = terminal_windows().get(terminal)
    if hwnd is None:
        subprocess.Popen([str(terminal)], cwd=terminal.parent)
        return
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, wc.SW_RESTORE)
    try:
        win32gui.SetForegroundWindow(win32gui.GetWindow(hwnd, wc.GW_ENABLEDPOPUP) or hwnd)
    except pywintypes.error:
        # Foreground activation is limited by Windows. Highlight the existing window.
        win32gui.FlashWindow(hwnd, True)


def run_setup():
    terminal = choose_terminal()
    while terminal is not None:
        try:
            open_terminal(terminal)
        except (OSError, pywintypes.error):
            if message("เปิด MT5 ไม่สำเร็จ ต้องการเลือกโปรแกรมอีกครั้งหรือไม่?",
                       wc.MB_YESNO | wc.MB_ICONWARNING) != wc.IDYES:
                return False
            terminal = browse_terminal(terminal.parent)
            continue
        answer = message(
            f"ใช้ MT5 ปกติหรือ MT5 ของ Castle Market ได้ทั้งสองแบบ\nเลือกเดโม Hedging บน CastleMarket-Server แล้วเปิดกราฟ GOLD\nถ้ายังไม่มีบัญชี ให้สร้างเดโมกับ Castle Market ก่อน แล้วกลับมาที่นี่\n{terminal}\n\n"
            "เมื่อล็อกอินแล้ว กลับมากด Yes เพื่อตรวจบัญชี\n"
            "กด No เพื่อเลือก MT5 จากโฟลเดอร์อื่น หรือ Cancel เพื่อออก",
            wc.MB_YESNOCANCEL | wc.MB_ICONINFORMATION,
        )
        if answer == wc.IDNO:
            terminal = browse_terminal(terminal.parent)
            continue
        if answer != wc.IDYES:
            return False
        try:
            target = inspect_demo_account(terminal)
            masked = str(target.login)[-4:]
            answer = message(f"ใช้เดโม ****{masked} บน {target.server} สำหรับการซ้อมหรือไม่?\n"
                             "Start Bot จะตรวจบัญชีที่เปิดอยู่ใน MT5 ตัวนี้ทุกครั้ง บัญชีจริงต้องยืนยันก่อนเริ่ม\n\n"
                             "กด Yes เพื่อบันทึก หรือ No เพื่อกลับไปเลือกบัญชีใน MT5",
                             wc.MB_YESNOCANCEL | wc.MB_ICONQUESTION | wc.MB_DEFBUTTON2)
            if answer == wc.IDNO:
                continue
            if answer != wc.IDYES:
                return False
            save_confirmed_demo(target)
            return True
        except ValueError as exc:
            if message(f"{exc}\n\nตรวจบัญชีใน MT5 แล้วกด Retry เพื่อลองอีกครั้ง",
                       wc.MB_RETRYCANCEL | wc.MB_ICONWARNING) != wc.IDRETRY:
                return False
    return False
