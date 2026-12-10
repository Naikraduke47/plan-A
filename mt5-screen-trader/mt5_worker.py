"""Run the local MT5 form worker. All broker submissions are limited to the pinned demo."""
import argparse
import msvcrt
import time
from contextlib import contextmanager

from entry_price import EntryPrice, points_limit
from receiver import STATE
from signals import Journal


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
            max_adverse_points=None):
    phase, form = "preparing", None
    price_note = ""

    def check_price():
        tick, point = broker.validate(signal)
        comparison = EntryPrice.compare(signal.side, signal.entry, tick.bid, tick.ask, point)
        age = time.time() - signal.sent
        try:
            note = comparison.check(max_adverse_points)
        except ValueError as exc:
            raise ValueError(f"{exc} entry={signal.entry} age_s={age:.3f}") from exc
        return f"{note} entry={signal.entry} age_s={age:.3f}"

    def authorize_dispatch():
        nonlocal phase, price_note
        price_note = check_price()
        signal.fresh()
        if stopped():
            raise ValueError("worker stopped")
        journal.mark(signal.signal_id, phase, "submitting", signal.tag + " " + price_note)
        phase = "submitting"

    try:
        if max_adverse_points is not None and signal.entry is None:
            raise ValueError("entry reference is required for the price check")
        broker.validate(signal, wait=5)
        form = form_factory()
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
        if mode != "demo":
            raise ValueError("unsupported mode")
        if max_adverse_points is None:
            journal.mark(signal.signal_id, phase, "submitting", signal.tag)
            phase = "submitting"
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
                    form.close_receipt()
                except Exception:
                    evidence += "; check terminal confirmation dialog"
                journal.mark(signal.signal_id, phase, "filled", evidence)
                return
            if time.monotonic() >= deadline:
                raise ValueError("click sent; broker fill/volume/protection not confirmed")
            time.sleep(0.25)
    except Exception as exc:
        reason = str(exc) or type(exc).__name__
        if phase == "preparing" and form is not None:
            try:
                form.cancel()
            except Exception as cleanup:
                reason += f"; check open form: {cleanup}"
        journal.mark(signal.signal_id, phase, "uncertain" if phase == "submitting" else "skipped", reason)


def run(state, mode, max_adverse_points=None):
    from mt5_screen import DemoTerminal, OrderForm, mt5
    with worker_lock(state):
        stop = state / "mt5-worker.stop"
        stop.unlink(missing_ok=True)
        journal = Journal(state / "alerts.sqlite3")
        journal.restart()
        try:
            broker = DemoTerminal()
            renew_at = 0
            while not stop.exists():
                unresolved = journal.uncertain()
                if unresolved:
                    for signal in unresolved:
                        try:
                            evidence = broker.confirm(signal)
                        except ValueError:
                            # Account validation can fail while MT5 reconnects. Keep submissions paused.
                            continue
                        if evidence:
                            journal.mark(signal.signal_id, "uncertain", "filled", evidence)
                    time.sleep(1)
                    continue
                if time.monotonic() >= renew_at:
                    journal.announce(mode)
                    renew_at = time.monotonic() + 4
                signal = journal.next(mode)
                if signal:
                    process(journal, signal, mode, broker, OrderForm, stop.exists,
                            max_adverse_points=max_adverse_points)
                else:
                    time.sleep(0.35)
        finally:
            journal.announce("capture")
            mt5.shutdown()


def stop_worker(state):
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
    parser.add_argument("mode", choices=("preview", "demo", "stop", "acknowledge"))
    parser.add_argument("--id", help="signal whose broker outcome was reviewed manually")
    parser.add_argument("--note", help="broker ticket or explicit no-fill evidence")
    parser.add_argument("--max-adverse-points", type=points_limit, metavar="X",
                        help="require entry in each market signal and skip quotes worse by more than X broker points")
    args = parser.parse_args()
    if args.mode == "stop":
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
