"""A single supervised BUY. The timer belongs to the Wine worker, not Qt."""
from contextlib import redirect_stdout
import io
import math
import re
import secrets
import threading
import time

import agent_demo
import demo_trade
from demo_target import local_target
from mt5_screen import dec, ensure, mt5
from mac_service import History as Progress

BUY_MESSAGE = re.compile(r"BUY SIGNAL: \{\{ticker\}\}\nEntry: [0-9]+(?:\.[0-9]+)?\nSL: [0-9]+(?:\.[0-9]+)?\n"
                         r"TP: [0-9]+(?:\.[0-9]+)?\nLot Size: 0\.01\nTest-ID: [0-9a-f]{32}\nSent-At: \{\{timenow\}\}")


class TimedDemo:
    form = None
    mt5_prices = True

    def __init__(self, state, identity, probe, *, connected=None):
        self.connected = connected
        self.state, self.identity, self.probe = state, identity, probe
        self.key = secrets.token_hex(16)
        self.lock = threading.Lock()
        self.phase = "preparing"
        self.message = ""
        self.ticket = self.started = self.requested = self.closed = None
        self.early = self.cancelled = False
        self.thread = threading.Thread(target=self.run)

    def view(self):
        with self.lock:
            now = time.monotonic()
            left = max(0, math.ceil(self.started + 15 - now)) if self.started is not None else None
            return dict(key=self.key, phase=self.phase, left=left, early=self.early,
                        message=self.message if self.phase == "waiting" else "",
                        timing=[self.started, self.requested, self.closed])

    def command(self, key, identity, action):
        with self.lock:
            ensure(key == self.key and identity == self.identity, "รอบเดโมเปลี่ยน")
            if action == "cancel_demo" and self.phase in ("preparing", "waiting"):
                self.cancelled = True
                self.phase = "canceling"
            elif action == "close_demo" and self.phase == "countdown":
                self.early = True

    def ready(self, broker):
        ensure(not self.cancelled and local_target().identity == self.identity, "demo changed")
        demo_trade.ready(broker)

    def publish(self, text):
        with self.lock:
            ensure(BUY_MESSAGE.fullmatch(text) and self.phase == "preparing", "invalid demo message")
            self.message = text
            self.phase = "waiting"

    def claim(self):
        # A signal received during a connection problem must never be replayed.
        if self.connected is not None and not self.connected():
            raise ValueError("demo connection not verified")
        with self.lock:
            ensure(self.phase == "waiting" and not self.cancelled, "demo canceled")
            self.phase = "verifying"

    def tick(self, broker, signal, position, interrupted):
        demo_trade.demo_only(broker)
        ensure(local_target().identity == self.identity and signal.side == "BUY"
               and signal.symbol == "GOLD" and dec(signal.lots) == dec(".01")
               and signal.signal_id == "planb@" + self.message.splitlines()[5].split()[-1]
               and position.type == mt5.POSITION_TYPE_BUY and position.symbol == signal.symbol
               and position.comment == signal.tag and dec(position.volume) == dec(".01")
               and not interrupted(), "unexpected setup trade")
        with self.lock:
            now = time.monotonic()
            if self.started is None:
                self.ticket = (position.ticket, position.identifier)
                self.started, self.phase = now, "countdown"
            ensure(self.ticket == (position.ticket, position.identifier), "ticket changed")
            if self.requested is not None or (not self.early and now < self.started + 15):
                return False
            self.requested, self.phase = now, "closing"
        # Consume the sole close attempt before the first UI action. A lost reply
        # must lead to review, never a retry. close_demo checks the book again.
        demo_trade.close_demo(broker, signal, position, interrupted)
        return True

    def run(self):
        result = "review"
        try:
            with redirect_stdout(io.StringIO()) as output:
                agent_demo.run(self.probe, expected_identity=self.identity, guided=self)
            proof = output.getvalue().splitlines()
            ensure(proof[-1] == "PASS 1/1: BUY 0.01 closed, positions=0 orders=0"
                   and any(line.startswith("CLOSED ") for line in proof[:-1])
                   and self.closed is not None, "unverified exit")
            Progress(self.state, self.identity).save(("demo",), ("skip",))
            result = "passed"
        except Exception as exc:
            if self.cancelled:
                result = "canceled"
            elif str(exc) == "demo connection not verified":
                result = "disconnected"
        finally:
            with self.lock:
                self.phase = result
                self.message = ""
