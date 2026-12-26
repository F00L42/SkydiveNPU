"""An emergency stop independent of model-issued Esc and the Tk event loop."""
import ctypes as C
import threading
from ctypes import wintypes as W


class Escape:
    def __init__(self, callback):
        self.callback = callback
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
                if data[0] == 0x1B and not data[2] & 0x10:  # skip LLKHF_INJECTED
                    self.callback()
            return user.CallNextHookEx(None, code, message, addr)

        handle = user.SetWindowsHookExW(13, hook, kernel.GetModuleHandleW(None), 0)
        self.ok = bool(handle)
        self.ready.set()
        if not handle:
            return
        try:
            message = W.MSG()
            while not self.quit.is_set():
                # Wait for keyboard messages OR periodically check for shutdown.
                user.MsgWaitForMultipleObjects(0, None, False, 40, 0x04FF)
                while user.PeekMessageW(C.byref(message), None, 0, 0, 1):
                    user.TranslateMessage(C.byref(message))
                    user.DispatchMessageW(C.byref(message))
        finally:
            user.UnhookWindowsHookEx(handle)
