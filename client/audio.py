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


class Microphone:
    """Eight 20 ms buffers; the producer timestamps the last sample in each."""
    def __init__(self, emit):
        self.emit = emit
        self.device = W.HANDLE()
        self.stop = threading.Event()
        self.worker = None
        self.buffers = []
        self.headers = []
        self.failed = False
        self.level = 0.0

    def start(self):
        api = self.api = C.WinDLL("winmm")
        api.waveInOpen.argtypes = (C.POINTER(W.HANDLE), W.UINT, C.POINTER(Format),
                                   C.c_size_t, C.c_size_t, W.DWORD)
        for name in ("waveInPrepareHeader", "waveInAddBuffer", "waveInUnprepareHeader"):
            getattr(api, name).argtypes = (W.HANDLE, C.POINTER(Header), W.UINT)
        for name in ("waveInStart", "waveInReset", "waveInClose"):
            getattr(api, name).argtypes = (W.HANDLE,)
        fmt = Format(1, 1, 16000, 32000, 2, 16, 0)
        checked(api.waveInOpen(C.byref(self.device), 0xFFFFFFFF, C.byref(fmt), 0, 0, 0))
        for _ in range(8):
            buf = C.create_string_buffer(640)
            self.buffers.append(buf)
            hdr = Header(C.addressof(buf), len(buf))
            checked(api.waveInPrepareHeader(self.device, C.byref(hdr), C.sizeof(Header)))
            self.headers.append(hdr)
            checked(api.waveInAddBuffer(self.device, C.byref(hdr), C.sizeof(Header)))
        checked(api.waveInStart(self.device))
        self.worker = threading.Thread(target=self._stream, daemon=True, name="mic-pcm")
        self.worker.start()

    def _stream(self):
        i = 0
        try:
            while not self.stop.is_set():
                h = self.headers[i]
                if not h.flags & 1:  # WHDR_DONE
                    self.stop.wait(.003)
                    continue
                # A scheduler delay can complete several buffers at once.
                queued = sum(b.recorded for b in self.headers if b.flags & 1) - h.recorded
                end = time.perf_counter() * 1000 - queued / 32
                if h.recorded and not self.stop.is_set():
                    pcm = C.string_at(h.data, h.recorded)
                    self.emit(pcm, end)
                    # Let peaks decay across the UI's 50 ms polling interval.
                    self.level = max(mic_level(pcm), self.level * .82)
                h.recorded = 0
                checked(self.api.waveInAddBuffer(self.device, C.byref(h), C.sizeof(Header)))
                i = (i + 1) % len(self.headers)
        except (OSError, ConnectionError):
            self.failed = True

    def close(self):
        self.stop.set()
        if self.worker:
            self.worker.join()
        self.level = 0.0
        if self.device.value:
            self.api.waveInReset(self.device)
            for h in self.headers:
                self.api.waveInUnprepareHeader(self.device, C.byref(h), C.sizeof(Header))
            self.api.waveInClose(self.device)
            self.device = W.HANDLE()
        self.headers.clear()
        self.buffers.clear()
