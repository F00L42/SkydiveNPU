"""Entrypoint inside the UI-only preview, installed as deploy/portable_entry.py.

The unmodified demo launcher hard-codes --offline-demo and rejects user flags.
Deliberately omit the real CLI, transport, credentials, hooks and device access.
"""
import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
from pathlib import Path
import sys


def load_ui():
    from bench import display_probe

    # Same per-monitor DPI context as the main desktop client. Only let
    # the original panel measure and position its *own* demo window.
    native = display_probe.windows()
    panel = display_probe.offline_widgets()
    desktop = sys.modules["client.desktop"]
    desktop.enable_dpi = lambda: None  # already set before creating Tk
    for name, result, *args in (
        ("GetAncestor", W.HWND, W.HWND, W.UINT),
        ("GetWindowRect", W.BOOL, W.HWND, C.POINTER(W.RECT)),
        ("SetWindowPos", W.BOOL, W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT),
        ("SetWindowDisplayAffinity", W.BOOL, W.HWND, W.DWORD),
        ("MonitorFromPoint", W.HANDLE, W.POINT, W.DWORD),
        ("GetMonitorInfoW", W.BOOL, W.HANDLE, C.c_void_p),
        ("FlashWindow", W.BOOL, W.HWND, W.BOOL),
    ):
        fn = getattr(native, name)
        fn.argtypes, fn.restype = args, result
        setattr(desktop.user, name, fn)

    def exclude(win):
        hwnd = desktop.user.GetAncestor(win.winfo_id(), 2)
        return desktop.user.SetWindowDisplayAffinity(hwnd, 0x11)

    panel.exempt = exclude
    panel.Panel.save_settings = lambda self: None
    from client import demo
    return demo


def main(argv):
    if argv != ["--offline-demo"] or not sys.flags.isolated:
        return 1
    from bench import display_probe

    app = Path(__file__).resolve().parents[1]
    if app != Path(sys.executable).resolve().parent / "runtime/app":
        return 1
    data = json.loads((app/"bench/preview.json").read_bytes())
    digest = hashlib.sha256((app/"client/demo.py").read_bytes()).hexdigest()
    if data != {"client": display_probe.bootstrap(), "demo": digest}:
        raise RuntimeError("mixed preview files")
    return load_ui().show()


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except Exception:
        C.windll.user32.MessageBoxW(None, "无法打开离线演示。请将预览包完整解压至新目录后重试。",
                                    "SkydiveNPU", 16)
        code = 1
    raise SystemExit(code)
