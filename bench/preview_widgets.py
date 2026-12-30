"""Run only as a child of check_preview, with the verified runtime unpacked."""
import ctypes as C
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import ModuleType


def check(home):
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode and __debug__):
        raise RuntimeError("Expected an isolated test process with assertions enabled")
    runtime = home / "runtime"
    app = runtime / "app"
    os.environ["TCL_LIBRARY"] = str(runtime / "tcl/tcl8.6")
    os.environ["TK_LIBRARY"] = str(runtime / "tcl/tk8.6")
    sys.path[:0] = [str(runtime / n) for n in ("Lib", "DLLs", "Lib/site-packages", "app")]
    from deploy.portable_entry import load_ui
    demo = load_ui()
    from client import panel, overlay
    from PIL import Image
    import tkinter as tk

    for module in (demo, panel, overlay, Image, tk):
        assert Path(module.__file__).resolve().is_relative_to(runtime)
    assert not any(name in sys.modules for name in ("client.audio", "client.capture", "deploy.gateway",
                                                     "deploy.windows", "mss", "numpy", "paramiko", "wire"))
    for key in ("desktop", "session", "reference", "escape"):
        assert not hasattr(sys.modules["client." + key], "__file__")
    assert not hasattr(panel.user, "SendInput") and panel.user.GetForegroundWindow() == 0
    # Reuse the production ZIP's exact walkthrough tests. The extra Win32
    # style functions below are for keeping the test windows passive only.
    sys.modules["client.site_dialog"] = ModuleType("client.site_dialog")
    spec = importlib.util.spec_from_file_location("ui_check", Path(__file__).with_name("ui_check.py"))
    checks = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checks)
    api = C.WinDLL("user32")
    api.GetForegroundWindow.restype = C.c_void_p
    before = api.GetForegroundWindow()
    for name in ("GetWindowLongPtrW", "SetWindowLongPtrW"):
        setattr(panel.user, name, getattr(api, name))
    away = f"+{api.GetSystemMetrics(76)+api.GetSystemMetrics(78)+500}+{api.GetSystemMetrics(77)+api.GetSystemMetrics(79)+500}"
    root = tk.Tk()
    root.withdraw()
    errors = []
    root.report_callback_exception = lambda t, *args: errors.append(t.__name__)
    results = []
    try:
        for width, height in ((640, 480), (1366, 728), (3840, 2100)):
            panel.work_area = lambda win: (0, 0, width, height)
            for scale in (100, 125, 150, 175, 200, 225, 250, 300):
                win = tk.Toplevel(root)
                win.withdraw()
                win.tk.call("tk", "scaling", scale * 96 / 7200)
                win.overrideredirect(True)
                win.attributes("-alpha", .005)
                win.attributes("-disabled", True)
                p = demo.Demo(win)
                win.geometry(away)
                assert panel.passive(win)
                win.deiconify()
                root.update()
                assert p.px(424) == win.winfo_width()
                p.toggle_keyboard()
                p.remove_hint()
                p.editor.insert("1.0", "测试长指令与工作区滚动 " * 30)
                p.toggle_log()
                p.update("guarded", dict(reason="hold_timeout"))
                root.update()
                assert int(p.editor["height"]) == 4
                assert p.log_view.text.winfo_height() > p.px(32)
                counters = checks.demo_journey(p)
                counters.update(checks.demo_scenes(p, lambda key, w: w.update()))
                assert not errors, errors
                results.append(dict(width=width, height=height, scale=scale, **counters))
                win.withdraw()
                for job in root.tk.call("after", "info"):
                    root.tk.call("after", "cancel", job)
                p.close()
    finally:
        root.destroy()
    assert not errors and before == api.GetForegroundWindow(), errors
    return dict(cases=len(results), no_live_modules=True, same_foreground=True, **{
        key: sum(r[key] for r in results) for key in
        ("callbacks", "transitions", "cancelled", "scenes", "sample_positions")})


if __name__ == "__main__":
    print(json.dumps(check(Path(sys.argv[1]).resolve())))
