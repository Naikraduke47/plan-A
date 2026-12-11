"""Power requests are scoped to the Windows thread running the MT5 worker."""
import ctypes
from contextlib import contextmanager
from ctypes import wintypes


_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_execution_state = _kernel.SetThreadExecutionState
_execution_state.argtypes = [wintypes.DWORD]
_execution_state.restype = wintypes.DWORD
_ticks = _kernel.GetTickCount64
_ticks.restype = ctypes.c_ulonglong
_awake_ticks = _kernel.QueryUnbiasedInterruptTime
_awake_ticks.argtypes = [ctypes.POINTER(ctypes.c_ulonglong)]
_awake_ticks.restype = wintypes.BOOL
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 1


def sleep_seconds():
    """Time spent asleep since boot. Windows unbiased interrupt time excludes sleep."""
    awake = ctypes.c_ulonglong()
    if not _awake_ticks(ctypes.byref(awake)):
        raise ctypes.WinError(ctypes.get_last_error())
    return _ticks() / 1000 - awake.value / 10_000_000


@contextmanager
def prevent_idle_sleep():
    previous = _execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    if not previous:
        raise OSError("Windows could not register the worker's idle sleep request")
    try:
        yield
    finally:
        if not _execution_state(previous | ES_CONTINUOUS):
            raise OSError("Windows could not release the worker's idle sleep request")
