"""Small Win32 subset of the MT5 form interface for Wine, which lacks Windows UIA."""
import ctypes
from ctypes import wintypes
import time

import mt5_labels
import win32api
import win32con as wc
import win32gui as gui

_send = ctypes.WinDLL("user32", use_last_error=True).SendMessageTimeoutW
_send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                  wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_ssize_t)]
_send.restype = ctypes.c_ssize_t


def send(hwnd, message, wparam=0, lparam=0):
    result = ctypes.c_ssize_t()
    if not _send(hwnd, message, wparam, lparam, wc.SMTO_ABORTIFHUNG, 1000, ctypes.byref(result)):
        raise OSError("MT5 control did not respond")
    return result.value


def read_text(hwnd):
    # GetWindowText cannot retrieve another process's edit contents on Windows.
    buf = ctypes.create_unicode_buffer(1024)
    count = send(hwnd, wc.WM_GETTEXT, len(buf), ctypes.addressof(buf))
    if count < 0 or count >= len(buf) - 1:
        raise ValueError("MT5 field too long")
    return buf.value


class Control:
    def __init__(self, handle):
        self.handle = handle

    def child_window(self, **criteria):
        return Lookup(self, **criteria)

    def window_text(self):
        return read_text(self.handle)

    get_value = window_text

    def is_enabled(self):
        return gui.IsWindowEnabled(self.handle)

    def is_visible(self):
        return gui.IsWindowVisible(self.handle)

    def invoke(self):
        # Only the two tab selectors may use this method. Submission uses the
        # shared worker's separate authorization and ticket reconciliation.
        cid = gui.GetDlgCtrlID(self.handle)
        if (cid not in (11116, 11118) or not mt5_labels.button_caption(cid, self.window_text())
                or not self.is_enabled() or not self.is_visible()):
            raise ValueError("unexpected MT5 tab")
        send(self.handle, wc.BM_CLICK)

    def descendants(self, **criteria):
        if criteria.get("title") == "New Order" and win32api.GetAsyncKeyState(wc.VK_MENU) & 0x8000:
            raise ValueError("ปล่อยปุ่ม Option ใน MT5 แล้วลองใหม่")
        # Wine has no UIA menu provider. Use OrderForm's directed F9 fallback.
        return []


class Lookup:
    def __init__(self, parent, *, auto_id, control_type=None, class_name=None, title=None, visible_only=True):
        self.parent = parent
        self.cid = int(auto_id)
        self.kind = class_name or {"Text": "Static", "Button": "Button", "Edit": "Edit",
                                   "ComboBox": "ComboBox"}.get(control_type)
        self.title, self.visible = title, visible_only

    def find(self, timeout):
        root = self.parent.wrapper_object() if isinstance(self.parent, Lookup) else self.parent
        deadline = time.monotonic() + timeout
        while True:
            matches = []

            def collect(hwnd, _):
                if gui.GetDlgCtrlID(hwnd) == self.cid and (not self.visible or gui.IsWindowVisible(hwnd)):
                    if not self.kind or gui.GetClassName(hwnd).casefold() == self.kind.casefold():
                        matches.append(hwnd)
                return True

            gui.EnumChildWindows(root.handle, collect, None)
            if self.title:
                matches = [h for h in matches if read_text(h).replace("&", "") == self.title]
            if len(matches) > 1:
                raise ValueError(f"ambiguous MT5 control {self.cid}")
            if matches:
                return Control(matches[0])
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.04)

    def exists(self, timeout):
        return self.find(timeout) is not None

    def wrapper_object(self):
        found = self.find(1)
        if not found:
            raise ValueError(f"missing MT5 control {self.cid}")
        return found

    def child_window(self, **criteria):
        return Lookup(self, **criteria)


class Desktop:
    def __init__(self, *, backend):
        pass

    def window(self, *, handle):
        return Control(handle)


class ComboBoxWrapper(Control):
    def item_texts(self):
        count = send(self.handle, wc.CB_GETCOUNT)
        if not 0 < count <= 32:
            raise ValueError("invalid expiration options")
        items = []
        for i in range(count):
            size = send(self.handle, wc.CB_GETLBTEXTLEN, i)
            if not 0 <= size < 512:
                raise ValueError("invalid expiration label")
            buf = ctypes.create_unicode_buffer(512)
            if send(self.handle, wc.CB_GETLBTEXT, i, ctypes.addressof(buf)) < 0:
                raise ValueError("cannot read expiration option")
            items.append(buf.value)
        return items

    def select(self, name):
        items = self.item_texts()
        if items.count(name) != 1 or not self.is_enabled():
            raise ValueError("ambiguous expiration option")
        index = items.index(name)
        if send(self.handle, wc.CB_SETCURSEL, index) != index:
            raise ValueError("cannot set expiration")
        for event in (wc.CBN_SELCHANGE, wc.CBN_SELENDOK):
            send(gui.GetParent(self.handle), wc.WM_COMMAND, gui.GetDlgCtrlID(self.handle) | event << 16, self.handle)

    def selected_text(self):
        index = send(self.handle, wc.CB_GETCURSEL)
        return self.item_texts()[index] if index >= 0 else ""
