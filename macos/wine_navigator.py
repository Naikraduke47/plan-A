"""Bounded read-only SysTreeView32 adapter for the bound terminal's Navigator."""
import struct
import time

import win32api
import win32con as wc
import win32gui as gui
import win32process as process

from mt5_accounts import navigator_ids
from wine_controls import send

# 64-bit TVITEMW, followed by the UTF-16 caption requested by TVM_GETITEMW.
ITEM = struct.Struct("<I4xQIIQiiiiq")
CAPACITY = 256
NEXT, GET_TEXT = 0x110A, 0x113E


class Node:
    def __init__(self, tree, handle):
        self.tree, self.handle = tree, handle

    def text(self):
        return self.tree.caption(self.handle)

    def children(self):
        return self.tree.nodes(4, self.handle)  # TVGN_CHILD


class Tree:
    def __init__(self, hwnd, owner, pid, buffer, deadline):
        self.hwnd, self.owner, self.pid = hwnd, owner, pid
        self.buffer, self.deadline = buffer, deadline
        self.remaining = 1024

    def check(self):
        if (time.monotonic() >= self.deadline or self.remaining <= 0
                or process.GetWindowThreadProcessId(self.hwnd)[1] != self.pid):
            raise ValueError("Navigator changed or unavailable")

    def nodes(self, relation=0, parent=0):
        seen = set()
        while True:
            self.check()
            handle = send(self.hwnd, NEXT, relation, parent)
            if not handle:
                return
            if handle in seen:
                raise ValueError("Navigator loop")
            seen.add(handle)
            self.remaining -= 1
            yield Node(self, handle)
            relation, parent = 1, handle  # TVGN_NEXT

    def caption(self, handle):
        self.check()
        address = self.buffer + ITEM.size
        # Messages above WM_USER do not marshal pointers between processes.
        # Only the private TVITEM and its text area are accessed.
        item = ITEM.pack(1, handle, 0, 0, address, CAPACITY, 0, 0, 0, 0)
        process.WriteProcessMemory(self.owner, self.buffer, item + bytes(CAPACITY * 2))
        if not send(self.hwnd, GET_TEXT, 0, self.buffer):
            raise ValueError("Navigator label unavailable")
        raw = process.ReadProcessMemory(self.owner, address, 2 * CAPACITY)
        return raw.decode("utf-16-le").split("\0", 1)[0]


def navigator(hwnd, pid):
    trees = []
    def collect(child, _):
        if ("systreeview32" in gui.GetClassName(child).lower().split(".") and gui.IsWindowVisible(child)
                and process.GetWindowThreadProcessId(child)[1] == pid):
            trees.append(child)
        return True
    if process.GetWindowThreadProcessId(hwnd)[1] != pid:
        raise ValueError("Navigator changed")
    gui.EnumChildWindows(hwnd, collect, None)
    if not trees:
        return []
    owner = win32api.OpenProcess(wc.PROCESS_VM_OPERATION | wc.PROCESS_VM_READ |
                                 wc.PROCESS_VM_WRITE, False, pid)
    try:
        buf = process.VirtualAllocEx(owner, 0, ITEM.size + 2 * CAPACITY, 0x3000, 4)
        try:
            deadline = time.monotonic() + 3
            for child in trees:
                tree = Tree(child, owner, pid, buf, deadline)
                try:
                    rows = list(navigator_ids(tree.nodes()))
                except (ValueError, OSError):
                    continue
                if rows:
                    return rows
            return []
        finally:
            process.VirtualFreeEx(owner, buf, 0, 0x8000)
    finally:
        owner.Close()
