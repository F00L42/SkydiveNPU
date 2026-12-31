"""Exercise the actual Windows Tk widgets with synthetic, off-screen content.

No service discovery, sessions, hooks, microphone, input injection or desktop
capture. Optional snapshots use only the test process's own window DC.
"""
import argparse
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import sys
import threading
import tkinter as tk
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from client import demo, panel, site_dialog
from client.desktop import enable_dpi, user, virtual_screen
from client.overlay import close_icon, note
from client.strip import StatusPill, placement


def cross_screen(win, pill):
    """Exercise actual HWND geometry, without putting a window on any user monitor."""
    x, y, w, h = virtual_screen()
    moves = []
    for dpi, left, top, size in (
            (144, x-3000, y-1400, 2560), (192, x-2700, y+200, 2400),
            (288, x+w+150, y+h+150, 640), (96, x+200, y-1600, 1920)):
        area = left, top, left+size, top+800
        scale = panel.Panel.fit_scale(area, dpi/96)
        def px(value):
            return max(1, round(value*scale))
        pill.rescale(px)
        pill.show(True, "执行中 · " + "等待新画面" * 32, "暂停", working=True)
        width, height, gap = pill.winfo_reqwidth(), pill.winfo_reqheight(), px(12)
        assert width+gap*2 <= size and width == pill.bg.width()
        for dock in ("left", "center", "right"):
            for bottom in (False, True):
                win.geometry(placement(win, area, dock, bottom, width, height, gap))
                win.update()
                actual = win.winfo_rootx(), win.winfo_rooty()
                expected_x = {"left": left+gap, "center": (2*left+size-width)//2,
                              "right": left+size-width-gap}[dock]
                assert actual == (expected_x, top+800-height-gap if bottom else top+gap)
                assert win.winfo_width() == width and win.winfo_height() == height
                assert user.GetForegroundWindow() != user.GetAncestor(win.winfo_id(), 2)
                assert pill.bbox("status")[2] < pill.hits["keyboard"][0]
                moves.append(dict(dpi=dpi, dock=dock, bottom=bottom,
                                  negative_x=actual[0]<0, negative_y=actual[1]<0))
    return moves


def read_client(widget):
    """Print only a synthetic Tk window owned by this process, never the screen."""
    gdi = C.WinDLL("gdi32")
    for dll, name, ret, *args in [
        (user, "GetDC", W.HDC, W.HWND),
        (user, "ReleaseDC", C.c_int, W.HWND, W.HDC),
        (user, "PrintWindow", W.BOOL, W.HWND, W.HDC, W.UINT),
        (gdi, "CreateCompatibleDC", W.HDC, W.HDC),
        (gdi, "CreateCompatibleBitmap", W.HANDLE, W.HDC, C.c_int, C.c_int),
        (gdi, "SelectObject", W.HANDLE, W.HDC, W.HANDLE),
        (gdi, "GetDIBits", C.c_int, W.HDC, W.HANDLE, W.UINT, W.UINT, C.c_void_p, C.c_void_p, W.UINT),
        (gdi, "DeleteObject", W.BOOL, W.HANDLE),
        (gdi, "DeleteDC", W.BOOL, W.HDC),
    ]:
        fn = getattr(dll, name)
        fn.restype, fn.argtypes = ret, args

    w, h = widget.winfo_width(), widget.winfo_height()
    hwnd = user.GetAncestor(widget.winfo_id(), 2)
    if not hwnd or panel.pid(hwnd) != os.getpid() or not widget.winfo_ismapped():
        raise RuntimeError("can only print the test window")
    src = user.GetDC(hwnd)
    dc = gdi.CreateCompatibleDC(src)
    bmp = gdi.CreateCompatibleBitmap(src, w, h)
    old = gdi.SelectObject(dc, bmp)
    try:
        if not old or not user.PrintWindow(hwnd, dc, 3):
            raise RuntimeError("cannot print Tk client")
        gdi.SelectObject(dc, old)
        info = (C.c_int * 11)(40, w, -h, 1 | (32 << 16), 0, 0, 0, 0, 0, 0, 0)
        buf = C.create_string_buffer(4 * w * h)
        if gdi.GetDIBits(dc, bmp, 0, h, buf, C.byref(info), 0) != h:
            raise RuntimeError("missing Tk client pixels")
        image = Image.frombytes("RGB", (w, h), buf.raw, "raw", "BGRX")
        return image
    finally:
        gdi.SelectObject(dc, old)
        gdi.DeleteObject(bmp)
        gdi.DeleteDC(dc)
        user.ReleaseDC(hwnd, src)


def snapshot(widget, path, *, pill=None):
    def repaint(w):
        if w.winfo_ismapped():
            w.event_generate("<Expose>", width=w.winfo_width(), height=w.winfo_height())
            for child in w.winfo_children():
                repaint(child)

    widget.update()
    repaint(widget)
    widget.update()
    # Let the compositor commit the resized surface before PrintWindow.
    widget.after(75)
    widget.update()
    image = read_client(widget)
    if pill is not None:
        # Only the visible pill belongs in the gallery. Check both edges
        # against the actual Tk image before exporting the exact child area.
        x, y = pill.winfo_x(), pill.winfo_y()
        w, h = pill.winfo_width(), pill.winfo_height()
        if not (0 <= x <= image.width-w and y == 0 and h == image.height and
                w == pill.bg.width() and h == pill.bg.height()):
            raise RuntimeError(f"misplaced pill in {path.name}")
        image = image.crop((x, y, x+w, y+h))
        for point in ((4, h//2), (w-5, h//2)):
            expected = tuple(widget.tk.call(str(pill.bg), "get", *point))
            if image.getpixel(point) != expected:
                raise RuntimeError(f"clipped pill in {path.name}")
    if all(a == b for a, b in image.getextrema()):
        raise RuntimeError(f"blank snapshot {path.name}")
    if image.getpixel((image.width-5, image.height//2)) == (0, 0, 0):
        raise RuntimeError(f"incomplete right edge in {path.name}")
    image.save(path)


def dense_text(root):
    """Measure actual Tk requests with fallback fonts. Never change OS preferences."""
    from tkinter import font
    from contextlib import ExitStack

    samples = (
        "建议新建一份“12 月工作进度（终稿）”，再点「保存」；有附件时请检查路径。",
        "https://example.invalid/a2C_0123456789abcdefXY/a?key=" + "wT9A_b.txt" * 61,
        "C:\\Users\\办公目录\\很长的目录 (1)\\示例文件.xlsx " * 47,
        "打开报告🙂，检查 Café 与 CAFE\u0301 的间距。「保存」" * 20,
        "✍️ 👩🏽\u200d💻 👪 中文：合并，哪里？＿【答复】" * 32,
        "日月・報告（入力）　画面\u3000操作 한글 입력" * 17,
        "مثال على النص الطويل نافذة تسجيل دخول " * 12,
        "附件 📎\t１２３４５６７８９\n阿拉伯数字 0123，成功。" * 58,
        "🙂" * 500, "W" * 500, "⟶" * 800, "ፍትሕ 𝛀 Γδ .ኡ" * 50,
        "。" * 180, "（" * 180, "第一列\t\t第二列\n　结束\n" * 120,
        "零\u200b宽\u2060空\u200b格 " * 88, "全角ＡＡＢＢ... www.example.invalid/测试 " * 33,
        "A\u0301" * 500, " " * 150 + "确定" + " " * 100 + "结束", "\u200d" * 407,
    )
    scales = (60, 62, 70, 77, 99, 100, 112, 120, 125, 134, 150, 161, 175, 200, 210, 225, 250, 300)
    sizes = (1, 1.25, 1.5, 2)
    labels = notes = 0
    args = SimpleNamespace(server="offline", relay="", hwnd=None, mic=False, task="")
    root.withdraw()
    with ExitStack() as stack:
        for attr in ("prepare_gateway", "poll", "restore"):
            stack.enter_context(patch.object(panel.Panel, attr))
        stack.enter_context(patch.object(panel, "exempt", return_value=True))
        stack.enter_context(patch.object(panel, "work_area", return_value=(0, 0, 3840, 2100)))
        stack.enter_context(patch.object(panel, "preferences", return_value={}))
        for percent in scales:
            win = tk.Toplevel(root)
            win.withdraw()
            try:
                win.tk.call("tk", "scaling", percent * 96 / 7200)
                p = panel.Panel(win, args)
                w, h = p.px(374), p.px(224)
                canvas = tk.Canvas(win)
                for factor in sizes:
                    if factor > 1:
                        p.detail_face = font.Font(root=win, family=panel.FONT, size=-p.px(13.333 * factor))
                        p.detail.config(font=p.detail_face)
                    for i, message in enumerate(samples):
                        info = percent, factor, i
                        p.status_text("回答", message)
                        assert p.notice.winfo_reqwidth() <= p.content_width, info
                        assert p.detail.winfo_reqheight() <= p.px(92), info
                        labels += 1
                        if factor != 1:
                            continue
                        for x, y in ((w // 2, h // 2), (0, 0), (w, h)):
                            canvas.delete("all")
                            frame, text = note(canvas, (x, y), (0, 0, w, h), message, p.px)
                            a, b, c, d = canvas.bbox(frame)
                            e, f, g, j = canvas.bbox(text)
                            assert 0 <= a < e < g < c <= w and 0 <= b < f < j < d <= h, info
                            assert not (a <= x <= c and b <= y <= d), info
                            notes += 1
            finally:
                for job in root.tk.call("after", "info"):
                    root.tk.call("after", "cancel", job)
                win.destroy()
    return dict(scales=len(scales), samples=len(samples), fonts=len(sizes), labels=labels, notes=notes)


def dense_strip(root):
    """Include fractional effective scales used on smaller monitors."""
    root.withdraw()
    titles = ("执行中", "等待推理 · 第 15 位", "第 3 步  ·  输入文字", "第 4 步  ·  组合键",
              "等待推理 · 第 127 位", "已识别", "第 999 步  ·  等待画面更新",
              "第 99999999 步  ·  超长提示" * 6, "测试 A…🎉 🐱 € " + "A£É……"*8, "处理中")
    states = stationary = numbers = 0
    for percent in range(60, 301):
        def px(n):
            return max(1, round(n * (percent/100)))
        limit = px(424) - 2*px(15)
        pill = StatusPill(root, px, max_width=limit)
        try:
            for working in (True, False):
                for mic in (False, True):
                    hits = set()
                    for status in titles:
                        pill.show(mic, status, "暂停", working=working)
                        w, h = pill.winfo_reqwidth(), pill.winfo_reqheight()
                        info = (percent, working, mic, status, w, limit)
                        assert w == pill.bg.width() <= limit and h == pill.bg.height(), info
                        for item in pill.find_all():
                            if pill.type(item) == "text":
                                a, b, c, d = pill.bbox(item)
                                assert 0 < a < c < w and 0 < b < d < h, info
                        assert pill.bbox("status")[2] < pill.hits["keyboard"][0], info
                        if status.startswith("等待推理"):
                            assert status.split()[-2] in pill.itemcget("status", "text"), info
                            numbers += 1
                        if working:
                            hits.add(tuple(pill.hits[k] for k in ("keyboard", "stop", "pause")))
                        states += 1
                    if working:
                        assert len(hits) == 1, (percent, mic, hits)
                        stationary += 1
        finally:
            pill.destroy()
    return dict(scales=241, states=states, stationary=stationary, queue_numbers=numbers)


def strip_hits(root, query):
    """Check actual nonactivating, capture-excluded HWND hit regions without input."""
    x, y, w, h = virtual_screen()
    left, top = x+w+300, y+h+300
    width = 1999  # include odd and even offsets for centered layouts
    p = object.__new__(panel.Panel)
    p.strip_area = (left, top, left+width, top+880)
    p.strip_scale, p.strip_bottom = 1, False
    p.dock = tk.StringVar(root, value="center")
    win = p.hud = tk.Toplevel(root)
    win.withdraw()
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    win.attributes("-alpha", .96)
    win.attributes("-transparentcolor", StatusPill.key)
    win.configure(bg=StatusPill.key)
    pill = p.pill = StatusPill(win, p.strip_px, place=p.position_strip)
    states = (
        (True, "", "暂停", False),
        (True, "第 3 步  ·  输入文字", "暂停", True),
        (False, "排队中 · 第 4 位", "取消", False),
        (True, "已自动停止 · 语音服务繁忙", "暂停", False),
        (True, "第 99999999 步  ·  " + "等待画面更新"*12, "暂停", True),
    )
    scales = (100, 125, 150, 175, 200, 225, 250, 300)
    count = controls = gaps = corners = cap_pixels = 0
    dwm = C.WinDLL("dwmapi")
    before = user.GetForegroundWindow()
    try:
        pill.show(*states[0][:3])
        assert panel.show_passive(win, controls=True)
        win.update()
        hwnd = user.GetAncestor(win.winfo_id(), 2)
        assert hwnd and panel.pid(hwnd) == os.getpid()

        def owns(a, b):
            assert a > x+w and b > y+h
            found = user.WindowFromPoint(W.POINT(a, b))
            return bool(found and user.GetAncestor(found, 2) == hwnd)

        for percent in scales:
            p.strip_scale = percent/100
            pill.rescale(p.strip_px)
            gap, outer = p.strip_px(12), p.strip_px(496)
            for dock in ("left", "center", "right"):
                p.dock.set(dock)
                p.position_strip(pill.winfo_reqwidth(), pill.winfo_reqheight())
                for mic, title, hint, working in states:
                    pill.show(mic, title, hint, working=working)
                    win.update()
                    assert dwm.DwmFlush() == 0
                    x0, y0 = win.winfo_rootx(), win.winfo_rooty()
                    a, b = pill.winfo_rootx(), pill.winfo_width()
                    mid = y0+pill.h//2
                    assert win.winfo_width() == outer and y0 == top+gap
                    assert a-left == {"left": gap, "center": (width-b)//2,
                                      "right": width-gap-b}[dock]
                    assert pill.winfo_rooty() == y0 and pill.winfo_height() == pill.h
                    for k, (lo, hi) in pill.hits.items():
                        assert owns(a+(lo+hi)//2, mid), (percent, dock, title, k)
                        controls += 1
                    for q in (x0, x0+outer-1):
                        if q < a or q >= a+b:
                            assert not owns(q, mid), (percent, dock, title, q-x0)
                            gaps += 1
                    for q in (a, a+b-1):
                        assert not owns(q, y0), (percent, dock, title, q-x0)
                        corners += 1
                    # A key-colour fringe is invisible to a bounding-box test.
                    # Probe the actual layered window, including the diagonals.
                    radius = pill.h / 2
                    for dy in range(pill.h):
                        for dx in range(pill.h // 2):
                            inside = (dx + .5 - radius)**2 + (dy + .5 - radius)**2 <= radius**2
                            for col in (dx, b-1-dx):
                                assert owns(a+col, y0+dy) == inside, (percent, dock, title, col, dy)
                                cap_pixels += 1
                    assert user.GetForegroundWindow() != hwnd
                    count += 1
        affinity = W.DWORD()
        assert query(hwnd, C.byref(affinity)) and affinity.value == 0x11
        assert user.GetForegroundWindow() == before
        return dict(scales=len(scales), states=count, controls=controls,
                    padding=gaps, corners=corners, cap_pixels=cap_pixels)
    finally:
        win.destroy()


def native_checks(root):
    """Read back the real Win32 wrapper styles and display affinity off-screen."""
    root.withdraw()
    x, y, w, h = virtual_screen()
    checks = {}
    query = user.GetWindowDisplayAffinity
    query.argtypes = [W.HWND, C.POINTER(W.DWORD)]
    query.restype = W.BOOL
    for name, controls in (("strip", True), ("drawing", False), ("dismiss", True)):
        win = tk.Toplevel(root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-alpha", .96)
        win.attributes("-transparentcolor", StatusPill.key)
        win.geometry(f"+{x+w+300}+{y+h+300}")
        if name == "dismiss":
            close_icon(win, 24, lambda: None)
        elif controls:
            pill = StatusPill(win, int)
            pill.show(True, "执行中", "暂停", working=True)
            pill.pack()
        else:
            tk.Canvas(win, width=200, height=64).pack()
        before = user.GetForegroundWindow()
        try:
            assert panel.show_passive(win, controls=controls)
            win.update()
            hwnd = user.GetAncestor(win.winfo_id(), 2)
            flags = user.GetWindowLongPtrW(hwnd, -20)
            affinity = W.DWORD()
            assert query(hwnd, C.byref(affinity))
            assert affinity.value == 0x11
            assert flags & 0x08080080 == 0x08080080
            assert bool(flags & 0x20) != controls
            assert user.GetForegroundWindow() != hwnd
            assert win.winfo_rootx() > x+w and win.winfo_rooty() > y+h
            if name == "strip":
                checks["offscreen_moves"] = cross_screen(win, pill)
            checks[name] = dict(style=hex(flags), affinity=hex(affinity.value),
                                same_foreground=before == user.GetForegroundWindow())
        finally:
            win.destroy()
    checks["strip_hits"] = strip_hits(root, query)
    return checks


def draft_journey(p):
    """Exercise the real composer with a worker double, including late acknowledgements."""
    win = p.root
    editor = p.editor
    s = p.session
    s.request_fifo = True

    def write(value):
        if not p.keyboard_open:
            p.keyboard_button.invoke()
        p.remove_hint()
        editor.delete("1.0", "end")
        editor.insert("1.0", value)
        win.update()

    def text():
        return editor.get("1.0", "end-1c")

    long = "甲" * (panel.TEAM_TEXT_LIMIT+1)
    write(long)
    p.go.invoke()
    s.say.assert_not_called()
    assert p.status["text"] == "指令过长" and not p.pending_draft and text() == long

    first = "请把会议改到下午三点，先别保存"
    revised = "先别保存，我要改到四点\n请核对时区。"
    write(first)
    p.go.invoke()
    p.go.invoke()
    s.say.assert_called_once_with(first)
    assert p.pending_draft and text() == first
    write(revised)
    p.update("sent", {})
    assert not p.pending_draft and p.keyboard_open and text() == revised
    p.update("model_queue", dict(position=7))
    p.update("model_queue", dict(position=0))
    assert not p.queue_waiting and p.status["text"] == "处理中"

    p.go.invoke()
    assert s.say.call_count == 2 and p.pending_draft
    # A response from a closed connection cannot clear the current draft.
    p.update("sent", dict(_session=object()))
    assert p.pending_draft and text() == revised
    s.suspended.set()
    p.update("suspended", {})
    p.update("heard", dict(text="过期转写", stop_time=0))
    assert not p.pending_draft and text() == revised and p.connection["text"] == "已暂停"
    assert not any("过期转写" in r.text for r in p.activity.rows)
    s.suspended.clear()
    p.update("resumed", {})
    p.go.invoke()
    s.say.assert_called_with(revised)
    p.update("sent", {})
    win.update()
    assert s.say.call_count == 3 and not text() and not p.pending_draft and not p.keyboard_open
    assert win.winfo_height() <= p.available_height
    return dict(requests=s.say.call_count, duplicate=0, stale=0, retained=3)


def demo_journey(p):
    """Drive the demo's own widgets. Advance only its registered Tk callbacks."""
    win = p.root
    pill = p.example
    counters = dict(transitions=0, callbacks=0, cancelled=0)

    def check():
        win.update_idletasks()
        counters["transitions"] += 1
        assert win.winfo_height() <= p.available_height
        assert pill.winfo_reqwidth() <= p.content_width, (
            counters["transitions"], pill.content, pill.winfo_reqwidth(), p.content_width)
        assert pill.winfo_width() == pill.bg.width() and pill.winfo_height() == pill.bg.height()
        for item in pill.find_all():
            if pill.type(item) == "text":
                a, b, c, d = pill.bbox(item)
                assert 0 < a < c < pill.bg.width() and 0 < b < d < pill.bg.height()
        for w in (p.status, p.detail, p.halt, p.go, p.mic, p.keyboard_button):
            if w.winfo_ismapped():
                assert w.winfo_reqwidth() <= w.winfo_width(), (w, w.winfo_width(), w.winfo_reqwidth())
                assert w.winfo_reqheight() <= w.winfo_height(), (w, w.winfo_height(), w.winfo_reqheight())

    def choose(cmd):
        left, right = pill.hits[cmd]
        pos = SimpleNamespace(x=(left+right)//2, y=pill.h//2)
        pill.press(pos)
        pill.release(pos)
        check()

    def step():
        # Keep tests deterministic at all 24 work area / DPI combinations.
        # The callback belongs to Demo.play and has no arguments at Tcl level.
        job = p.pending.pop(0)
        command, kind = win.tk.call("after", "info", job)
        assert kind == "timer" and command.endswith("update")
        win.tk.call("after", "cancel", job)
        win.tk.call(command)
        counters["callbacks"] += 1
        check()

    def interrupt(cmd):
        pending = set(p.pending)
        assert pending
        choose(cmd)
        assert not p.pending and not pending.intersection(win.tk.call("after", "info"))
        counters["cancelled"] += len(pending)

    # A long draft is already visible next to the expanded log.
    assert p.enter(SimpleNamespace(state=1)) is None and not p.pending
    assert p.enter(SimpleNamespace(state=0)) == "break"
    check()
    assert "stop" in pill.hits and not p.keyboard_open
    step()
    assert p.queue_waiting
    choose("keyboard")
    p.remove_hint()
    draft = "暂停后继续编辑，保留中文和 Emoji 🐋"
    p.editor.insert("1.0", draft)
    interrupt("pause")
    assert not p.recording and not p.queue_waiting and p.status["text"] == "已暂停"
    assert p.editor.get("1.0", "end-1c") == draft and "stop" not in pill.hits
    p.mic.invoke()
    check()
    assert p.recording and p.status["text"] == "正在听"
    step()
    assert p.status["text"] == "已识别" and "stop" in pill.hits
    interrupt("stop")
    assert p.recording and p.status["text"] == "已停止"
    choose("mic")
    assert not p.recording and p.editor.get("1.0", "end-1c") == draft
    p.go.invoke()
    check()
    assert p.pending and not p.keyboard_open
    while p.pending:
        step()
    assert p.status["text"] == "完成" and not p.queue_waiting and "stop" not in pill.hits
    p.log_button.invoke()
    assert not p.log_open
    choose("details")
    assert p.log_open and any(r.source == "结果" for r in p.activity.rows)
    p.log_view.clear_button.invoke()
    check()
    assert not p.activity.rows and not p.log_view.last
    return counters


def demo_scenes(p, capture):
    """Operate just the menu of an offscreen Demo. Its annotation is a child canvas."""
    win = p.root
    assert p.menu.index("end") == 2
    assert [p.menu.entrycget(i, "label") for i in range(3)] == ["展开长回答", "移动长批注", "自动停止提示"]
    assert not p.pending
    p.mic.invoke()
    assert p.pending and p.recording
    p.menu.invoke(0)
    assert not p.pending and not p.recording and not p.log_open
    assert p.detail["cursor"] == "hand2" and p.status["text"] == "回答"

    def fit(name):
        capture(name, win)
        assert win.winfo_height() <= p.available_height
        for item in (p.status, p.detail, p.connection, p.log_button, p.settings, p.notice):
            if item.winfo_ismapped():
                assert item.winfo_reqwidth() <= item.winfo_width(), (name, item)
                assert item.winfo_reqheight() <= item.winfo_height(), (name, item)
        assert p.example.winfo_width() == p.example.bg.width() <= p.content_width

    fit("demo-answer")
    p.expand_detail(None)
    assert p.log_open and p.log_view.last
    p.toggle_keyboard()
    p.remove_hint()
    draft = "保留草稿，别发出去 🧩"
    p.editor.insert("1.0", draft)
    p.menu.invoke(1)
    win.update()
    canvas = p.sample
    assert canvas.winfo_toplevel() == win and canvas.winfo_ismapped() and not p.keyboard_open
    assert p.editor.get("1.0", "end-1c") == draft
    w, h = canvas.winfo_width(), canvas.winfo_height()
    assert h == canvas.winfo_reqheight()
    positions = ((0, 0), (w, 0), (0, h), (w, h), (w//2,h//2))
    for x,y in positions:
        p.draw_sample(x,y)
        a,b,c,d = canvas.bbox("note-text")
        left,top,right,bottom = canvas.bbox("note-surface")
        assert 0 < left < a < c < right < w and 0 < top < b < d < bottom < h
        x0,y0,x1,y1 = canvas.bbox("target")
        assert x1 <= left or y1 <= top or x0 >= right or y0 >= bottom, (
            w, h, x, y, canvas.bbox("target"), canvas.bbox("note-surface"))
        if y == 0:
            assert y1 <= top
        elif y == h:
            assert y0 >= bottom
    fit("demo-note")
    p.menu.invoke(2)
    assert p.sample is None and not canvas.winfo_exists()
    assert p.status["text"].startswith("已自动停止")
    fit("demo-guard")
    p.menu.invoke(1)
    p.log_button.invoke()
    assert p.sample is None
    p.menu.invoke(1)
    p.keyboard_button.invoke()
    assert p.sample is None and p.editor.get("1.0","end-1c")==draft
    p.menu.invoke(1)
    p.pause()
    assert p.sample is None and not p.pending and not p.recording
    return dict(scenes=3, sample_positions=len(positions))


def variants(root, scale, away, capture):
    """Stress layouts that have extra rows. Use a synthetic empty service list."""
    limits = {}
    for mode in ("relay", "demo"):
        win = tk.Toplevel(root)
        win.withdraw()
        win.tk.call("tk", "scaling", scale * 96 / 72)
        win.overrideredirect(True)
        win.attributes("-alpha", .005)
        win.attributes("-disabled", True)
        args = SimpleNamespace(server=None, relay="127.0.0.1:9000", hwnd=None, mic=False, task="")
        with patch.object(panel.Panel, "prepare_gateway"), patch.object(panel.Panel, "poll"), \
                patch.object(panel, "preferences", return_value={}), \
                patch.dict(os.environ, {"LIVE_KEY": ""}):
            p = demo.Demo(win) if mode == "demo" else panel.Panel(win, args)
        win.geometry(away)
        assert panel.passive(win)
        win.deiconify()
        root.update()
        p.toggle_keyboard()
        p.remove_hint()
        p.editor.insert("1.0", "测试长指令与工作区滚动 " * 30)
        if mode == "relay":
            p.live_controls(True)
        p.toggle_log()
        p.update("guarded", dict(reason="hold_timeout"))
        root.update()
        assert int(p.editor["height"]) == 4
        assert win.winfo_height() <= p.available_height, (mode, win.winfo_height(), p.available_height)
        assert p.log_view.text.winfo_height() > p.px(32)
        for widget in (p.status, p.detail, p.go, p.mic, p.log_view.clear_button):
            assert widget.winfo_ismapped() and widget.winfo_reqheight() <= widget.winfo_height()
        limits[mode] = dict(height=win.winfo_height(), available=p.available_height,
                            log_height=p.log_view.text.winfo_height())
        capture(mode, win)
        if mode == "demo":
            assert p.example.winfo_reqwidth() <= p.content_width
            limits[mode].update(demo_journey(p))
            limits[mode].update(demo_scenes(p, capture))
            p.cancel_example()
        win.withdraw()

    def passive_dialog(win):
        win.overrideredirect(True)
        win.geometry(away)
        win.attributes("-disabled", True)
        win.attributes("-alpha", .005)
        assert panel.passive(win)
        win.wm_deiconify()

    book = SimpleNamespace(default=None, entries={})
    with patch.object(site_dialog.sites, "Book", return_value=book), \
            patch.object(tk.Toplevel, "deiconify", passive_dialog), \
            patch.object(tk.Toplevel, "grab_set"):
        # Use a mapped, non-interactive parent so that the transient is laid out.
        p.root.deiconify()
        dialog = site_dialog.Services(p)
        info = dict(available=True, online=12, online_limit=16, load_known=True,
                    model_active=4, model_seqs=4, model_waiters=8, device_id="X"*64)
        dialog.run = lambda fn, done: done(info)
        dialog.test()
        root.update()
        label = dialog.notice
        assert label.winfo_ismapped() and label.winfo_reqheight() <= label.winfo_height()
        assert label.winfo_reqwidth() <= label.winfo_width()
        assert dialog.window.winfo_height() <= p.available_height
        limits["service"] = dict(height=dialog.window.winfo_height(), available=p.available_height,
                                 label_height=label.winfo_height())
        capture("service", dialog.window)
        dialog.close()
        p.root.withdraw()
    return limits


def checks(root, scale, out=None):
    errors = []
    root.report_callback_exception = lambda t, e, tb: errors.append(str(e))
    root.withdraw()
    root.tk.call("tk", "scaling", scale * 96 / 72)
    root.overrideredirect(True)
    root.attributes("-alpha", .005)
    root.attributes("-disabled", True)
    args = SimpleNamespace(server="offline", relay="", hwnd=None, mic=False, task="")
    with patch.object(panel.Panel, "prepare_gateway"), patch.object(panel.Panel, "poll"), \
            patch.object(panel, "preferences", return_value={}):
        p = panel.Panel(root, args)
    x, y, w, h = virtual_screen()
    away = f"+{x+w+300}+{y+h+300}"
    root.geometry(away)
    if not panel.passive(root):
        raise RuntimeError("could not make the test window passive")
    root.deiconify()
    root.update()
    result = dict(scale=round(p.scale, 3), dpi=round(p.scale*96), states=[], guards=0, notes=0,
                  strip_states=0, tk=root.tk.call("info", "patchlevel"))

    def capture(name, win=root, *, pill=None):
        root.update()
        if errors:
            raise RuntimeError(errors)
        if out:
            snapshot(win, out / f"{name}.png", pill=pill)
        result["states"].append(name)

    def check_notice():
        root.update()
        assert p.notice.winfo_reqwidth() <= p.content_width, (p.status["text"],
                p.notice.winfo_reqwidth(), p.content_width)
        for widget in (p.status, p.detail):
            if widget.winfo_ismapped():
                assert widget.winfo_reqwidth() <= widget.winfo_width(), widget
                assert widget.winfo_reqheight() <= widget.winfo_height(), widget

    p.set_connection("已暂停", panel.MUTED)
    p.live_controls(True)
    p.line("已暂停")
    p.resize()
    capture("paused")
    p.toggle_keyboard()
    p.remove_hint()
    p.editor.insert("1.0", "打开浏览器，切到刚才的标签页")
    capture("keyboard")
    assert int(p.editor["height"]) == 1
    p.editor.insert("end", "。请把第二行内容复制到新标签页，核对标题和网址后再继续。" * 5)
    capture("long")
    assert int(p.editor["height"]) == 4
    assert not p.editor.dlineinfo("1.0 + 4 display lines")
    p.editor.delete("1.0", "end")
    p.editor.insert("1.0", "打开浏览器")
    root.update()
    assert int(p.editor["height"]) == 1
    p.toggle_keyboard()
    p.session = Mock(over=threading.Event(), cancel=threading.Event(),
                     suspended=threading.Event(), stop_time=0)
    p.collapse_panel = lambda *a: None
    p.update("ready", {})
    ready = p.hud_content()
    assert ready == (False, "共享桌面中", "暂停")
    p.session.suspended.set()
    p.update("suspended", dict(reason="desktop"))
    check_notice()
    assert p.status["text"] == "桌面暂不可用"
    capture("desktop")
    p.session.suspended.clear()
    p.update("resumed", {})
    p.update("mic_opening", {})
    root.update()
    assert p.hud_content()[0] is None and p.starting_mic and not p.recording
    assert p.mic.winfo_ismapped() and p.mic.winfo_reqwidth() <= p.mic.winfo_width()
    p.update("mic", {"enabled": True})
    p.update("words", dict(text="打开"))
    listening = p.hud_content()
    assert listening == (True, "", "暂停")
    p.update("heard", dict(text="打开浏览器", stop_time=0))
    p.update("step", dict(n=1, name="key"))
    p.update("step", dict(n=2, name="type"))
    p.toggle_log()
    capture("working")
    p.update("result", dict(status="done", text="已打开浏览器。"))
    capture("done")
    p.toggle_log()
    for key, (why, detail) in panel.GUARDS.items():
        p.update("guarded", dict(reason=key))
        check_notice()
        result["guards"] += 1
        if key == "hold_timeout":
            capture("guard")
            result["notice"] = dict(required=p.notice.winfo_reqwidth(), available=p.content_width)
    for index, text in enumerate(("你好，世界！" * 100, "A_0123456789abcdef" * 120,
                                  "🖥️ 文件 → 打开\t新标签页\nCafé ⌘" * 30)):
        p.update("result", dict(status="answer", text=text))
        check_notice()
        if not index:
            capture("answer")
    p.toggle_keyboard()
    p.editor.insert("end", "中英文 mixed text " * 40)
    p.update("heard", dict(text="帮我确认标题", stop_time=0))
    p.update("model_queue", dict(position=15))
    capture("queue")
    for widget in (p.mic, p.go, p.halt, p.keyboard_button):
        assert widget.winfo_ismapped() and widget.winfo_reqwidth() <= widget.winfo_width(), widget
    # Exercise actual packing while a long guard and a long draft are both
    # visible. An expanded log should shrink first on a small work area.
    p.toggle_log()
    p.update("guarded", dict(reason="hold_timeout"))
    check_notice()
    capture("expanded")
    result["expanded"] = dict(width=root.winfo_width(), height=root.winfo_height())

    # Simulate two hot ASR bursts. Never put raw content on the strip.
    p.update("mic", dict(enabled=True))
    for i in range(2):
        for _ in range(60):
            p.post("words", text="临时")
        p.post("heard", text=f"替换转写 {i}", stop_time=0)
        with patch.object(root, "after"):
            while not p.messages.empty():
                p.poll()
    assert p.log_view.last == p.activity.rows
    assert sum(row.text.startswith("替换转写") for row in p.activity.rows) == 2
    result["speech_deltas"] = 120
    result["draft"] = draft_journey(p)

    root.withdraw()
    test = tk.Toplevel(root)
    test.withdraw()
    test.overrideredirect(True)
    test.geometry(away)
    test.attributes("-alpha", .96)
    test.attributes("-transparentcolor", StatusPill.key)
    test.configure(bg=StatusPill.key)
    test.attributes("-disabled", True)
    invoked = []
    p.strip_area = (x+w+300, y+h+300, x+w+2500, y+h+1000)
    p.hud = test
    p.pill = pill = StatusPill(test, p.strip_px, {k: lambda name=k: invoked.append(name)
                              for k in ("mic", "keyboard", "pause", "stop", "details")}, p.position_strip)
    if not panel.passive(test, controls=True):
        raise RuntimeError("the strip could not be made passive")
    native_width = None
    for name, recording, status, hint, working in (
        ("listening", *listening, False),
        ("opening", None, "执行中", "暂停", True),
        ("ready", *ready, False),
        ("speech", True, "已识别", "暂停", True),
        ("step", True, "第 3 步  ·  输入文字", "暂停", True),
        ("queued", False, "排队中 · 第 4 位", "取消", False),
        ("busy", True, "等待推理 · 第 15 位", "暂停", True),
        ("stopped", True, "已自动停止 · 语音服务繁忙", "暂停", False),
        ("extreme", True, "第 99999999 步  ·  " + "等待画面更新"*12, "暂停", True),
    ):
        pill.show(recording, status, hint, working=working)
        pill.level(.68)
        if native_width is None:
            test.deiconify()
            root.update()
            native_width = test.winfo_width()
        root.update()
        assert test.winfo_width() == native_width >= pill.winfo_width() == pill.bg.width()
        assert 0 <= pill.winfo_x() <= native_width-pill.winfo_width()
        assert test.winfo_height() == pill.winfo_height() == pill.bg.height()
        for item in pill.find_all():
            if pill.type(item) == "text":
                a, b, c, d = pill.bbox(item)
                assert 0 < a < c < pill.bg.width() and 0 < b < d < pill.bg.height()
        for command, (a, b) in pill.hits.items():
            event = SimpleNamespace(x=(a+b)//2, y=pill.h//2)
            pill.press(event)
            pill.release(event)
            assert invoked.pop() == command
        assert ("stop" in pill.hits) == working
        if hint == "取消":
            assert set(pill.hits) == {"pause"}
        result["strip_states"] += 1
        capture("strip-" + name, test, pill=pill)
    pill.destroy()
    p.hud = None
    test.attributes("-transparentcolor", "")
    test.attributes("-alpha", .005)
    test.geometry("")  # let the annotation canvas determine its own size
    test.geometry(away)
    w, h = p.px(520), p.px(300)
    canvas = tk.Canvas(test, width=w, height=h, bd=0, highlightthickness=0, bg="#E4EAF3")
    canvas.pack()
    for location in ((0, 0), (w-1, 0), (0, h-1), (w-1, h-1), (w//2, h//2)):
        for message in ("将这里的数字改成 2027，然后点右上角的「保存」。", "按下 Enter。\n" * 120,
                        "https://example.invalid/" + "a"*3000, "📄 报告 №4  ·  café " * 3):
            canvas.delete("all")
            surface, text = note(canvas, location, (0, 0, w, h), message, p.px)
            a, b, c, d = canvas.bbox(surface)
            u, v, r, s = canvas.bbox(text)
            assert 0 <= a < u < r < c <= w and 0 <= b < v < s < d <= h
            assert not (a <= location[0] <= c and b <= location[1] <= d)
            result["notes"] += 1
            if message.startswith("将"):
                assert "「保存」。" in canvas.itemcget(text, "text")
                if location == (w-1, h-1):
                    capture("annotation", test)
    test.destroy()
    result["variants"] = variants(root, scale, away, capture)
    if errors:
        raise RuntimeError(errors)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--snapshots", action="store_true")
    parser.add_argument("--native", action="store_true",
                        help="also require real Win32 styles and exclusion from capture")
    parser.add_argument("--dense", action="store_true", help="exercise 60..300% strips and mixed text")
    parser.add_argument("--work-area", type=int, nargs=2, metavar=("WIDTH", "HEIGHT"),
                        help="override the work area for synthetic high-DPI testing")
    parser.add_argument("--scales", type=int, nargs="+", default=[100, 125, 150, 175, 200])
    args = parser.parse_args()
    if not __debug__:
        parser.error("UI checks need Python assertions enabled")
    if sys.platform != "win32" or any(not 75 <= s <= 300 for s in args.scales):
        parser.error("Requires Windows. Choose a scaling percentage from 75 through 300.")
    if args.work_area and (args.work_area[0] < 640 or args.work_area[1] < 480):
        parser.error("Test work area must be at least 640 by 480.")
    args.out.mkdir(parents=True, exist_ok=False)
    enable_dpi()
    before = user.GetForegroundWindow()
    results = []
    native = {}
    if args.native or args.dense:
        root = tk.Tk()
        try:
            if args.native:
                native = native_checks(root)
            if args.dense:
                native["strip_rounding"] = dense_strip(root)
                native["text"] = dense_text(root)
        finally:
            root.destroy()
    for scale in args.scales:
        root = tk.Tk()
        out = args.out / str(scale) if args.snapshots else None
        if out:
            out.mkdir()
        try:
            area = (patch.object(panel, "work_area", return_value=(0, 0, *args.work_area))
                    if args.work_area else nullcontext())
            with area, patch.object(panel, "exempt", return_value=True):
                result = checks(root, scale/100, out)
            result["requested"] = scale
            results.append(result)
        finally:
            for job in root.tk.call("after", "info"):
                # A child Toplevel may own the Tcl command. Its destroy()
                # deletes it, including if an assertion preempted the tour.
                root.tk.call("after", "cancel", job)
            root.destroy()
    report = dict(mode="Windows Tk synthetic offscreen", work_area_override=args.work_area,
                  results=results, native=native,
                  same_foreground=before == user.GetForegroundWindow())
    (args.out / "report.json").write_text(json.dumps(report, indent=2)+"\n", "utf8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
