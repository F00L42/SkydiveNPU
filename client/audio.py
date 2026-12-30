"""Windows shared default input via WinMM. No files, silence trimming or VAD."""
import ctypes as C
import math
import threading
import time
from ctypes import wintypes as W


class Format(C.Structure):
    _pack_ = 1
    _fields_ = [
        ("tag", W.WORD), ("channels", W.WORD), ("rate", W.DWORD),
        ("bytes_per_second", W.DWORD), ("align", W.WORD),
        ("bits", W.WORD), ("extra", W.WORD),
    ]


class Header(C.Structure):
    _fields_ = [
        ("data", C.c_void_p), ("length", W.DWORD), ("recorded", W.DWORD),
        ("user", C.c_size_t), ("flags", W.DWORD), ("loops", W.DWORD),
        ("next", C.c_void_p), ("reserved", C.c_size_t),
    ]


def checked(code):
    if code:
        raise OSError("waveIn unavailable")


def mic_level(pcm):
    """FlashCUA's RMS scale for the local indicator. Keep no audio history."""
    samples = memoryview(pcm)[:len(pcm) // 2 * 2].cast("h")
    rms = math.sqrt(sum(x * x for x in samples) / max(1, len(samples)))
    return min(1.0, rms / 5000)


CALLBACK_EVENT = 0x00050000
DONE = 1  # WHDR_DONE
OPEN_TIMEOUT = 3.0
_input = threading.Lock()  # never overlap device owners across sessions
_unreleased = None


class BufferSignal:
    """One WinMM manual-reset callback event. The headers own the queue."""

    def __init__(self):
        api = self.api = C.WinDLL("kernel32", use_last_error=True)
        api.CreateEventW.argtypes = (C.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR)
        api.CreateEventW.restype = W.HANDLE
        for name in ("ResetEvent", "SetEvent", "CloseHandle"):
            getattr(api, name).argtypes = (W.HANDLE,)
        api.WaitForSingleObject.argtypes = (W.HANDLE, W.DWORD)
        api.WaitForSingleObject.restype = W.DWORD
        self.handle = api.CreateEventW(None, True, False, None)
        if not self.handle:
            raise C.WinError(C.get_last_error())

    def wait(self, header, stopped):
        # Consume open/coalesced notifications before checking the condition
        # again. The driver or close() may signal during either check.
        if not self.api.ResetEvent(self.handle):
            raise C.WinError(C.get_last_error())
        if stopped.is_set() or header.flags & DONE:
            return True
        rc = self.api.WaitForSingleObject(self.handle, 60)
        if rc not in (0, 258):  # WAIT_OBJECT_0, WAIT_TIMEOUT
            raise C.WinError(C.get_last_error())
        return not rc

    def wake(self):
        self.api.SetEvent(self.handle)

    def close(self):
        self.api.CloseHandle(self.handle)


class Microphone:
    """One thread owns WinMM, from open through reset and unprepare.

    Driver calls may stall. The session can abandon this owner immediately
    without freeing a buffer the driver still holds or opening a second one.
    """
    def __init__(self, emit):
        self.emit = emit
        self.device = W.HANDLE()
        self.stop = threading.Event()
        self._gate = threading.Lock()
        self.worker = None
        self.signal = None
        self.buffers = []
        self.headers = []
        self.failed = False
        self.opening = False
        self.level = 0.0

    def start(self):
        self.opening = True
        self.deadline = time.monotonic() + OPEN_TIMEOUT
        self.worker = threading.Thread(target=self._run, daemon=True, name="mic-pcm")
        self.worker.start()

    def _cancelled(self):
        if self.stop.is_set():
            return True
        if time.monotonic() >= self.deadline:
            raise TimeoutError("microphone startup")
        return False

    def _run(self):
        try:
            while not self._cancelled():
                if not _input.acquire(timeout=.05):
                    continue
                try:
                    if _unreleased is not None:
                        raise OSError("input driver did not release buffers")
                    if self._cancelled():
                        return
                    self._prepare()
                    if self._cancelled():
                        return
                    checked(self.api.waveInStart(self.device))
                    if self._cancelled():
                        return
                    self.opening = False
                    self._stream()
                    return
                finally:
                    try:
                        self._dispose()
                    finally:
                        _input.release()
        except Exception:
            # The session reports the device failure without driver details.
            self.failed = True

    def _drop_signal(self):
        with self._gate:
            if self.signal:
                self.signal.close()
                self.signal = None

    def _prepare(self):
        api = self.api = C.WinDLL("winmm")
        api.waveInOpen.argtypes = (C.POINTER(W.HANDLE), W.UINT, C.POINTER(Format),
                                   C.c_size_t, C.c_size_t, W.DWORD)
        for name in ("waveInPrepareHeader", "waveInAddBuffer", "waveInUnprepareHeader"):
            getattr(api, name).argtypes = (W.HANDLE, C.POINTER(Header), W.UINT)
        for name in ("waveInStart", "waveInReset", "waveInClose"):
            getattr(api, name).argtypes = (W.HANDLE,)
        fmt = Format(1, 1, 16000, 32000, 2, 16, 0)
        self.signal = BufferSignal()
        code = api.waveInOpen(C.byref(self.device), 0xFFFFFFFF, C.byref(fmt),
                              self.signal.handle, 0, CALLBACK_EVENT)
        if code in (8, 10) and not self.device.value:  # NOTSUPPORTED, INVALFLAG
            self._drop_signal()
            if self._cancelled():
                return
            code = api.waveInOpen(C.byref(self.device), 0xFFFFFFFF, C.byref(fmt), 0, 0, 0)
        checked(code)
        for _ in range(8):
            if self._cancelled():
                return
            buf = C.create_string_buffer(640)
            self.buffers.append(buf)
            hdr = Header(C.addressof(buf), len(buf))
            checked(api.waveInPrepareHeader(self.device, C.byref(hdr), C.sizeof(Header)))
            self.headers.append(hdr)
            checked(api.waveInAddBuffer(self.device, C.byref(hdr), C.sizeof(Header)))

    def _stream(self):
        i = 0
        signal = self.signal
        progress = time.monotonic()
        try:
            while not self.stop.is_set():
                h = self.headers[i]
                if not h.flags & DONE:
                    if signal is None:
                        self.stop.wait(.003)
                    elif not signal.wait(h, self.stop) and h.flags & DONE:
                        # Some drivers accept CALLBACK_EVENT but only change
                        # the header flags. Fall back without reopening them.
                        signal = None
                    if not h.flags & DONE and not self.stop.is_set() and time.monotonic() - progress > 3:
                        # Even a silent, functioning PCM device returns buffers.
                        # A removed device must not leave a live-looking meter.
                        raise OSError("WinMM stopped returning audio")
                    continue
                # A scheduler delay can complete several buffers at once.
                queued = sum(b.recorded for b in self.headers if b.flags & DONE) - h.recorded
                end = time.perf_counter() * 1000 - queued / 32
                if not 0 < h.recorded <= h.length or h.recorded % 2:
                    raise OSError("Invalid WinMM buffer size")
                progress = time.monotonic()
                if not self.stop.is_set():
                    pcm = C.string_at(h.data, h.recorded)
                    self.emit(pcm, end)
                    # Let peaks decay across UI refreshes.
                    self.level = max(mic_level(pcm), self.level * .82)
                if self.stop.is_set():
                    break
                h.recorded = 0
                checked(self.api.waveInAddBuffer(self.device, C.byref(h), C.sizeof(Header)))
                i = (i + 1) % len(self.headers)
        except (OSError, ConnectionError):
            self.failed = True

    def close(self):
        """Request release without waiting on a driver in the session loop."""
        with self._gate:
            self.stop.set()
            # A stalled WinMM call can outlive the desktop session. Do not
            # keep its transport, screen cache and callback queue alive.
            self.emit = lambda *_: None
            if self.signal:
                self.signal.wake()
        self.level = 0.0

    def _dispose(self):
        # Called only by the owning thread, never from a concurrent close().
        global _unreleased
        self.level = 0.0
        if self.device.value:
            for attempt in range(3):
                if attempt:
                    time.sleep(.02)
                self.api.waveInReset(self.device)
                errors = [self.api.waveInUnprepareHeader(self.device, C.byref(h), C.sizeof(Header))
                          for h in self.headers]
                if not any(errors) and not self.api.waveInClose(self.device):
                    break
            else:
                # A broken driver still owns the memory. Keep at most this
                # one ring and signal alive, without retaining the session.
                # There must be no second open in this process.
                _unreleased = (self.device, self.headers, self.buffers, self.signal)
                self.failed = True
                return
            self.device = W.HANDLE()
        self._drop_signal()
        self.headers.clear()
        self.buffers.clear()
