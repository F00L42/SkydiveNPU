"""Interruptible Windows gesture timing. Never change process or system clock policy."""
import ctypes as C
from ctypes import wintypes as W
import sys
import threading
from typing import NamedTuple


class Timing(NamedTuple):
    """Seconds within one gesture. Does not control when a new frame is chosen."""
    click: float
    repeat: float
    glide: float
    key: float
    character: float


# Keep ordinary Unicode delivery unbatched so each character still rechecks
# its destination. The extra delay for careful typing is bounded per fragment.
TIMINGS = {
    "deliberate": Timing(.012, .055, .010, .020, .008),
    "balanced": Timing(.005, .035, .004, .010, 0),
    "fast": Timing(.004, .028, .003, .008, 0),
}


_kernel = None
if sys.platform == "win32":
    _kernel = C.WinDLL("kernel32", use_last_error=True)
    for _name, _result, *_args in (
        ("CreateEventW", W.HANDLE, C.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR),
        ("CreateWaitableTimerExW", W.HANDLE, C.c_void_p, W.LPCWSTR, W.DWORD, W.DWORD),
        ("SetWaitableTimer", W.BOOL, W.HANDLE, C.POINTER(C.c_longlong), W.LONG,
         C.c_void_p, C.c_void_p, W.BOOL),
        ("WaitForMultipleObjects", W.DWORD, W.DWORD, C.POINTER(W.HANDLE), W.BOOL, W.DWORD),
        ("SetEvent", W.BOOL, W.HANDLE),
        ("CloseHandle", W.BOOL, W.HANDLE),
    ):
        _f = getattr(_kernel, _name)
        _f.argtypes, _f.restype = _args, _result


class Interrupt(threading.Event):
    """Ordinary cancellation event with a precise wait for the input owner only.

    A typical 4 ms Event.wait timeout lasts a full Windows tick. A private
    high-resolution timer and a second handle let either the deadline or
    an interruption win. No persistent timer, helper thread or busy polling.
    """
    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._event = None
        self._waiting = None
        self._high_resolution = _kernel is not None

    def wake(self):
        if (waiting := self._waiting) is not None:
            waiting.set()
        # Never wait for a gesture inside the physical input hook. Only take
        # the lock around SetEvent and withdrawal of the borrowed handle.
        if self._event is not None:
            with self._lock:
                if self._event is not None:
                    _kernel.SetEvent(self._event)

    def set(self):
        super().set()
        self.wake()

    def wait_for(self, ready, timeout, takeover):
        """Wake an input-owner UI request even if Tk cannot answer."""
        self._waiting = ready
        try:
            if not self.is_set() and not takeover():
                ready.wait(timeout)
        finally:
            self._waiting = None
            ready.set()  # expire the UI request on timeout or cancellation

    def hold(self, delay, takeover):
        if self.is_set() or takeover():
            return
        if self._high_resolution:
            if self._timed(delay, takeover):
                return
            self._high_resolution = False
        # Older Windows, non-Windows tests, or timer allocation failure.
        if not takeover():
            self.wait(delay)

    def _timed(self, delay, takeover):
        # CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, SYNCHRONIZE | TIMER_MODIFY_STATE.
        timer = _kernel.CreateWaitableTimerExW(None, None, 2, 0x100002)
        if not timer:
            return False
        event = None
        try:
            event = _kernel.CreateEventW(None, False, False, None)
            if not event:
                return False
            handles = (W.HANDLE * 2)(event, timer)
            due = C.c_longlong(-max(1, round(delay * 10_000_000)))
            if not _kernel.SetWaitableTimer(timer, C.byref(due), 0, None, None, False):
                return False
            self._event = event
            # Publish first, then recheck to catch an interruption during setup.
            if self.is_set() or takeover():
                return True
            while True:
                reason = _kernel.WaitForMultipleObjects(2, handles, False, 100)
                if reason == 1:
                    return True
                if reason != 0:
                    return False
                if self.is_set() or takeover():
                    return True
                # A delayed wake from a prior gesture must not shorten this one.
        finally:
            if event:
                with self._lock:
                    self._event = None
                _kernel.CloseHandle(event)
            _kernel.CloseHandle(timer)
