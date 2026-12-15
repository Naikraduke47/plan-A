"""Check Windows UTC against a time reference before allowing MT5 dispatch."""
import os
from pathlib import Path
import re
import subprocess
import time
from windows_power import sleep_seconds


class ClockError(RuntimeError):
    pass


def reference_offset():
    """Read one NTP offset without changing the Windows clock or its settings."""
    if os.environ.get("NONG_ZUUS_MAC") == "1":
        from wine_clock import sample
        try:
            return sample()
        except (OSError, ValueError) as exc:
            raise ClockError("Clock check unavailable: time.apple.com") from exc
    tool = Path(os.environ["SystemRoot"]) / "System32" / "w32tm.exe"
    try:
        result = subprocess.run(
            [str(tool), "/stripchart", "/computer:time.windows.com", "/samples:1", "/dataonly"],
            capture_output=True, timeout=6, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ClockError("Clock check unavailable: time.windows.com") from exc
    sample = re.search(rb"([+-]\d+[.,]\d+)s\s*$", result.stdout)
    if result.returncode or not sample:
        raise ClockError("Clock check unavailable: time.windows.com")
    return float(sample[1].replace(b",", b"."))


class TradingClock:
    def __init__(self):
        self.reason = "Clock has not been verified"
        self.verified_at = self.wall_at = self.last_seen = 0.0
        self.offset = None

    def verify(self):
        """Only a new external measurement can clear a clock fault."""
        self.reason = "Clock verification in progress"
        start_wall, start_tick = time.time(), time.monotonic()
        try:
            offset = reference_offset()
            end_wall, end_tick = time.time(), time.monotonic()
            if abs((end_wall - start_wall) - (end_tick - start_tick)) > 2:
                raise ClockError("Windows clock changed during verification")
            if abs(offset) > 2:
                raise ClockError(f"Clock offset (reference minus Windows): {offset:+.3f}s; limit 2s")
            self.sleep_at = sleep_seconds()
        except ClockError as exc:
            self.reason = str(exc)
            raise
        self.verified_at = self.last_seen = end_tick
        self.wall_at, self.offset, self.reason = end_wall, offset, ""

    def check(self, *, refresh=False):
        if self.reason:
            raise ClockError(self.reason)
        tick = time.monotonic()
        elapsed = tick - self.verified_at
        jump = time.time() - self.wall_at - elapsed
        if sleep_seconds() - self.sleep_at > 0.5:
            self.reason = "Windows resumed from sleep; rechecking UTC"
        elif abs(jump) > 2:
            self.reason = f"Windows clock jumped {jump:+.3f}s"
        elif tick - self.last_seen > 15:
            self.reason = "Worker resumed after inactivity; rechecking UTC"
        elif elapsed >= 300:
            if refresh:
                self.verify()
            else:
                self.reason = "Clock verification expired"
        if self.reason:
            raise ClockError(self.reason)
        self.last_seen = time.monotonic()
