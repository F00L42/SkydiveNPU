"""Measure the packaged Skydive widgets on this Windows PC, without a session.

Run only as a separate process. The appliance contains the actual layout
modules, CPython, Tcl/Tk, Pillow and no live client, hooks or transport.
No screenshots, application discovery, user text or settings changes.
"""
import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
import os
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace


SCHEMA = "skydive-display-v1"
SCALES = (100, 125, 150, 175, 200, 225, 250, 300)
UI_FILES = ("__init__", "activity", "panel_widgets", "strip", "overlay", "panel")
NOTE = "请在这里找到保存按钮，点击保存前一定要先核对当前的状态。" * 4
LONG = ("可以先打开「文件」，在“另存为”中选择目标文件夹，例如 Documents / 会议记录。"
        "把新文件命名为“本周计划（修订版）”，这样原稿就会保留。\n"
        "如果还要继续编辑，保留文档原来的格式。如果只想把排版好的版本发给同事，"
        "可以另存一份 PDF。导出前，建议用打印预览看一下表格是否跨页、标题是否完整。\n"
        "确认文件夹和名称后再点击「保存」。遇到同名文件时先取消，核对修改时间后再决定要保留哪一份。")
MESSAGES = {
    "short": "请核对 Microsoft Edge 的窗口标题，再把会议时间从三点改为四点。",
    "long": LONG,
    "path": "D:\\工作文件夹\\文稿 (终稿)\\Windows_窗口检查表.xlsx " * 8,
    "url": "https://example.invalid/" + "trA3_A01" * 65,
    "fallback": "请检查 🖥️ Café é 文字与标点。“测试用附件（修订版）” " * 7,
}
TITLES = ("处理中", "等待推理 · 第 4 位", "第 3 步  ·  输入文字", "已自动停止 · 已松开按键",
          "第 999 步  ·  等待画面更新", "第 99 步 · 特别长的文字" * 12)


def display_icon():
    from PIL import Image, ImageDraw

    im = Image.new("RGBA", (256, 256))
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((3, 3, 252, 252), radius=62, fill="#133445")
    draw.rounded_rectangle((37, 47, 219, 179), radius=20, outline="white", width=14)
    draw.line((128, 172, 128, 203), fill="white", width=14)
    draw.rounded_rectangle((84, 199, 172, 212), radius=6, fill="white")
    draw.line((82, 110, 113, 139, 175, 86), fill="#6BF1C8", width=17, joint="curve")
    return im


def bootstrap():
    app = Path(__file__).resolve().parents[1]
    for key in list(os.environ):
        if key.startswith(("SKYDIVE_", "LIVE_", "LIVENET", "BLUE_", "TCL_", "TK_")):
            del os.environ[key]
    version = dict(source="workspace", package=None)
    if Path(sys.executable).resolve().parent / "runtime/app" == app:
        runtime = app.parent
        if not sys.flags.isolated or any(not Path(s).resolve().is_relative_to(runtime) for s in sys.path):
            raise RuntimeError("unexpected Python path")
        os.environ["TCL_LIBRARY"] = str(runtime / "tcl/tcl8.6")
        os.environ["TK_LIBRARY"] = str(runtime / "tcl/tk8.6")
        manifest = json.loads((app/"bench/display.json").read_bytes())
        for name in UI_FILES:
            actual = hashlib.sha256((app/"client"/(name+".py")).read_bytes()).hexdigest()
            if manifest["modules"][name] != actual:
                raise RuntimeError("mixed client files")
        version = {k: manifest[k] for k in ("source", "package")}
    return version


def offline_widgets():
    """Satisfy UI imports without distributing any live implementations."""
    if any(name.startswith("client.") for name in sys.modules):
        raise RuntimeError("use a dedicated display process")

    def blocked(*args, **kwargs):
        raise RuntimeError("live operation unavailable")

    def inert(name, **values):
        mod = ModuleType(name)
        vars(mod).update(values)
        sys.modules[name] = mod

    inert("deploy.sites", SETUP=object())
    inert("client.desktop", Desk=blocked, Interrupted=RuntimeError, Takeover=RuntimeError,
          user=SimpleNamespace(GetForegroundWindow=lambda: 0), pid=blocked, virtual_screen=blocked)
    inert("client.reference", ROOT=Path(__file__).parent)
    inert("client.escape", Escape=blocked, last_input=blocked)
    inert("client.session", Session=blocked, TEAM_TEXT_LIMIT=4096,
          PACES={"deliberate": 1200, "balanced": 800, "fast": 400})
    inert("client.pacing", TIMINGS=("deliberate", "balanced", "fast"))
    from client import panel

    panel.exempt = lambda win: True
    panel.preferences = dict
    panel.Panel.poll = panel.Panel.prepare_gateway = lambda self: None
    return panel


def windows():
    user = C.WinDLL("user32", use_last_error=True)
    for name, ret, *args in (
        ("SetProcessDpiAwarenessContext", W.BOOL, W.HANDLE),
        ("SetThreadDpiAwarenessContext", W.HANDLE, W.HANDLE),
        ("GetAncestor", W.HWND, W.HWND, W.UINT),
        ("GetDpiForWindow", W.UINT, W.HWND),
        ("MonitorFromWindow", W.HANDLE, W.HWND, W.DWORD),
        ("GetMonitorInfoW", W.BOOL, W.HANDLE, C.c_void_p),
        ("SetWindowPos", W.BOOL, W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT),
        ("IsWindowVisible", W.BOOL, W.HWND),
    ):
        f = getattr(user, name)
        f.argtypes, f.restype = args, ret
    user.SetProcessDpiAwarenessContext(-4)
    if not user.SetThreadDpiAwarenessContext(-4):
        raise RuntimeError("DPI awareness unavailable")
    return user


def monitors(user, root):
    """Query DPI with our withdrawn 16x16 window. Do not collect device names."""
    from client.overlay import Monitor
    import tkinter as tk

    callback = C.WINFUNCTYPE(W.BOOL, W.HANDLE, W.HDC, C.POINTER(W.RECT), W.LPARAM)
    user.EnumDisplayMonitors.argtypes = (W.HDC, C.c_void_p, callback, W.LPARAM)
    user.EnumDisplayMonitors.restype = W.BOOL
    handles = []

    @callback
    def collect(handle, dc, rect, data):
        handles.append(handle)
        return True

    if not user.EnumDisplayMonitors(None, None, collect, 0) or not handles:
        raise RuntimeError("cannot determine work area")
    found = []
    win = tk.Toplevel(root)
    win.withdraw()
    try:
        win.overrideredirect(True)
        win.update_idletasks()
        hwnd = user.GetAncestor(win.winfo_id(), 2)
        if not hwnd or user.IsWindowVisible(hwnd):
            raise RuntimeError("expected a hidden window")
        for handle in handles:
            info = Monitor()
            info.size = C.sizeof(info)
            if not user.GetMonitorInfoW(handle, C.byref(info)):
                raise RuntimeError("display changed")
            r, a = info.bounds, info.work
            dpi = None
            # SWP_NOZORDER | SWP_NOACTIVATE. Only our hidden top-level window.
            if user.SetWindowPos(hwnd, None, a.left+8, a.top+8, 16, 16, 0x14):
                if user.MonitorFromWindow(hwnd, 0) == handle:
                    dpi = user.GetDpiForWindow(hwnd) or None
            if user.IsWindowVisible(hwnd):
                raise RuntimeError("unexpected visibility")
            found.append(dict(primary=bool(info.flags & 1), dpi=dpi,
                              screen=[r.right-r.left, r.bottom-r.top], work=[a.right-a.left, a.bottom-a.top]))
    finally:
        win.destroy()
    return sorted(found, key=lambda row: not row["primary"])


def environment_scale(root):
    return root.winfo_fpixels("1i") / 96


def without_spaces(text):
    return "".join(text.split())


def notice_checks(p, panel):
    samples = {key: ("已自动停止 · " + name, value) for key, (name, value) in panel.GUARDS.items()}
    samples.update({key: ("回答", value) for key, value in MESSAGES.items()})
    results = {}
    for key, (title, body) in samples.items():
        p.status_text(title, body)
        w = p.notice.winfo_reqwidth()
        h = p.detail.winfo_reqheight()
        actual = without_spaces(p.detail["text"])
        source = without_spaces(body)
        folded = p.detail.cget("cursor") == "hand2"
        if folded:
            start = actual.removesuffix("…展开实时日志")
            present = key in MESSAGES and start != actual and bool(start) and source.startswith(start)
        else:
            present = source == actual
        ok = (present and p.status["text"] == title and p.notice.winfo_manager() == "pack"
              and p.detail.winfo_manager() == "pack" and w <= p.content_width and h <= p.px(92)
              and p.root.winfo_reqheight() <= p.available_height and p.root.winfo_reqwidth() <= p.width)
        results[key] = dict(ok=ok, folded=folded, width=w, height=h,
                            panel_height=p.root.winfo_reqheight())
    return results


def borders(outer, inner):
    a, b, c, d = outer
    x, y, r, s = inner
    return min(x-a, y-b, c-r, d-s) if x < r and y < s else -1


def note_checks(p):
    from client.overlay import note
    import tkinter as tk

    canvas = tk.Canvas(p.root)
    results = {}
    for key, msg in (("long", NOTE), ("path", MESSAGES["path"]), ("fallback", MESSAGES["fallback"])):
        w, h = p.px(520), p.px(300)
        region = (0, 0, w, h)
        where = [(10, 12), (w-10, 12), (w-10, h-12), (10, h-12), (w//2, h//2)]
        for position, (x, y) in enumerate(where):
            canvas.delete("all")
            index = f"{key}-{position+1}"
            items = note(canvas, (x, y), region, msg, p.px)
            if not items:
                results[index] = dict(ok=False, missing=True)
                continue
            surface, text = items
            box, ink = canvas.bbox(surface), canvas.bbox(text)
            left, top, right, bottom = box
            clear = not (left <= x <= right and top <= y <= bottom)
            shown = without_spaces(canvas.itemcget(text, "text"))
            source = without_spaces(msg)
            folded = shown != source
            present = not folded or (len(shown) > 1 and shown.endswith("…") and source.startswith(shown[:-1]))
            margin = borders(box, ink)
            edge = borders(region, box)
            results[index] = dict(ok=present and clear and edge >= 0 and margin > 0, folded=folded,
                                  edge=edge, padding=margin, clear=clear)
    return results


def strip_checks(root, scale, limit):
    from client.strip import StatusPill

    def px(value):
        return max(1, round(scale*value))

    pill = StatusPill(root, px, max_width=limit)
    results = {}
    for recording in (False, True):
        for i, title in enumerate(TITLES):
            pill.show(recording, title, "暂停", working=True)
            w, h = pill.winfo_reqwidth(), pill.winfo_reqheight()
            ink = [pill.bbox(item) for item in pill.find_all() if pill.type(item) == "text"]
            edge = min(borders((0, 0, w, h), rect) for rect in ink)
            gap = pill.hits["keyboard"][0] - pill.bbox("status")[2]
            visible = pill.itemcget("status", "text")
            ok = (edge > 0 and gap > 0 and w == pill.bg.width() <= limit and h == pill.bg.height()
                  and bool(visible) and ("等待推理" not in title or "4" in visible))
            results[f"{'on' if recording else 'off'}-{i+1}"] = dict(
                ok=ok, width=w, height=h, edge=edge, gap=gap, folded=visible != title)
    return results


def run_case(root, panel, label, scale, work, strip_scale=None):
    import tkinter as tk

    before = set(root.tk.call("after", "info"))
    initial = root.tk.call("tk", "scaling")
    win = tk.Toplevel(root)
    win.withdraw()
    try:
        if label != "native":
            win.tk.call("tk", "scaling", scale*96/72)
        area = (0, 0, *work)
        panel.work_area = lambda *args: area
        p = panel.Panel(win, SimpleNamespace(server="offline", relay="", hwnd=None, mic=False, task=""))
        p.set_connection("共享桌面中", panel.GREEN)
        p.live_controls(True)
        p.mic.opening()
        p.halt.pack(side="right", anchor="s")
        body = notice_checks(p, panel)
        notes = note_checks(p)
        bar = panel.Panel.fit_scale(area, strip_scale or p.scale)
        outer = min(round(496*bar), work[0]-2*round(12*bar))
        strip = strip_checks(win, bar, outer)
        if win.winfo_ismapped():
            raise RuntimeError("test panel must remain withdrawn")
        groups = dict(notice=body, note=notes, strip=strip)
        return dict(label=label, requested=round(scale, 4), effective=round(p.scale, 4),
                    strip_scale=round(bar, 4), work=list(work), content=p.content_width, max_strip=outer,
                    max_detail=p.px(92), max_height=p.available_height,
                    header=p.connection.master.winfo_reqwidth(), controls=p.mic.master.master.winfo_reqwidth(),
                    linespace=p.detail_face.metrics("linespace"),
                    text_width=p.detail_face.measure("请确认窗口后重新下达指令。"),
                    groups=groups)
    finally:
        for item in set(root.tk.call("after", "info")) - before:
            win.after_cancel(item)
        win.destroy()
        root.tk.call("tk", "scaling", initial)


def summarize(cases):
    result = {}
    for group in ("notice", "note", "strip"):
        rows = [(case["label"], name, item) for case in cases for name, item in case["groups"][group].items()]
        result[group] = dict(checked=len(rows), failed=sum(not item["ok"] for _, _, item in rows),
                             folded=sum(bool(item.get("folded")) for _, _, item in rows),
                             issues=[[label, name] for label, name, item in rows if not item["ok"]])
    return result


def measure(user, version, panel, progress=None):
    import tkinter as tk
    from tkinter import font

    root = tk.Tk()
    root.withdraw()
    try:
        scale = environment_scale(root)
        displays = monitors(user, root)
        if not displays[0]["primary"]:
            raise RuntimeError("primary monitor missing")
        preferred = panel.FONT.lower() in {f.lower() for f in font.families(root)}
        primary = displays[0]
        plan = [("native", scale, primary["work"], (primary["dpi"] or 0)/96)]
        # Repeat with secondary work-area constraints and a requested Tk scale.
        # This cannot exercise an actual drag or per-monitor DPI transition.
        for index, display in enumerate(displays[1:], 2):
            if display["dpi"] is not None:
                plan.append((f"display-{index}", display["dpi"]/96, display["work"]))
        for percent in SCALES:
            plan.append((f"reference-{percent}", percent/100, (3840, 2100)))
        cases = []
        if progress:
            update = progress(root, primary["work"], len(plan))
        for index, row in enumerate(plan, 1):
            if progress and not update(index, row[0]):
                return None
            cases.append(run_case(root, panel, *row))
        summary = summarize(cases)
        ok = all(d["dpi"] for d in displays) and all(s["failed"] == 0 for s in summary.values())
        return dict(schema=SCHEMA, version=version, ok=ok, tk=root.tk.call("info", "patchlevel"),
                    preferred_font=preferred, displays=displays, cases=cases, summary=summary)
    finally:
        root.destroy()


def check_output(path):
    if path.drive.startswith("\\\\") or any(":" in part and part != path.anchor for part in path.parts):
        raise ValueError("expected a local path")
    if path.suffix.lower() != ".json" or path.is_reserved() or path.is_symlink():
        raise ValueError("expected a new JSON file")
    if path.exists():
        raise FileExistsError("use a new file")


def write(path, data):
    check_output(path)
    payload = json.dumps(data, indent=2, allow_nan=False) + "\n"
    with path.open("x", encoding="utf8", newline="\n") as file:
        file.write(payload)


def main(argv):
    if argv and (len(argv) != 2 or argv[0] != "--out"):
        return 2
    version = bootstrap()
    user = windows()
    panel = offline_widgets()
    if argv:
        path = Path(argv[1])
        check_output(path)
        result = measure(user, version, panel)
        write(path, result)
        return 0 if result["ok"] else 3
    from bench.display_view import progress, show
    result = measure(user, version, panel, progress)
    if result is not None:
        show(result, write)
    return 0


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except Exception as exc:
        if sys.argv[1:] and Path(sys.executable).name.lower().startswith("python"):
            raise
        if not sys.argv[1:]:
            C.windll.user32.MessageBoxW(None, f"未能完成测量。请先完整解压，再试一次。\n{type(exc).__name__}",
                                       "SkydiveNPU 显示自检", 16)
        code = 1
    raise SystemExit(code)
