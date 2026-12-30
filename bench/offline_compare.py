"""Run the same synthetic Windows harness against the local tree and 2b66b0e.

Never check out into the working directory. No remote, service or OS devices.
"""
import argparse
from contextlib import ExitStack
import gc
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

BASE = "2b66b0e40898df8a6765935d82e68a08c6920c4d"
ROOT = Path(__file__).resolve().parents[1]


def sources(previous, packages=("client", "server", "deploy")):
    data = subprocess.check_output(["git", "archive", "--format=zip", BASE, "client", "server", "deploy"],
                                   cwd=ROOT)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            if name.endswith(".py") and name.partition("/")[0] in packages:
                archive.extract(name, previous)


def render(out, before):
    from .ui_check import enable_dpi, snapshot, virtual_screen
    from client import overlay, panel
    import tkinter as tk
    enable_dpi()
    # Keep the old imports under a separate package name. Both versions use
    # the same pinned wire and geometry. Only these test windows are printed.
    with patch.object(sys, "path", [str(before.parent), *sys.path]):
        from previous.client import panel as baseline

    x, y, width, height = virtual_screen()
    x += width + 200
    y += height + 200
    rows = []
    for scale in (100, 150, 200):
        for name, module in (("old", baseline), ("new", panel)):
            root = tk.Tk()
            try:
                root.withdraw()
                root.tk.call("tk", "scaling", scale * 96 / 7200)
                root.overrideredirect(True)
                root.attributes("-disabled", True)
                root.attributes("-alpha", .005)
                root.geometry(f"+{x}+{y}")
                with ExitStack() as mocks:
                    for attr in ("prepare_gateway", "poll"):
                        mocks.enter_context(patch.object(module.Panel, attr))
                    mocks.enter_context(patch.object(module, "exempt", return_value=True))
                    mocks.enter_context(patch.object(module, "PREFS", before/"unused.json"))
                    area = (x, y, x+3840, y+2100)
                    mocks.enter_context(patch.object(overlay, "work_area", return_value=area))
                    app = module.Panel(root, SimpleNamespace(server="offline", relay="", hwnd=None,
                                                           mic=False, task=""))
                    root.geometry(f"+{x}+{y}")
                    if not module.passive(root):
                        raise RuntimeError("cannot mark panel as passive")
                    root.deiconify()
                    app.set_connection("共享桌面中", module.GREEN)
                    app.live_controls(True)
                    app.update("mic", dict(enabled=True))
                    app.update("guarded", dict(reason="hold_timeout"))
                    root.update()
                    if root.winfo_rootx() <= x-200 or root.winfo_rooty() <= y-200:
                        raise RuntimeError("the fixture must be offscreen")
                    snapshot(root, out / f"{name}-{scale}-guard.png")
                    row = dict(version=name, requested=scale, effective=round(app.scale, 3),
                               notice=app.notice.winfo_reqwidth(), available=app.width-2*app.px(15),
                               required=app.detail.winfo_reqwidth(), displayed=app.detail.winfo_width())
                    original = module.show_passive

                    def offscreen(win, **kw):
                        win.geometry(f"+{x}+{y}")
                        win.attributes("-alpha", .005)
                        win.attributes("-disabled", True)
                        return original(win, **kw)

                    mocks.enter_context(patch.object(module, "show_passive", offscreen))
                    note = "请在这里找到保存按钮，点击保存前一定要先核对当前的状态。" * 4
                    w, h = app.px(520), app.px(300)
                    view = SimpleNamespace(box=(x, y, w, h), foreground=1234,
                                           map=lambda *_: (x+10, y+12))
                    event = dict(view=view, step=(1, "note", (1, 2, note), True), units=(1000, 1000))
                    if name == "new":
                        # The UI thread must recheck queued annotations. Reproduce
                        # both outcomes without ever making a test window active.
                        app.session = SimpleNamespace(cancel=threading.Event(), over=threading.Event(),
                                                      last_view=view)
                        with patch.object(module.user, "GetForegroundWindow", return_value=5678):
                            app.draw(event)
                            assert app.drawing is None
                        with patch.object(module.user, "GetForegroundWindow", return_value=1234):
                            app.draw(event)
                    else:
                        app.draw(event)
                    win = app.drawing if name == "old" else app.drawing.window
                    canvas, = win.winfo_children()
                    canvas.configure(bg="#E4EAF3")
                    item, = [i for i in canvas.find_all() if canvas.type(i) == "text"]
                    row.update(area=[w, h], note_bbox=canvas.bbox(item))
                    snapshot(win, out / f"{name}-{scale}-note.png")
                    rows.append(row)
                    app.clear_drawing()
            finally:
                for job in root.tk.call("after", "info"):
                    root.after_cancel(job)
                root.destroy()
    (out / "layout.json").write_text(json.dumps(dict(baseline=BASE, rows=rows), indent=2), "utf8")
    print(json.dumps(rows))


def handshake(out, before):
    from .gateway_cost import gateway, measure, relay
    with patch.object(sys, "path", [str(before.parent), *sys.path]):
        from previous.deploy import gateway as old, relay as client
    for name, server, transport in (
            ("old", old, client), ("new", gateway, relay),
            ("old-client", gateway, client), ("old-gateway", old, relay)):
        rows = measure(out/f"gateway-{name}.json", 80, service=server, client=transport)
        if not all(r["tls_connections"] == (1 if name == "new" else 2) * r["sessions"]
                   for r in rows):
            raise RuntimeError(f"Unexpected number of connections: {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    options = ("layout", "control", "ingress", "log", "gateway", "mic", "gesture")
    parser.add_argument("--only", nargs="+", choices=options, default=options)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=out) as temp:
        before = Path(temp) / "previous"
        sources(before)
        if "gateway" in args.only:
            handshake(out, before)
        for label, module, params, order in (
                ("log", "log_cost", ["--repeat", "32"], (before, ROOT)),
                ("mic", "mic_lifecycle", ["--repeat", "24"], (before, ROOT)),
                ("gesture", "gesture_cost", ["--repeat", "32"], (before, ROOT)),
                ("control", "control_cost", ["--repeat", "240", "--idle-s", "10"], (before, ROOT)),
                ("ingress", "ingress", ["--repeat", "120"], (ROOT, before))):
            if label not in args.only:
                continue
            for folder in order:
                name = "old" if folder == before else "new"
                paths = [folder, ROOT, ROOT/"upstream/FlashCUA/live", ROOT/"upstream/FlashCUA/ril"]
                env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, paths)))
                subprocess.run([sys.executable, "-m", f"bench.{module}", *params,
                                "--out", str(out/f"{label}-{name}.json")],
                               cwd=folder, env=env, check=True)
        # Tcl finalizers must run on this thread. In particular, do not let a
        # subsequent gateway worker trigger cyclic GC for old Tk interpreters.
        if "layout" in args.only:
            render(out, before)
            gc.collect()


if __name__ == "__main__":
    main()
