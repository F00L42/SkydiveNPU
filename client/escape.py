"""An emergency stop independent of model-issued Esc and the Tk event loop."""
import ctypes as C
import threading
import time
from ctypes import wintypes as W


_last_input = float("-inf")


def last_input():
    """Local monotonic timestamp only. Never store physical keys or clicks."""
    return _last_input


def _mark_input(wake=None):
    global _last_input
    _last_input = time.perf_counter() * 1000
    if wake is not None:
        wake()


def _keyboard(message, vk, flags, stop, wake=None):
    if message not in (0x100, 0x104) or flags & 0x10:  # LLKHF_INJECTED
        return
    if vk == 0x1B:
        stop()
    else:
        _mark_input(wake)


def _mouse(message, flags, x, y, anchor, wake=None):
    if flags & 1:  # LLMHF_INJECTED
        return (x, y) if message == 0x200 else anchor
    if message == 0x200:  # Ignore jitter. Keep a single transient reference point.
        if anchor is None:
            return x, y
        if max(abs(x - anchor[0]), abs(y - anchor[1])) < 16:
            return anchor
    elif message not in (0x201, 0x204, 0x207, 0x20A, 0x20B, 0x20E):
        return anchor
    _mark_input(wake)
    return x, y


class Escape:
    def __init__(self, callback, *, wake=None):
        self.callback = callback
        self.wake = wake
        self.ready = threading.Event()
        self.quit = threading.Event()
        self.ok = False

    def __enter__(self):
        self.thread = threading.Thread(target=self._pump, daemon=True, name="physical-esc")
        self.thread.start()
        if not self.ready.wait(3) or not self.ok:
            self.quit.set()
            raise OSError("global Esc unavailable")
        return self

    def __exit__(self, *args):
        self.quit.set()
        self.thread.join(timeout=1)

    def _pump(self):
        user = C.WinDLL("user32", use_last_error=True)
        kernel = C.WinDLL("kernel32", use_last_error=True)
        procedure = C.WINFUNCTYPE(C.c_ssize_t, C.c_int, W.WPARAM, W.LPARAM)
        user.SetWindowsHookExW.argtypes = (C.c_int, procedure, W.HINSTANCE, W.DWORD)
        user.SetWindowsHookExW.restype = W.HANDLE
        user.CallNextHookEx.argtypes = (W.HANDLE, C.c_int, W.WPARAM, W.LPARAM)
        user.CallNextHookEx.restype = C.c_ssize_t
        user.UnhookWindowsHookEx.argtypes = (W.HANDLE,)
        kernel.GetModuleHandleW.restype = W.HMODULE

        @procedure
        def hook(code, message, addr):
            if code == 0 and message in (0x100, 0x104):
                # KBDLLHOOKSTRUCT { vkCode, scanCode, flags, ... }.
                data = (W.DWORD * 3).from_address(addr)
                _keyboard(message, data[0], data[2], self.callback, self.wake)
            return user.CallNextHookEx(None, code, message, addr)

        anchor = None

        @procedure
        def mouse(code, message, addr):
            nonlocal anchor
            if code == 0:
                # MSLLHOOKSTRUCT { POINT pt, DWORD mouseData, DWORD flags, ... }
                data = (W.LONG * 4).from_address(addr)
                anchor = _mouse(message, data[3], data[0], data[1], anchor, self.wake)
            return user.CallNextHookEx(None, code, message, addr)

        module = kernel.GetModuleHandleW(None)
        keys = user.SetWindowsHookExW(13, hook, module, 0)
        pointer = user.SetWindowsHookExW(14, mouse, module, 0)
        try:
            self.ok = bool(keys and pointer)
            self.ready.set()
            if not self.ok:
                return
            message = W.MSG()
            while not self.quit.is_set():
                # Wait for keyboard messages OR periodically check for shutdown.
                user.MsgWaitForMultipleObjects(0, None, False, 40, 0x04FF)
                while user.PeekMessageW(C.byref(message), None, 0, 0, 1):
                    user.TranslateMessage(C.byref(message))
                    user.DispatchMessageW(C.byref(message))
        finally:
            for handle in (keys, pointer):
                if handle:
                    user.UnhookWindowsHookEx(handle)
