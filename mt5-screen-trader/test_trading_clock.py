import subprocess
import unittest
from unittest.mock import call, patch

from trading_clock import ClockError, TradingClock, reference_offset
from windows_power import ES_CONTINUOUS, ES_SYSTEM_REQUIRED, prevent_idle_sleep


class ClockTests(unittest.TestCase):
    def setUp(self):
        self.wall = self.enterContext(patch("trading_clock.time.time", return_value=1000))
        self.tick = self.enterContext(patch("trading_clock.time.monotonic", return_value=100))
        self.slept = self.enterContext(patch("trading_clock.sleep_seconds", return_value=5))
        self.offset = self.enterContext(patch("trading_clock.reference_offset", return_value=0.5))
        self.clock = TradingClock()
        self.clock.verify()

    def test_large_initial_offset_or_unavailable_source_blocks_dispatch(self):
        for failure in (76652, -76652, ClockError("unavailable")):
            with self.subTest(failure=failure):
                self.offset.side_effect = [failure]
                with self.assertRaises(ClockError):
                    self.clock.verify()
                with self.assertRaises(ClockError):
                    self.clock.check()

    def test_jump_either_way_latches_until_verified(self):
        for jump in (-76652, 76652):
            with self.subTest(jump=jump):
                self.wall.return_value = 1000 + jump
                with self.assertRaisesRegex(ClockError, "jumped"):
                    self.clock.check()
                self.wall.return_value = 1000
                with self.assertRaises(ClockError):
                    self.clock.check()
                self.clock.verify()
                self.clock.check()

    def test_resume_even_with_accurate_wall_clock_requires_reverification(self):
        self.wall.return_value += 5
        self.tick.return_value += 5
        self.slept.return_value += 5
        with self.assertRaisesRegex(ClockError, "resumed"):
            self.clock.check()
        self.clock.verify()
        self.clock.check()

    def test_periodic_verification_and_no_network_call_during_dispatch(self):
        for _ in range(30):
            self.wall.return_value += 10
            self.tick.return_value += 10
            self.clock.check(refresh=True)
        self.clock.check()
        self.assertEqual(self.offset.call_count, 2)

    def test_windows_sample_and_unavailable_reply(self):
        with patch("trading_clock.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, b"23:16:36, +00,1234567s\r\n")
            self.assertAlmostEqual(reference_offset(), 0.1234567)
            run.return_value = subprocess.CompletedProcess([], 0, b"error: no data")
            with self.assertRaises(ClockError):
                reference_offset()


class PowerTests(unittest.TestCase):
    def test_sleep_request_released_on_normal_and_error_exit(self):
        for fail in (False, True):
            with self.subTest(fail=fail), patch("windows_power._execution_state", return_value=ES_CONTINUOUS) as state:
                try:
                    with prevent_idle_sleep():
                        if fail:
                            raise ValueError("worker exited")
                except ValueError:
                    pass
                self.assertEqual(state.call_args_list, [call(ES_CONTINUOUS | ES_SYSTEM_REQUIRED), call(ES_CONTINUOUS)])
