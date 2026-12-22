"""Run a single guarded MT5 form worker for the configured account."""
import argparse
import json
import msvcrt
import os
import re
import time
from contextlib import ExitStack, contextmanager

from entry_price import DEFAULT_MAX_ADVERSE_POINTS, EntryPrice, points_limit
from receiver import STATE
from signals import Journal
from session_confirmation import confirm_live
from trading_clock import ClockError, TradingClock
from windows_power import prevent_idle_sleep


@contextmanager
def worker_lock(state):
    state.mkdir(parents=True, exist_ok=True)
    with (state / "mt5-worker.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("A worker is already running. Use stop before changing modes.") from exc
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def process(journal, signal, mode, broker, form_factory, stopped, confirm_seconds=8,
            max_adverse_points=None, desktop_target=None, clock_check=None, entry_guard=None):
    phase, form, dispatch_allowed = "preparing", None, False
    price_note = ""

    def check_price():
        tick, point = broker.validate(signal)
        comparison = EntryPrice.compare(signal.side, signal.entry, tick.bid, tick.ask, point)
        if entry_guard:
            comparison = entry_guard(tick, comparison)
        age = time.time() - signal.sent
        try:
            note = comparison.check(max_adverse_points)
        except ValueError as exc:
            raise ValueError(f"{exc} entry={signal.entry} age_s={age:.3f}") from exc
        return f"{note} entry={signal.entry} age_s={age:.3f}"

    def authorize_dispatch():
        nonlocal phase, price_note, dispatch_allowed
        if max_adverse_points is not None:
            price_note = check_price()
        else:
            broker.validate(signal)
        signal.fresh()
        if stopped():
            raise ValueError("worker stopped")
        if clock_check is not None:
            clock_check()
        if desktop_target:
            journal.submit_desktop(signal, desktop_target, signal.tag + " " + price_note)
        else:
            journal.mark(signal.signal_id, phase, "submitting", signal.tag + " " + price_note)
        phase = "submitting"
        # A stop or account change may arrive while SQLite commits the reservation.
        if desktop_target:
            form.verify(signal)
            if max_adverse_points is not None:
                price_note = check_price()
            else:
                broker.validate(signal)
        if stopped():
            raise ValueError("worker stopped")
        signal.fresh()
        dispatch_allowed = True

    try:
        if max_adverse_points is not None and signal.entry is None:
            raise ValueError("entry reference is required for the price check")
        broker.validate(signal, wait=5)
        if entry_guard:
            price_note = check_price()
        form = form_factory()
        signal.fresh()
        if stopped():
            raise ValueError("worker stopped")
        form.open()
        form.fill(signal)
        form.verify(signal)
        broker.validate(signal)
        signal.fresh()
        if stopped():
            raise ValueError("worker stopped")
        if mode == "preview":
            if max_adverse_points is not None:
                price_note = " " + check_price()
            form.cancel()
            form = None
            journal.mark(signal.signal_id, phase, "previewed",
                         f"{signal.symbol} {signal.side} lots={signal.lots} sl={signal.sl} tp={signal.tp} read back; form closed" + price_note)
            return
        if mode not in ("demo","live"):
            raise ValueError("unsupported mode")
        if max_adverse_points is None and desktop_target is None and clock_check is None:
            journal.mark(signal.signal_id, phase, "submitting", signal.tag)
            phase = "submitting"
            dispatch_allowed = True
            form.click(signal)
        else:
            form.click(signal, before_dispatch=authorize_dispatch)
        deadline = time.monotonic() + confirm_seconds
        while True:
            evidence = broker.confirm(signal)
            if evidence:
                if price_note:
                    evidence += " " + price_note
                try:
                    order_ticket = int(evidence.split()[0].removeprefix("order="))
                    form.close_receipt(order_ticket)
                except Exception:
                    evidence += "; check terminal confirmation dialog"
                journal.mark(signal.signal_id, phase, "filled", evidence)
                return
            if time.monotonic() >= deadline:
                raise ValueError("click sent; broker fill/volume/protection not confirmed")
            time.sleep(0.25)
    except Exception as exc:
        reason = str(exc) or type(exc).__name__
        if not dispatch_allowed and form is not None:
            try:
                form.cancel()
            except Exception as cleanup:
                reason += f"; check open form: {cleanup}"
        journal.mark(signal.signal_id, phase, "uncertain" if dispatch_allowed else "skipped", reason)


def run(state, mode, max_adverse_points=None):
    from mt5_screen import DemoTerminal, OrderForm, mt5
    with worker_lock(state), prevent_idle_sleep():
        stop = state / "mt5-worker.stop"
        stop.unlink(missing_ok=True)
        journal = Journal(state / "alerts.sqlite3")
        journal.restart()
        try:
            broker = DemoTerminal()
            clock = TradingClock() if mode == "demo" else None
            renew_at = 0
            while not stop.exists():
                unresolved = journal.uncertain()
                if unresolved:
                    for signal in unresolved:
                        try:
                            # Legacy CLI must never reconcile a desktop receipt on another account.
                            checked = journal.bound_signal(signal) or signal
                            evidence = broker.confirm(checked)
                        except ValueError:
                            # Account validation can fail while MT5 reconnects. Keep submissions paused.
                            continue
                        if evidence:
                            journal.mark(signal.signal_id, "uncertain", "filled", evidence)
                    time.sleep(1)
                    continue
                if time.monotonic() >= renew_at:
                    if clock:
                        if clock.reason:
                            clock.verify()
                        else:
                            clock.check(refresh=True)
                    journal.announce(mode)
                    renew_at = time.monotonic() + 4
                signal = journal.next(mode)
                if signal:
                    limit = max_adverse_points
                    if limit is None and signal.entry:
                        limit = DEFAULT_MAX_ADVERSE_POINTS
                    process(journal, signal, mode, broker, OrderForm, stop.exists,
                            max_adverse_points=limit, clock_check=clock.check if clock else None)
                else:
                    time.sleep(0.35)
        finally:
            journal.announce("capture")
            mt5.shutdown()


def run_desktop(state, session, *, confirm=None, manage=None, fallback=None):
    from activity import update_book
    from demo_target import use_desktop_target
    from mt5_screen import DemoTerminal, OrderForm, mt5
    from planb_pending import PendingFeed
    from order_management import DesktopBook

    with worker_lock(state), ExitStack() as resources:
        stop = state / "mt5-worker.stop"
        journal = Journal(state / "alerts.sqlite3")
        journal.restart()
        details = {"reason": "", "account": "", "server": "", "account_type": "",
                   "positions": None, "orders": None}
        started = time.time()
        journal.desktop_update(session, started, "starting", details)
        final_state = "stopped"
        broker = None
        try:
            if stop.exists():
                return
            resources.enter_context(prevent_idle_sleep())
            details["idle_sleep_request"] = True
            target = use_desktop_target(for_session=True)
            expected = os.environ.get("NONG_ZUUS_EXPECTED_ACCOUNT")
            if expected and expected != target.identity:
                raise ValueError("wrong account, server or account type")
            clock = TradingClock()
            digits = str(target.login)
            details.update(account="****" + (digits[-2:] if len(digits) > 2 else ""), server=target.server,
                           account_type=target.account_type, account_key=target.identity)
            broker = DemoTerminal()
            OrderForm()  # Verify the pinned executable, chart and account in the GUI.
            if target.account_type == "real":
                def waiting():
                    broker.account()
                    journal.desktop_update(session, started, "confirming", details)

                waiting()
                if stop.exists() or not (confirm or confirm_live)(target, stop, waiting):
                    details["reason"] = "live confirmation canceled"
                    return
                broker.account()
                OrderForm()
            if stop.exists():
                return
            clock.verify()
            for signal in journal.uncertain():
                checked = journal.bound_signal(signal, target)
                if checked is None:
                    raise ValueError("Check MT5 history for an unconfirmed order with no account binding")
                evidence = broker.confirm(checked)
                if not evidence:
                    final_state = "review"
                    raise ValueError("Check MT5 history for an unconfirmed submission")
                journal.mark(signal.signal_id, "uncertain", "filled", evidence)
            mode = "live" if target.account_type == "real" else "demo"
            if fallback is None:
                fallback = (os.environ.get("NONG_ZUUS_MAC") != "1" and os.environ.get("NONG_ZUUS_PANEL") == "1"
                            and os.environ.get("NONG_ZUUS_FALLBACK") == target.identity)
            if type(fallback) is not bool or (fallback and mode != "demo"):
                raise ValueError("Virtual Stop requires demo account")
            details["fallback"] = fallback
            # Only the Windows launcher uses the legacy environment switch.
            if manage is None:
                manage = os.environ.get("NONG_ZUUS_MAC") != "1" and os.environ.get("NONG_ZUUS_MANAGE") == "1"
            elif type(manage) is not bool:
                raise ValueError("invalid management flag")
            if manage:
                info = mt5.terminal_info()
                if not (info and info.trade_allowed and not info.tradeapi_disabled and broker.account().trade_expert):
                    raise ValueError("MT5 API ไม่พร้อมสำหรับ CANCEL และ BREAKEVEN")
            broker.desktop_book = DesktopBook(mt5, journal, broker, target, manage)
            details["management"] = manage
            started = time.time()
            feed = PendingFeed(journal, broker, started, fallback=fallback)
            renew_at = 0
            paused = False

            def stopped():
                if stop.exists():
                    return True
                clock.check()
                broker.account()
                # A stop may have arrived during the clock or MT5 round trip.
                return stop.exists()

            while not stop.exists():
                # Revalidate even while paused. A different account requires a new Start.
                broker.account()
                try:
                    if paused:
                        clock.verify()
                        started = time.time()
                        feed = PendingFeed(journal, broker, started, fallback=fallback)
                        details["reason"] = ""
                        renew_at = 0
                        paused = False
                    else:
                        clock.check(refresh=True)
                except ClockError as exc:
                    details["reason"] = details["last_clock_fault"] = str(exc)
                    journal.desktop_update(session, started, "clock-paused", details)
                    paused = True
                    for _ in range(20):
                        if stop.exists():
                            break
                        time.sleep(0.5)
                    continue
                if time.monotonic() >= renew_at:
                    update_book(mt5, broker, journal.path, details)
                    broker.account()
                    if stop.exists():
                        break
                    details["clock_offset_s"] = clock.offset
                    journal.desktop_update(session, started, "running", details, mode)
                    renew_at = time.monotonic() + 4
                try:
                    feed.poll(stopped)
                except ClockError:
                    # check() latches its fault until the loop has disarmed ingress.
                    continue
                if clock.reason:
                    continue
                if stop.exists():
                    break
                signal = journal.next(mode)
                if not signal:
                    time.sleep(0.1)
                    continue
                process(journal, signal, mode, broker, OrderForm, stopped,
                        max_adverse_points=DEFAULT_MAX_ADVERSE_POINTS if signal.entry else None, desktop_target=target)
                if journal.uncertain():
                    final_state = "review"
                    raise ValueError("Check MT5 history for an unconfirmed submission")
        except Exception as exc:
            details["reason"] = str(exc) or type(exc).__name__
            final_state = "review"
            raise
        finally:
            details["idle_sleep_request"] = False
            details.update(positions=None, orders=None, book_time=None, latest=None)
            journal.desktop_update(session, started, final_state, details)
            try:
                if broker:
                    update_book(mt5, broker, journal.path, details)
            finally:
                mt5.shutdown()
                journal.desktop_update(session, started, final_state, details)


def stop_worker(state):
    state.mkdir(parents=True, exist_ok=True)
    with (state / "mt5-worker.stop").open("w") as f:
        f.write("stop")
    for _ in range(80):
        try:
            with worker_lock(state):
                return
        except RuntimeError:
            time.sleep(0.25)
    raise RuntimeError("Worker is still finishing its current action. Check receiver status.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preview", "demo", "stop", "acknowledge", "desktop", "desktop-status"))
    parser.add_argument("--session", help="desktop launch ID")
    parser.add_argument("--id", help="signal whose broker outcome was reviewed manually")
    parser.add_argument("--note", help="broker ticket or explicit no-fill evidence")
    parser.add_argument("--max-adverse-points", type=points_limit, metavar="X",
                        help="require entry in each market signal and skip quotes worse by more than X broker points")
    args = parser.parse_args()
    if args.mode in ("desktop", "desktop-status"):
        if not args.session or not re.fullmatch(r"[0-9a-fA-F]{32}", args.session):
            parser.error("expected a 32-character desktop session ID")
        if args.mode == "desktop-status":
            print(json.dumps(Journal.desktop_status(STATE / "alerts.sqlite3", args.session)))
        else:
            run_desktop(STATE, args.session)
    elif args.mode == "stop":
        stop_worker(STATE)
        print("Worker stopped. Receiver remains available.")
    elif args.mode == "acknowledge":
        if not args.id or not args.note or not args.note.strip():
            parser.error("acknowledge needs --id and --note after manual broker history review")
        with worker_lock(STATE):
            Journal(STATE / "alerts.sqlite3").mark(args.id, "uncertain", "reviewed", args.note)
    else:
        print("Worker mode:", args.mode, flush=True)
        try:
            run(STATE, args.mode, args.max_adverse_points)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
