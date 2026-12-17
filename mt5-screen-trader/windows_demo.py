"""One supervised Windows setup BUY. No general close or order_send interface."""
import math
import re
import time

import win32con as wc
import win32event
import win32gui as gui
from pywinauto.controls.common_controls import ListViewWrapper

from demo_target import SERVER, SYMBOL, local_target
from mt5_screen import OrderForm, dec, ensure, mt5, owner_pid


def visible(parent, cls):
    handles = []
    gui.EnumChildWindows(parent, lambda hwnd, _: handles.append(hwnd), None)
    return [h for h in handles if gui.IsWindowVisible(h) and gui.GetClassName(h).lower() == cls.lower()]


def trade_table(form, count):
    form.prepare_window()
    tables = [h for h in visible(form.main, "SysListView32") if gui.GetDlgCtrlID(h) == 10328
              and gui.GetWindowText(gui.GetParent(h)) == "Toolbox" and owner_pid(h) == form.pid]
    ensure(len(tables) == 1, "open Toolbox Trade tab")
    table = tables[0]
    tabs = visible(gui.GetParent(table), "SysTabControl32")
    ensure(len(tabs) == 1 and gui.SendMessage(tabs[0], 0x130B, 0, 0) == 0, "select Trade tab")
    view = ListViewWrapper(table)
    col = view.get_column(0)
    ensure(view.item_count() == count and col.get("order") == 0 and col.get("text") == "Symbol"
           and col.get("width", 0) > 50, "Trade rows or layout changed")
    return view


def matches_close(caption, ticket):
    return bool(re.fullmatch(rf"Close\s+#{ticket}\s+BUY\s+0\.01\s+GOLD\b.*\bby Market",
                             caption.replace("&", "").strip(), re.I))


def check_position(broker, signal, original, interrupted):
    target = local_target()
    ensure(target.account_type == "demo" and target.server == SERVER and target.symbol == SYMBOL
           and broker.account().trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO, "demo required")
    ensure(re.fullmatch("planb@[a-f0-9]{32}", signal.signal_id) and signal.symbol == SYMBOL
           and signal.side == "BUY" and dec(signal.lots) == dec(".01"), "not the setup BUY")
    rows = mt5.positions_get()
    ensure(rows and len(rows) == 1 and mt5.orders_get() == (), "book changed")
    row = rows[0]
    ensure(row.ticket == original.ticket and row.identifier == original.identifier
           and row.symbol == SYMBOL and row.comment == signal.tag and row.type == mt5.POSITION_TYPE_BUY
           and dec(row.volume) == dec(".01") and not interrupted(), "position changed")


def close_button(form, dlg, ticket):
    ensure(form.correct_title(form.main) and form.dialogs() == [dlg] and owner_pid(dlg) == form.pid
           and gui.GetWindow(dlg, wc.GW_OWNER) == form.main
           and re.search(rf"#{ticket}\b", gui.GetWindowText(dlg)), "unexpected Trade dialog")
    buttons = [h for h in visible(dlg, "Button") if gui.IsWindowEnabled(h)
               and matches_close(gui.GetWindowText(h), ticket)]
    return buttons[0] if len(buttons) == 1 else None


def close_one(broker, signal, original, interrupted):
    """Open only the Symbol cell. Submit once, only via the ticket-specific button."""
    form = OrderForm()
    view = trade_table(form, 2)
    rect = view.get_item(0, 0).rectangle()
    x, y = rect.left + 24, (rect.top + rect.bottom) // 2
    ensure(rect.left == 0 and rect.top > 0 and x < rect.right and
           y < gui.GetClientRect(view.handle)[3] and y < 32768, "Trade row not visible")
    check_position(broker, signal, original, interrupted)
    ensure(form.correct_title(form.main) and not form.dialogs(), "MT5 changed")
    for msg, down in ((wc.WM_LBUTTONDOWN, 1), (wc.WM_LBUTTONUP, 0),
                      (wc.WM_LBUTTONDBLCLK, 1), (wc.WM_LBUTTONUP, 0)):
        gui.PostMessage(view.handle, msg, down, (y << 16) | x)
    deadline = time.monotonic() + 4
    ticket = original.ticket
    while time.monotonic() < deadline:
        dialogs = form.dialogs()
        if len(dialogs) == 1 and re.search(rf"#{ticket}\b", gui.GetWindowText(dialogs[0])):
            dlg = dialogs[0]
            button = close_button(form, dlg, ticket)
            if button:
                check_position(broker, signal, original, interrupted)
                ensure(close_button(form, dlg, ticket) == button and not interrupted(), "Close button changed")
                form.dialog, form.order_title = dlg, gui.GetWindowText(dlg)
                gui.SendMessageTimeout(button, wc.BM_CLICK, 0, 0, wc.SMTO_ABORTIFHUNG, 1500)
                return form
        time.sleep(.08)
    raise ValueError("check Close by Market manually")


class GuidedClose:
    def __init__(self, event_name):
        ensure(re.fullmatch(r"Local\\NongZuus\.Close\.[0-9a-f]{32}", event_name), "invalid request")
        self.event = win32event.OpenEvent(wc.SYNCHRONIZE, False, event_name)
        self.deadline = None
        self.position = self.form = None
        self.last = self.sent = None

    def ready(self, broker):
        ensure(broker.account().trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO, "demo required")
        trade_table(OrderForm(), 1)

    def tick(self, broker, signal, row, interrupted):
        if self.position is None:
            self.position = row
            self.deadline = time.monotonic() + 15
        ensure(row.ticket == self.position.ticket, "ticket changed")
        if self.sent:
            return False
        check_position(broker, signal, self.position, interrupted)
        seconds = max(0, math.ceil(self.deadline - time.monotonic()))
        if win32event.WaitForSingleObject(self.event, 0) == win32event.WAIT_OBJECT_0:
            seconds = 0
        if seconds != self.last:
            self.last = seconds
            print("COUNTDOWN", row.ticket, seconds, flush=True)
        if seconds:
            return False
        self.sent = True
        self.form = close_one(broker, signal, self.position, interrupted)
        return True
