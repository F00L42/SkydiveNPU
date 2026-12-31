"""Windows layout, compact commands, preview isolation and target revalidation."""
import os
import queue
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="requires Windows Tk")
if sys.platform == "win32":
    import tkinter as tk
    from client import demo, desktop, overlay, panel
    from client.overlay import note, note_bounds
    from client.strip import StatusPill, shortened


@pytest.fixture(scope="module")
def interpreter():
    try:
        window = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"No Windows Tk available: {error}")
    window.withdraw()
    yield window
    window.destroy()


@pytest.fixture
def root(interpreter, monkeypatch):
    window = interpreter
    window.tk.call("tk", "scaling", 2)
    monkeypatch.setattr(panel, "exempt", lambda _: True)
    monkeypatch.setattr(panel, "preferences", lambda: {})
    monkeypatch.setattr(panel.Panel, "prepare_gateway", Mock())
    monkeypatch.setattr(panel.Panel, "poll", Mock())
    monkeypatch.setattr(panel.Panel, "restore", Mock())
    errors = []
    window.report_callback_exception = lambda t, e, tb: errors.append(e)
    try:
        yield window
        assert not errors
    finally:
        for job in window.tk.call("after", "info"):
            window.after_cancel(job)
        for child in window.winfo_children():
            child.destroy()


@pytest.mark.parametrize("scale", [1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 3])
def test_padded_bounds_and_ellipses(root, scale, monkeypatch):
    monkeypatch.setattr(panel, "work_area", lambda _: (0, 0, 3840, 2100))
    root.tk.call("tk", "scaling", scale * 96 / 72)
    p = panel.Panel(root, SimpleNamespace(server="test", relay="", hwnd=None, mic=False, task=""))
    for why, detail in panel.GUARDS.values():
        p.status_text(f"已自动停止 · {why}", detail, panel.DANGER)
        assert p.notice.winfo_reqwidth() <= p.content_width
        assert p.detail.cget("text") == detail
    p.status_text("回答", "语音" * 2000)
    assert p.notice.winfo_reqwidth() <= p.content_width
    assert p.detail.winfo_reqheight() <= p.px(92)
    assert "展开实时日志" in p.detail.cget("text")
    canvas = tk.Canvas(root)
    box = (12, 20, 610, 368)
    for msg in ("打个招呼吧", "💡 请在这里\n选择保存。\t" * 60, "abc" * 1600):
        for xy in ((12, 20), (609, 367), (609, 20), (12, 367), (300, 195)):
            canvas.delete("all")
            surface, text = note(canvas, xy, box, msg, p.px)
            a, b, c, d = canvas.bbox(surface)
            x, y, u, v = canvas.bbox(text)
            assert box[0] <= a < x < u < c <= box[2]
            assert box[1] <= b < y < v < d <= box[3]
            assert not (a <= xy[0] <= c and b <= xy[1] <= d)
    assert note(canvas, (0, 1), (0, 0, 6, 6), "小", p.px) is None
    assert note(canvas, (0, 1), box, "\n", p.px) is None
    _, label = note(canvas, (0, 0), (0, 0, p.px(520), p.px(300)),
                    "将这里的数字改成 2027，然后点右上角的「保存」。", p.px)
    assert "「保存」。" in canvas.itemcget(label, "text")


def test_notes_never_span_monitor_gaps():
    view = SimpleNamespace(box=(-1920, -80, 3840, 1160))
    assert note_bounds(view, (-1920, -80, 0, 960)) == (0, 0, 1920, 1040)
    assert note_bounds(view, (0, 0, 1920, 1040)) == (1920, 80, 3840, 1120)


@pytest.mark.parametrize("area", [(374, 224), (590, 112), (207, 361)])
def test_central_note_reflows_away_from_point(root, area):
    w, h = area
    x, y = w // 2, h // 2
    canvas = tk.Canvas(root)
    surface, text = note(canvas, (x, y), (0, 0, w, h), "请检查这个文件的路径。🙂" * 200, int)
    a, b, c, d = canvas.bbox(surface)
    l, t, r, s = canvas.bbox(text)
    assert 0 <= a < l < r < c <= w and 0 <= b < t < s < d <= h
    assert c < x or d < y or x < a or y < b
    assert canvas.itemcget(text, "text").endswith("…")


def test_strip_never_dispatches_a_different_control_on_reflow(root):
    calls = []
    strip = StatusPill(root, int, {key: lambda key=key: calls.append(key)
                                  for key in ["mic", "keyboard", "pause", "stop", "details"]})
    strip.show(True, "等待推理 · 第 15 位", "暂停", working=True)
    for key, (a, b) in strip.hits.items():
        e = SimpleNamespace(x=(a + b)//2, y=22)
        strip.press(e)
        strip.release(e)
        assert calls.pop() == key
    a, b = strip.hits["stop"]
    e = SimpleNamespace(x=(a+b)//2, y=22)
    strip.press(e)
    strip.show(False, "排队中", "取消")
    strip.release(e)
    assert not calls and set(strip.hits) == {"pause"}
    assert shortened("中文", 1, len) == "…"
    assert shortened("中文", 0, len) == ""
    assert shortened("中文", 2, len) == "中文"


def test_dragging_the_strip_never_opens_a_control(root):
    drag, command = Mock(), Mock()
    pill = StatusPill(root, int, {"mic": command}, drag=drag)
    pill.show(True, "执行中", "暂停", working=True)
    a, b = pill.hits["mic"]
    event = SimpleNamespace(x=(a+b)//2, y=22, x_root=512, y_root=64)
    pill.press(event)
    event.x_root = 514
    pill.slide(event)
    drag.assert_not_called()
    event.x_root = 800
    pill.slide(event)
    drag.assert_called_once_with(800, 64, False)
    pill.release(event)
    drag.assert_called_with(800, 64, True)
    command.assert_not_called()
    pill.press(event)
    pill.release(event)
    command.assert_called_once_with()


def test_strip_position_and_pace_preferences_are_scoped(root, tmp_path, monkeypatch):
    import json
    monkeypatch.delenv("SKYDIVE_SETTLE_MS", raising=False)
    path = tmp_path / "panel-settings.json"
    monkeypatch.setattr(panel, "PREFS", path)
    monkeypatch.setattr(panel, "work_area", lambda *_: (0, 0, 1920, 1080))
    p = panel.Panel(root, SimpleNamespace(server="test", relay="", hwnd=None, mic=False, task=""))
    p.session = Mock(over=threading.Event())
    p.hud = Mock()
    p.pill = Mock()
    p.pill.winfo_reqwidth.return_value = 370
    p.pill.winfo_reqheight.return_value = 65
    p.pace.set("fast")
    p.change_pace()
    p.session.pace.assert_called_once_with("fast")
    p.drag_strip(50, 10, True)
    x = p.px(12)
    outer = p.strip_px(496)
    p.hud.geometry.assert_called_with(f"{outer}x65+{x}+{x}")
    p.pill.place.assert_called_with(x=0, y=0, width=370, height=65)
    p.drag_strip(1800, 10, True)
    p.hud.geometry.assert_called_with(f"{outer}x65+{1920-outer-x}+{x}")
    p.pill.place.assert_called_with(x=outer-370, y=0, width=370, height=65)
    p.activity.push("heard", text="private")
    p.save_settings()
    assert json.loads(path.read_text()) == dict(collapse=True, dock="right", pace="fast")


def test_demo_never_connects_captures_or_injects(root, monkeypatch):
    for name in ("Desk", "Session", "Escape"):
        monkeypatch.setattr(panel, name, Mock(side_effect=AssertionError(name)))
    d = demo.Demo(root)
    d.mic.invoke()
    assert d.recording and d.status["text"] == "正在听"
    d.mic.invoke()
    assert not d.recording and not d.pending
    d.toggle_keyboard()
    d.remove_hint()
    d.editor.insert("1.0", "不要保存这段话")
    d.go.invoke()
    assert d.pending and d.status["text"] == "执行中"
    # Advance just the demonstration timers, without waiting or mapping a UI.
    for job in list(d.pending):
        command = root.tk.call("after", "info", job)[0]
        root.tk.call(command)
        assert d.example.winfo_reqwidth() <= d.content_width
    assert d.status["text"] == "完成" and "不要保存" not in repr(d.activity.rows)
    d.pause()
    assert not d.pending and d.status["text"] == "已暂停"
    assert not panel.Desk.called and not panel.Session.called and not panel.Escape.called


def test_hidden_editor_hint_never_becomes_sendable(root):
    d = demo.Demo(root)
    d.toggle_keyboard()
    assert not d.editor.get("1.0", "end-1c")
    d.remove_hint()
    d.editor.insert("1.0", "保留上一版")
    d.editor.edit_separator()
    d.editor.delete("1.0", "end")
    d.hint()
    d.remove_hint()
    d.editor.edit_undo()
    assert d.editor.get("1.0", "end-1c") == "保留上一版"


@pytest.mark.parametrize("moved,target,success", [(False, 2, False), (True, 1, False), (True, 2, True)])
def test_only_move_an_obstructing_strip_and_revalidate(moved, target, success, monkeypatch):
    api = Mock()
    api.WindowFromPoint.side_effect = [1, target]
    api.GetAncestor.return_value = 10
    api.MonitorFromPoint.return_value = 11
    monkeypatch.setattr(desktop, "user", api)
    monkeypatch.setattr(desktop, "pid", lambda h: os.getpid() if h == 1 else 44)
    desk = object.__new__(desktop.Desk)
    desk.hwnd = None
    desk.make_room = Mock(return_value=moved)
    desk.check = Mock()
    view = desktop.View((0, 0, 128, 128), (128, 128), 123)
    if success:
        desk.target(view, (64, 64))
    else:
        with pytest.raises(desktop.Blocked):
            desk.target(view, (64, 64))
    desk.make_room.assert_called_once_with(10)
    assert desk.check.called is moved


def test_control_refresh_is_bounded_during_stream_burst(monkeypatch):
    p = object.__new__(panel.Panel)
    p.messages = queue.SimpleQueue()
    p.activity = panel.Activity()
    p.root, p.status, p.hud, p.pill, p.halt, p.log_view = [Mock() for _ in range(6)]
    p.root.state.return_value = "withdrawn"
    p.transcript = p.feedback = ""
    p.log_open = p.recording = True
    p.drawing = None
    p.session = SimpleNamespace(mic=None, suspended=threading.Event(), stop_time=0)
    p.standby = None
    p.closing = p.connecting = False
    p.show_notice = Mock()
    monkeypatch.setattr(panel.time, "perf_counter", lambda: 10)
    for _ in range(100):
        p.post("words", text="字")
    p.poll()
    p.log_view.render.assert_called_once()
    assert p.log_view.render.call_args.args[0][0].text == "字" * 100
    p.pill.show.assert_called_once_with(True, "", "暂停", working=True)
    p.show_notice.assert_not_called()
    p.hud = None
    p.flush()
    p.show_notice.assert_called_once()


@pytest.mark.parametrize("scale", [1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 3])
def test_working_strip_does_not_move_stop_or_keyboard_on_common_updates(root, scale):
    pill = StatusPill(root, lambda n: max(1, round(n * scale)))
    positions = []
    for label in ("已识别", "等待推理 · 第 15 位", "等待推理 · 第 1 位", "处理中", "第 1 步  ·  单击",
                  "第 3 步  ·  输入文字", ""):
        pill.show(True, label, "暂停", working=True)
        positions.append((pill.hits["keyboard"], pill.hits["stop"], pill.hits["pause"], str(pill.bg)))
    assert len(set(positions)) == 1
    assert pill.bbox("status")[2] < pill.hits["keyboard"][0]
    pill.destroy()


@pytest.mark.parametrize("percent", [75, 100, 125, 133, 150, 175, 200, 225, 250, 300])
def test_floating_strip_has_exact_round_caps_without_dark_fringes(root, percent):
    from PIL import ImageColor, ImageTk

    pill = StatusPill(root, lambda n: max(1, round(n * percent / 100)))
    key = ImageColor.getrgb(pill.key)
    for status, hint, working in (("", "暂停", False), ("执行中", "暂停", True), ("排队中", "取消", False)):
        pill.show(True, status, hint, working=working)
        image = ImageTk.getimage(pill.bg).convert("RGB")
        w, h = image.size
        radius = h / 2
        for y in range(h):
            for x in range(h // 2):
                outside = (x + .5 - radius)**2 + (y + .5 - radius)**2 > radius**2
                for side in (x, w - x - 1):
                    pixel = image.getpixel((side, y))
                    assert (pixel == key) == outside, (w, h, side, y, pixel)
                    if not outside:
                        # No remnants of a near-black key inside the border either.
                        assert min(pixel) >= 25, (w, h, side, y, pixel)


def test_demo_strip_still_blends_into_its_light_background(root):
    from PIL import ImageTk

    pill = StatusPill(root, int, backdrop="#FFFFFF")
    pill.show(True, "", "暂停")
    image = ImageTk.getimage(pill.bg).convert("RGB")
    assert image.getpixel((0, 0)) == (255, 255, 255)
    assert any(100 < image.getpixel((x, 0))[0] < 240 for x in range(pill.h // 2))


def test_demo_never_implies_the_real_display_is_shared(root):
    d = demo.Demo(root)
    d.status_text("")
    assert d.hud_content() == (False, "离线演示", "暂停")
    assert "共享" not in d.example.itemcget("status", "text")


@pytest.mark.parametrize("x,y", [(0, 0), (75, 30), (0, 160), (278, 160), (299, 0)])
def test_close_icon_is_inside_clipped_work_area_away_from_cursor(x, y):
    area = (0, 0, 300, 160)
    side = 32
    box = (x-45, y-45, x+45, y+45)
    a, b = overlay.dismiss_origin(box, area, (x, y), side)
    assert 0 <= a <= 300-side and 0 <= b <= 160-side
    assert not (a <= x <= a+side and b <= y <= b+side)
    assert overlay.dismiss_origin(box, (0, 0, 7, 30), (x, y), side) is None


@pytest.mark.parametrize("allow", [True, False])
def test_annotation_hover_only_dismisses_topmost_idle_item(root, monkeypatch, allow):
    # Windows, time and all pointer/monitor data here are synthetic.
    api = Mock()
    api.GetAncestor.return_value = 123
    api.SetWindowPos.return_value = True
    monkeypatch.setattr(overlay, "user", api)
    monkeypatch.setattr(overlay, "virtual_screen", lambda: (-800, 0, 1600, 800))
    monkeypatch.setattr(overlay, "work_area", lambda *_: (-800, 0, 0, 800))
    monkeypatch.setattr(overlay.time, "monotonic", lambda: clock[0])
    clock = [1.]
    cursor = [-720, 82]
    def locate(p):
        p._obj.x, p._obj.y = cursor
        return True
    api.GetCursorPos.side_effect = locate
    clear = Mock()
    show = Mock(side_effect=lambda win, controls=False: not controls or allow)
    d = overlay.Drawings(root, SimpleNamespace(box=(-800, 0, 600, 400)), show)
    d.add("mark", [(55, 50), (205, 98)], "", int, clear)
    d.add("note", [(45, 50)], "长文本测试", int, clear)
    mark, key = d.items
    assert key == "note"
    d.hover(int, clear, False)
    api.GetCursorPos.assert_not_called()
    d.hover(int, clear, True)
    assert d.hovering == "note" and not d.dismiss
    clock[0] += .2
    d.hover(int, clear, True)
    if allow:
        assert d.dismiss and len(d.items) == 2
        assert api.SetWindowPos.call_args.args[2] < 0
        # Use the closure supplied to our local Tk control, no OS clicks.
        d.hover(int, clear, False)
        assert not d.dismiss and len(d.items) == 2
        close = Mock()
        monkeypatch.setattr(overlay, "close_icon", close)
        d.hover(int, clear, True)
        clock[0] += .3
        d.hover(int, clear, True)
        close.call_args.args[2]()
        assert list(d.items) == [mark] and not d.dismiss
        clear.assert_not_called()
        cursor[:] = [-754, 75]
        d.hover(int, clear, True)
        clock[0] += .3
        d.hover(int, clear, True)
        assert d.hovering == mark and d.dismiss
        cursor[:] = [-266, 220]
        d.hover(int, clear, True)
        assert not d.dismiss and not d.hovering
        cursor[:] = [-754, 75]
        d.hover(int, clear, True)
        clock[0] += .3
        d.hover(int, clear, True)
        expire = root.tk.call("after", "info", d.items[mark][1])[0]
        root.tk.call(expire)
        assert not d.items and not d.dismiss
        clear.assert_called_once()
    else:
        assert not d.dismiss and d.blocked and len(d.items) == 2
        d.hover(int, clear, True)
        assert show.call_count == 2
    d.destroy()


@pytest.mark.parametrize("message,width,expected", [
    ("请先核对，然后再继续。", 4, "请先核\n对，然后\n再继续。"),
    ("填写《任务单》", 3, "填写\n《任务\n单》"),
    ("打开 Excel 表格", 6, "打开\nExcel\n表格"),
    ("abcdefgh123", 4, "abcd\nefgh\n123"),
    ("第一行\n\n第二行", 6, "第一行\n\n第二行"),
    ("请点右上角的「保存」。", 8, "请点右上角的\n「保存」。"),
    ("请点右上角的「保存」。", 10, "请点右上角的\n「保存」。"),
    ("选择“继续”！", 6, "选择\n“继续”！"),
    ("请检查 Cafe\u0301。", 8, "请检查\nCafe\u0301。"),
    ("请检查 Café。", 7, "请检查\nCafé。"),
])
def test_note_line_break_preferences(message, width, expected):
    assert overlay.wrap_message(message, width, 12, len) == (expected, False)
    assert len(overlay.wrap_message(message, width, 1, len)[0]) <= width




def test_history_rollover_preserves_equal_rows_and_edits_partial_in_place(root):
    from client.activity import Activity

    view = panel.LogView(root, int, lambda: None)
    feed = Activity()

    def check():
        view.render(feed.rows)
        text = view.text.get("1.0", "end-1c")
        assert text == ("\n".join(f"{r.time}\t{r.source}\t{r.text}{'…' if r.pending else ''}"
                                  for r in feed.rows) or "暂无记录")
        assert view.text.cget("state") == "disabled"

    check()
    for i in range(98):
        feed.push("line", source="系统", text=f"消息 {i//10}")
    feed.push("words", text="请开")
    check()
    for j in range(3):
        feed.push("step", name="click", n=j)
        check()
    feed.push("words", text="灯")
    check()
    feed.push("heard", text="请开灯")
    check()
    for j in range(120):
        feed.push("step", name="click", n=j)
    check()
    feed.push("words", text="未说完")
    feed.push("step", name="type", n=8)
    check()
    feed.push("stopped")
    check()
    feed.clear()
    check()


def test_long_history_folds_one_at_a_time_and_clear_releases_every_row(root):
    from client.activity import Activity

    feed = Activity()
    view = panel.LogView(root, int, lambda: None)
    for val in ["甲", "乙", "丙"]:
        feed.push("result", status="answer", text=val*4000)
    view.render(feed.rows)
    t = view.text
    assert t.get("1.0", "end").count("展开") == 3
    view.reveal(1)
    assert "甲"*4000 in t.get("1.0", "1.end")
    view.reveal(3)
    assert "丙"*4000 in t.get("3.0", "3.end") and "展开" in t.get("1.0", "1.end")
    view.reveal(3, toggle=True)
    assert view.open_row is None and "展开" in t.get("3.0", "3.end")
    view.reveal(2)
    for n in range(100):
        feed.push("step", name="key", n=n)
    view.render(feed.rows)
    assert view.open_row is None and "乙" not in t.get("1.0", "end")
    view.render([])
    assert t.get("1.0", "end-1c") == "暂无记录" and not view.last


def test_long_reply_shortcut_reveals_result_even_after_another_status(root):
    p = panel.Panel(root, SimpleNamespace(server="test", relay="", hwnd=None, mic=False, task=""))
    p.update("result", dict(status="answer", text="长回答"*490))
    p.line("麦克风关闭")
    assert not p.log_open and p.detail.cget("cursor") == "hand2"
    p.expand_detail(None)
    assert p.log_open and p.log_view.open_row.text == "长回答"*490
    assert "长回答"*490 in p.log_view.text.get("1.0", "end")
    p.clear_log()
    assert not p.log_view.open_row




def test_callback_error_disarms_client_before_native_warning(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock, call

    root, api = Mock(), Mock()
    instance = object.__new__(panel.Panel)
    instance.autostart, instance.closing = True, False
    instance.root, instance.session, instance.standby = root, Mock(), Mock()
    instance.thread = Mock()
    builder = Mock(return_value=instance, title="测试助手")
    monkeypatch.setattr(panel, "Panel", builder)
    monkeypatch.setattr(panel.tk, "Tk", Mock(return_value=root))
    monkeypatch.setattr(panel, "Escape", lambda pause, *, wake=None: nullcontext())
    monkeypatch.setattr(panel, "user", api)
    calls = Mock()
    for w, name in ((instance.session, "session"), (instance.standby, "standby"),
                    (instance.thread, "worker"), (api, "win")):
        calls.attach_mock(w, name)
    root.mainloop.side_effect = lambda: root.report_callback_exception(
        ValueError, ValueError("私密内容"), None)
    assert panel.show(None) == 1
    assert instance.closing and not instance.autostart
    assert calls.mock_calls[:4] == [
        call.session.close(), call.standby.close(), call.worker.is_alive(),
        call.worker.join(timeout=5)]
    assert "私密内容" not in repr(calls.mock_calls)
    root.quit.assert_called_once()
    root.destroy.assert_called_once()
    api.MessageBoxW.assert_called_once()


@pytest.mark.parametrize("busy,message", [(True, "在线人数已满"), (False, "排队已满")])
def test_early_rejection_does_not_confuse_online_and_v3_queue_limits(root, busy, message):
    p = panel.Panel(root, SimpleNamespace(server="test", relay="", hwnd=None, mic=False, task=""))
    p.session = SimpleNamespace(online_full=busy)
    p.update("closed", dict(status="full"))
    assert message in p.status["text"] and message in p.activity.rows[-1].text
    assert not p.session and not p.recording




def test_drag_to_monitor_above_then_hot_unplug_without_persisting_position(root, monkeypatch, tmp_path):
    import json

    main, upper = (0, 0, 1920, 1080), (-800, -700, 0, -100)
    path = tmp_path/"settings.json"
    monkeypatch.setattr(panel, "PREFS", path)
    monkeypatch.setattr(panel, "work_area", lambda _, x=0, y=0: upper if y < 0 else main)
    p = panel.Panel(root, SimpleNamespace(server="test", relay="", hwnd=None, mic=False, task=""))
    p.hud = Mock()
    p.hud.winfo_screenwidth.return_value = 1920
    p.hud.winfo_screenheight.return_value = 1080
    p.pill = StatusPill(root, p.strip_px, place=p.position_strip, drag=p.drag_strip)
    p.strip_area = main
    p.pill.show(True, "第 3 步  ·  点击", "暂停", working=True)
    e = SimpleNamespace(x=30, y=30, x_root=-400, y_root=10)
    p.pill.press(e)
    e.y_root = -300
    p.pill.slide(e)
    assert p.strip_area == upper and p.pill.dragging
    p.pill.release(e)
    assert not p.pill.dragging and not p.pill.pressed
    assert p.dock.get() == "center" and p.current_area() == upper
    assert json.loads(path.read_text()) == {"collapse": True}
    p.fit_strip(upper, dpi=288)
    root.update_idletasks()
    assert p.pill.bg.width() + 2*p.strip_px(12) <= 800
    assert p.pill.bg.width() == p.pill.winfo_reqwidth()
    assert "stop" in p.pill.hits and "-" in p.hud.geometry.call_args.args[0]
    monkeypatch.setattr(panel, "work_area", lambda *_: main)
    p.fit_strip(p.current_area(), dpi=96)
    assert p.strip_area == main and p.strip_px(100) == 100
    assert "-" not in p.hud.geometry.call_args.args[0]
    assert p.pill.content == (True, "第 3 步  ·  点击", "暂停", True)


@pytest.mark.parametrize("percent", [100, 125, 150, 175, 200, 225, 250, 300])
def test_embedded_demo_fits_real_text_and_stop_after_scaling_down(root, monkeypatch, percent):
    monkeypatch.setattr(panel, "work_area", lambda *_: (0, 0, 640, 480))
    root.tk.call("tk", "scaling", percent/100 * 96 / 72)
    d = demo.Demo(root)
    pill = d.example
    for mic in (False, True):
        positions = []
        for title in ("已识别", "等待推理 · 第 15 位", "处理中", "第 3 步  ·  输入文字"):
            pill.show(mic, title, "暂停", working=True)
            assert pill.winfo_reqwidth() <= d.content_width
            assert pill.winfo_reqwidth() == pill.bg.width()
            assert pill.itemcget("status", "text") == title
            positions.append((pill.hits["stop"], pill.hits["keyboard"]))
        assert len(set(positions)) == 1
        pill.show(mic, "第 99999 步  ·  " + "超长指令" * 20, "暂停", working=True)
        assert pill.itemcget("status", "text").endswith("…")
        assert pill.winfo_reqwidth() <= d.content_width
        for item in pill.find_all():
            if pill.type(item) == "text":
                a, b, c, e = pill.bbox(item)
                assert 0 < a < c < pill.bg.width() and 0 < b < e < pill.bg.height()


@pytest.mark.parametrize("reason", ["ready", "stop", "close", "takeover", "timeout", "wrong-strip"])
def test_obstructed_gesture_expires_and_never_moves_late(monkeypatch, reason):
    from client import escape, pacing

    monkeypatch.setattr(escape, "_last_input", float("-inf"))
    monkeypatch.setattr(panel, "user", SimpleNamespace(GetAncestor=lambda *_: 986))
    current = SimpleNamespace(armed_at=1., cancel=pacing.Interrupt(), over=threading.Event())
    p = object.__new__(panel.Panel)
    p.session = current
    p.hud, p.pill, p.position_strip = Mock(), Mock(), Mock()
    p.pending_services = p.closing = p.strip_bottom = False
    deferred = []

    def post(kind, **d):
        if reason in ("ready", "wrong-strip"):
            p.update(kind, d)
            return
        deferred.append((kind, d))
        if reason == "stop":
            current.cancel.set()
        if reason == "close":
            current.over.set()
            current.cancel.set()
        if reason == "takeover":
            escape._mark_input(current.cancel.wake)

    p.post = post
    if reason in ("stop", "close", "takeover"):
        with pytest.raises(desktop.Takeover if reason == "takeover" else desktop.Interrupted):
            p.make_room(986)
    else:
        assert p.make_room(999 if reason == "wrong-strip" else 986) == (reason == "ready")
    assert current.cancel._waiting is None
    for kind, d in deferred:
        assert d["ready"].is_set() and not d["moved"].is_set()
        current.cancel.clear()
        current.over.clear()
        current.armed_at = float("inf")
        p.update(kind, d)
    assert p.strip_bottom is (reason == "ready")
    assert p.position_strip.call_count == int(reason == "ready")



@pytest.mark.parametrize("area,x,y", [
    ((-1920, 32, 0, 1040), -490, 802),
    ((-2560, -1440, 0, -42), -2150, -700),
    ((1600, -120, 2900, 800), 2170, 300),
    ((0, 0, 640, 480), 520, 395),
])
def test_service_dialog_starts_on_parent_display(root, monkeypatch, area, x, y):
    from client import site_dialog

    parent = Mock()
    parent.winfo_rootx.return_value = x
    parent.winfo_rooty.return_value = y
    parent.winfo_width.return_value = 200
    parent.winfo_height.return_value = 120
    nearest = Mock(return_value=area)
    monkeypatch.setattr(site_dialog, "work_area", nearest)
    geometry = site_dialog.dialog_origin(parent, 385, 318, int)
    nearest.assert_called_once_with(parent, x+100, y+60)
    # Read the actual Tk parser's result while keeping the window withdrawn.
    probe = tk.Toplevel(root)
    probe.withdraw()
    probe.geometry("385x318"+geometry)
    probe.update_idletasks()
    sx, sy = map(int, probe.geometry().split("+")[1:])
    assert area[0] <= sx <= area[2]-401 and area[1] <= sy <= area[3]-366
    probe.destroy()


def test_service_growth_rechecks_native_size_only_once_and_never_activates(monkeypatch):
    from client import site_dialog

    p = object.__new__(panel.Panel)
    s = object.__new__(site_dialog.Services)
    s.panel, s.window, s.size = p, Mock(), None
    s.window.state.return_value = "normal"
    s.window.overrideredirect.return_value = False
    s.window.winfo_ismapped.return_value = True
    api = Mock()
    api.GetAncestor.return_value = 713

    def rect(_, ref):
        rect = ref._obj
        rect.left, rect.top, rect.right, rect.bottom = -500, -440, -30, 12
        return True

    api.GetWindowRect.side_effect = rect
    monkeypatch.setattr(panel, "user", api)
    monkeypatch.setattr(panel, "work_area", lambda *_: (-1920, -1080, 0, -20))
    for origin, height in [(Mock(), 430), (s.window, 430), (s.window, 430), (s.window, 452)]:
        s._resized(SimpleNamespace(widget=origin, width=470, height=height))
    assert s.window.after_idle.call_count == 2
    func, window = s.window.after_idle.call_args.args
    func(window)
    assert api.SetWindowPos.call_args.args[2:4] == (-500, -472)
    assert api.SetWindowPos.call_args.args[-1] & 0x10
    api.SetForegroundWindow.assert_not_called()
