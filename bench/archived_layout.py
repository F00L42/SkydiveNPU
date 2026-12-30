"""Compare the same Windows labels and annotations on v3 and today's kit.

Load v3's verified Python files, never launch a live client. Draw only passive
offscreen windows with synthetic events. PrintWindow is limited to test HWNDs.
"""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
import threading
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

from .legacy_matrix import V3_CLIENT, V3_SHA, install, require

SCALES = (100, 125, 150, 175, 200, 225, 250, 300)
GUARDS = ("focus", "stale", "user", "blocked", "invalid", "repeat")
ANSWER = "请核对 Microsoft Edge 的窗口标题，再把会议时间从三点改为四点。"
NOTE = "请在这里找到保存按钮，点击保存前一定要先核对当前的状态。" * 4


def fits(box, width, height):
    x1, y1, x2, y2 = box
    return 0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height


def words(text):
    return "".join(text.split())


def annotations(app, module, current, root, x, y, dest):
    from .ui_check import snapshot
    show = module.show_passive

    def hidden(win, **kw):
        win.geometry(f"+{x}+{y}")
        win.attributes("-alpha", .005)
        win.attributes("-disabled", True)
        return show(win, **kw)

    w, h = app.px(520), app.px(300)
    boxes, complete = [], []
    for u, v in [(10, 12), (w-10, 12), (w-10, h-12), (10, h-12), (w//2, h//2)]:
        view = SimpleNamespace(box=(x, y, w, h), foreground=1234, map=lambda *_: (x+u, y+v))
        event = dict(view=view, step=(1, "note", (1, 2, NOTE), True), units=(1000, 1000))
        with patch.object(module, "show_passive", hidden):
            if current:
                app.session = SimpleNamespace(cancel=threading.Event(), over=threading.Event(), last_view=view)
                with patch.object(module.user, "GetForegroundWindow", return_value=1234):
                    app.draw(event)
            else:
                app.draw(event)
        win = app.drawing.window if current else app.drawing
        canvas, = win.winfo_children()
        root.update()
        require(win.winfo_rootx() == x and win.winfo_rooty() == y, "misplaced overlay")
        item, = [i for i in canvas.find_all() if canvas.type(i) == "text"]
        boxes.append(list(canvas.bbox(item)))
        shown = words(canvas.itemcget(item, "text"))
        complete.append(shown == words(NOTE))
        require(complete[-1] or (len(shown) > 1 and shown.endswith("…") and
                                words(NOTE).startswith(shown[:-1])), "wrong annotation")
        if current:
            a, b, c, d = boxes[-1]
            require(not (a <= u <= c and b <= v <= d), "covered annotation target")
        if dest and len(boxes) == 1:
            canvas.configure(bg="#E4EAF3")
            snapshot(win, dest.with_name(dest.name+"-note.png"))
        app.clear_drawing()
    return dict(width=w, height=h, boxes=boxes, complete=complete,
                inside=sum(fits(b, w, h) for b in boxes))


def measure(module, current, scale, dest, prefs, x, y):
    from client import overlay, panel
    from .ui_check import snapshot
    root = tk.Tk()
    try:
        root.withdraw()
        root.tk.call("tk", "scaling", scale * 96 / 7200)
        root.overrideredirect(True)
        root.attributes("-disabled", True)
        root.attributes("-alpha", .005)
        root.geometry(f"+{x}+{y}")
        with ExitStack() as mocks:
            for attr in ("begin", "prepare_gateway", "poll"):
                mocks.enter_context(patch.object(module.Panel, attr))
            for obj, attr, value in (
                    (module, "exempt", True), (root, "winfo_screenwidth", 3840),
                    (root, "winfo_screenheight", 2100), (panel, "work_area", (x, y, x+3840, y+2100)),
                    (overlay, "work_area", (x, y, x+3840, y+2100))):
                mocks.enter_context(patch.object(obj, attr, return_value=value))
            mocks.enter_context(patch.object(module, "PREFS", prefs))
            args = SimpleNamespace(server="offline", relay="", hwnd=None, mic=False, task="")
            app = module.Panel(root, args)
            root.geometry(f"+{x}+{y}")
            require(module.passive(root), "test window must be passive")
            root.deiconify()
            app.set_connection("共享桌面中", module.GREEN)
            app.live_controls(True)
            app.update("mic", dict(enabled=True))
            labels = {}
            for reason in (*GUARDS, "answer"):
                if reason == "answer":
                    app.update("result", dict(status="answer", text=ANSWER))
                    title, detail = "回答", ANSWER
                else:
                    app.update("guarded", dict(reason=reason))
                    label, detail = module.GUARDS[reason]
                    title = f"已自动停止 · {label}"
                root.update()
                require(root.winfo_rootx() == x and root.winfo_rooty() == y, "misplaced panel")
                require(app.notice.winfo_ismapped() and app.detail.winfo_ismapped(), "missing label")
                require(app.status["text"] == title and words(app.detail["text"]) == words(detail),
                        "unexpected or truncated label")
                fields = {}
                for name in ("status", "detail", "notice"):
                    w = getattr(app, name)
                    fields[name] = [w.winfo_reqwidth(), w.winfo_width(), w.winfo_reqheight(), w.winfo_height()]
                labels[reason] = fields
                if dest and reason in {"repeat", "answer"}:
                    snapshot(root, dest.with_name(dest.name+"-"+reason+".png"))
            notes = annotations(app, module, current, root, x, y, dest)
            return dict(scale=scale, effective=round(app.scale, 3), labels=labels, notes=notes)
    finally:
        for job in root.tk.call("after", "info"):
            root.after_cancel(job)
        root.destroy()


def check(rows, current):
    require([r["scale"] for r in rows] == list(SCALES), "incomplete scale sweep")
    panels = clipped = outside = shortened = 0
    for row in rows:
        require(abs(row["effective"] - row["scale"]/100) <= .03, "unexpected scale")
        require(set(row["labels"]) == {*GUARDS, "answer"}, "missing text case")
        for fields in row["labels"].values():
            require(set(fields) == {"status", "detail", "notice"}, "missing controls")
            for dims in fields.values():
                require(len(dims) == 4 and all(type(v) is int and v > 0 for v in dims), "bad dimensions")
            panels += 1
            clipped += any(w > actual or h > ah for w, actual, h, ah in fields.values())
        notes = row["notes"]
        require(len(notes["complete"]) == 5 and all(type(c) is bool for c in notes["complete"]),
                "missing annotation content")
        shortened += notes["complete"].count(False)
        count = sum(fits(b, notes["width"], notes["height"]) for b in notes["boxes"])
        require(len(notes["boxes"]) == 5 and notes["inside"] == count, "missing annotation")
        outside += 5 - count
    if current:
        require(not (outside or clipped), "text does not fit current build")
    return dict(panels=panels, clipped=clipped, annotations=5*len(rows), outside=outside,
                shortened=shortened)


def run(v3, kit, out):
    from . import ui_check as ui, windows_offline
    from client import panel
    from deploy.release import APP, digest
    current = windows_offline.source_check(kit)
    zip_path = v3/V3_CLIENT
    require(not zip_path.is_symlink() and digest(zip_path) == V3_SHA, "unexpected v3 package")
    out.mkdir(parents=True, exist_ok=False)
    ui.enable_dpi()
    left, top, width, height = ui.virtual_screen()
    x, y = left+width+500, top+height+500
    before = ui.user.GetForegroundWindow()
    data = dict(schema="windows-labels-v1", archived=V3_SHA, packages=current,
                work_area=[3840, 2100], tk=tk.Tcl().call("info", "patchlevel"), versions={})
    with tempfile.TemporaryDirectory(dir=out) as folder:
        base = Path(folder)
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                if info.filename.startswith(APP+"client/") and info.filename.endswith(".py"):
                    install(base/"archived", info.filename[len(APP):], archive.read(info))
                if info.filename.startswith(APP+"upstream/") and info.filename.endswith(".py"):
                    rel = info.filename[len(APP):]
                    require((windows_offline.ROOT/rel).read_bytes() == archive.read(info), "different codec")
        with patch.object(sys, "path", [str(base), *sys.path]):
            from archived.client import panel as legacy
        require(Path(legacy.__file__).resolve().is_relative_to(base), "archive not loaded")
        for key in GUARDS:
            require(legacy.GUARDS[key] == panel.GUARDS[key], "labels must agree")
        for key, module in (("v3", legacy), ("current", panel)):
            rows = [measure(module, key == "current", scale, out/key if scale == 150 else None,
                            base/"unused.json", x, y) for scale in SCALES]
            totals = check(rows, key == "current")
            print(key, totals, flush=True)
            data["versions"][key] = dict(totals=totals, rows=rows)
    require(before == ui.user.GetForegroundWindow(), "foreground changed")
    require(current == windows_offline.source_check(kit), "source changed")
    with (out/"windows-labels-v1.json").open("x", encoding="utf8", newline="\n") as f:
        json.dump(data, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for option in ("--v3", "--kit", "--out"):
        p.add_argument(option, type=Path, required=True)
    args = p.parse_args()
    run(args.v3.resolve(), args.kit.resolve(), args.out.absolute())
