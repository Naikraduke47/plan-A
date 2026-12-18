"""Supervised Wine adapter for agent_demo installation and full tests only."""
import re
import time

import win32gui as gui
import win32con as wc

import mt5_labels as ui
from demo_target import local_target
from mt5_screen import OrderForm, dec, ensure, mt5, owner_pid
from wine_controls import read_text, send


def visible(parent, kind):
    handles = []
    gui.EnumChildWindows(parent, lambda h, _: handles.append(h), None)
    return [h for h in handles if gui.IsWindowVisible(h) and gui.GetClassName(h).lower() == kind.lower()]


def trade_list(form):
    lists = [h for h in visible(form.main, "SysListView32") if gui.GetDlgCtrlID(h) == 10328
             and gui.GetWindowText(gui.GetParent(h)) in ui.TOOLBOX and owner_pid(h) == form.pid]
    ensure(len(lists) == 1, "เปิดแท็บ Trade ใน Toolbox ของ MT5")
    table = lists[0]
    tabs = visible(gui.GetParent(table), "SysTabControl32")
    ensure(len(tabs) == 1 and send(tabs[0], 0x130B) == 0, "Trade tab not selected")
    ensure(send(table, 0x1027) == 0 and send(table, 0x1028) >= 2, "Trade rows not visible")
    header = send(table, 0x101F)
    height = gui.GetClientRect(header)[3]
    width = send(table, 0x101D, 0)
    ensure(gui.GetClassName(header) == "SysHeader32" and 10 <= height <= 48 and width > 60
           and gui.GetWindowRect(header)[0] == gui.GetWindowRect(table)[0], "unexpected Trade columns")
    return table, height


def demo_only(broker):
    t = local_target()
    ensure(t.account_type == "demo" and t.symbol == "GOLD" and t.server == "CastleMarket-Server"
           and broker.account().trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO, "Castle demo required")


def ready(broker):
    demo_only(broker)
    form = OrderForm()
    form.prepare_window()
    table, _ = trade_list(form)
    ensure(mt5.positions_get() == mt5.orders_get() == () and send(table, 0x1004) == 1,
           "Trade must contain only the balance row")


def open_row(broker, ticket, pending, check):
    form = OrderForm()
    form.prepare_window()
    table, height = trade_list(form)
    ensure(send(table, 0x1004) == 2, "expected one trade and balance row")
    # The Trade tab lists positions before the balance and pending orders after it.
    rows = send(table, 0x1028)
    pitch = (gui.GetClientRect(table)[3] - height) // rows
    y = height + pitch // 2
    ensure(12 <= pitch <= 60 and y < gui.GetClientRect(table)[3], "Trade row size unknown")
    demo_only(broker)
    check()
    # A double click on Symbol opens a dialog. Never use the one-click close column.
    point = (y << 16) | 24
    if pending:
        # The pending section can have its own column header. Read back the
        # list's selected index before double-clicking the sole pending row.
        for offset in range(y, gui.GetClientRect(table)[3] - 2, max(4, pitch // 3)):
            point = (offset << 16) | 24
            send(table, wc.WM_LBUTTONDOWN, 1, point)
            send(table, wc.WM_LBUTTONUP, 0, point)
            if send(table, 0x100C, -1, 2) == 1:  # LVM_GETNEXTITEM / LVNI_SELECTED
                break
        else:
            raise ValueError("pending row not selected")
        check()
    for msg, buttons in ((wc.WM_LBUTTONDOWN, 1), (wc.WM_LBUTTONUP, 0),
                         (wc.WM_LBUTTONDBLCLK, 1), (wc.WM_LBUTTONUP, 0)):
        gui.PostMessage(table, msg, buttons, point)
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        dialogs = form.dialogs()
        if dialogs:
            ensure(len(dialogs) == 1 and gui.GetWindow(dialogs[0], wc.GW_OWNER) == form.main,
                   "unexpected Trade dialog")
            dlg = dialogs[0]
            if re.search(rf"#{ticket}\b", gui.GetWindowText(dlg)):
                return form, dlg
        time.sleep(.08)
    raise ValueError(f"Trade dialog for #{ticket} not confirmed")


def matches_close(caption, ticket, side, lots):
    return ui.close_caption(caption, ticket, side, format(dec(lots), ".2f"))


def close_demo(broker, signal, position, interrupted):
    demo_only(broker)
    ensure(signal.signal_id.startswith("planb@") and signal.symbol == "GOLD"
           and (signal.side, dec(signal.lots)) in (("BUY", dec(".01")), ("BUY", dec(".02")), ("SELL", dec(".01"))),
           "not an acceptance market trade")
    def check():
        demo_only(broker)
        rows = mt5.positions_get()
        ensure(rows and len(rows) == 1 and mt5.orders_get() == (), "position book changed")
        p = rows[0]
        ensure(p.identifier == position.identifier and p.ticket == position.ticket and p.symbol == signal.symbol
               and p.comment == signal.tag and dec(p.volume) == dec(signal.lots)
               and p.type == (mt5.POSITION_TYPE_BUY if signal.side == "BUY" else mt5.POSITION_TYPE_SELL)
               and not interrupted(), "demo ticket changed")

    ticket = position.ticket
    form, dlg = open_row(broker, ticket, False, check)
    deadline = time.monotonic() + 4
    while True:
        buttons = [h for h in visible(dlg, "Button") if matches_close(read_text(h), ticket, signal.side, signal.lots)]
        if len(buttons) == 1 and gui.IsWindowEnabled(buttons[0]):
            break
        ensure(time.monotonic() < deadline, "matching Close by Market unavailable")
        time.sleep(.1)
    button = buttons[0]
    check()
    ensure(form.correct_title(form.main) and form.dialogs() == [dlg] and owner_pid(dlg) == form.pid
           and gui.GetWindow(dlg, wc.GW_OWNER) == form.main and re.search(rf"#{ticket}\b", gui.GetWindowText(dlg))
           and gui.IsChild(dlg, button) and gui.IsWindowEnabled(button) and gui.IsWindowVisible(button)
           and matches_close(read_text(button), ticket, signal.side, signal.lots), "Close ticket mismatch")
    print("Closing verified demo ticket", ticket, flush=True)
    send(button, wc.BM_CLICK)


def open_pending(broker, ticket, tag, req, stopped):
    def check():
        demo_only(broker)
        orders = mt5.orders_get()
        ensure(orders and len(orders) == 1 and mt5.positions_get() == (), "pending book changed")
        o = orders[0]
        ensure(o.ticket == ticket and o.comment == tag and o.symbol == "GOLD" and o.type == req["type"]
               and o.state == mt5.ORDER_STATE_PLACED and dec(o.volume_initial) == dec(req["volume"])
               and not stopped(), "pending changed")
    open_row(broker, ticket, True, check)


def dismiss_done(broker, ticket, closing_order):
    """Acknowledge only a matching Done receipt after history shows a flat demo."""
    demo_only(broker)
    form = OrderForm()
    if not form.dialogs():
        return
    ensure(len(form.dialogs()) == 1, "review MT5 dialogs")
    dlg, = form.dialogs()
    title = gui.GetWindowText(dlg)
    ensure(re.match(rf"^(?:Position|สถานะ|สถานะซื้อขาย|{'|'.join(ui.ORDER)}): #{ticket}\b", title) and "GOLD" in title,
           "wrong demo receipt")
    ensure(mt5.positions_get() == mt5.orders_get() == (), "demo not flat after close")
    form.dialog = dlg
    form.order_title = title
    form.close_receipt(closing_order)


def dismiss_cancel(broker, ticket):
    """Only close the matching cancellation receipt after broker confirmation."""
    demo_only(broker)
    form = OrderForm()
    if not form.dialogs():
        return
    ensure(len(form.dialogs()) == 1, "review MT5 dialogs")
    dlg, = form.dialogs()
    title = gui.GetWindowText(dlg)
    ensure(re.match(rf"^(?:{'|'.join(ui.ORDER)}): #{ticket} (?:buy|sell) stop [0-9.]+ GOLD (?:at|ที่) ", title)
           and gui.GetWindow(dlg, wc.GW_OWNER) == form.main, "unexpected pending receipt")
    history = mt5.history_orders_get(ticket=ticket)
    ensure(history and len(history) == 1 and history[0].ticket == ticket
           and history[0].state == mt5.ORDER_STATE_CANCELED
           and mt5.positions_get() == mt5.orders_get() == (), "demo cancellation not confirmed")
    deadline = time.monotonic() + 3
    while gui.IsWindow(dlg) and gui.IsWindowVisible(dlg):
        labels = [read_text(h).strip().splitlines() for h in visible(dlg, "Static") if gui.GetDlgCtrlID(h) == 10377]
        buttons = [h for h in visible(dlg, "Button") if gui.GetDlgCtrlID(h) == 10373
                   and read_text(h).replace("&", "") in ui.OK and gui.IsWindowEnabled(h)]
        suffix = title.split(": ", 1)[1]
        if (len(labels) == len(buttons) == 1 and labels[0] and labels[0][-1] in ui.DONE
                and labels[0][0] in ("cancel " + suffix, "ยกเลิก " + suffix)):
            ensure(form.correct_title(form.main) and form.dialogs() == [dlg] and owner_pid(dlg) == form.pid
                   and gui.GetWindowText(dlg) == title, "changed cancellation receipt")
            send(buttons[0], wc.BM_CLICK)
            return
        ensure(time.monotonic() < deadline, "review cancellation receipt")
        time.sleep(.1)
