"""Desktop speed and demo settings. Use withdrawn Tk windows only."""
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows application")
if sys.platform == "win32":
    import tkinter as tk
    from client import demo, panel


@pytest.fixture(scope="module")
def interpreter():
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def ui(interpreter,tmp_path,monkeypatch):
    root = tk.Toplevel(interpreter)
    root.withdraw()
    errors = []
    interpreter.report_callback_exception = lambda t,e,tb:errors.append(e)
    for name in ("Session","Desk","Escape"):
        monkeypatch.setattr(panel,name,Mock(side_effect=AssertionError("offline only")))
    monkeypatch.setattr(panel,"PREFS",tmp_path/"prefs.json")
    monkeypatch.setattr(panel,"exempt",lambda _:True)
    for name in ("prepare_gateway","poll","restore"):
        monkeypatch.setattr(panel.Panel,name,Mock())
    try:
        yield root
        assert not errors and not panel.Desk.called and not panel.Session.called and not panel.Escape.called
    finally:
        for job in root.tk.call("after","info"):
            root.tk.call("after","cancel",job)
        root.destroy()


def menu(p):
    return {p.menu.entrycget(i,"label"):p.root.nametowidget(str(p.menu.entrycget(i,"menu")))
            for i in range(p.menu.index("end")+1) if p.menu.type(i)=="cascade"}


def create(root,hwnd=None):
    return panel.Panel(root,SimpleNamespace(server="offline",relay="",hwnd=hwnd,mic=False,task=""))


def test_note_keeps_target_visible_and_flips_near_edges(interpreter):
    canvas = tk.Canvas(interpreter)
    try:
        for percent in range(60, 301):
            def px(value):
                return max(1, round(percent * value / 100))
            width, height = px(424) - 2 * (px(15) + px(12)), px(224)
            canvas.winfo_width = lambda: width
            canvas.winfo_height = lambda: height
            scenario = SimpleNamespace(sample=canvas, px=px)
            for x, y in ((0, 0), (0, height), (width, 0), (width, height),
                         (width // 2, height // 2)):
                demo.Demo.draw_sample(scenario, x, y)
                left, top, right, bottom = canvas.bbox("note-surface")
                x1, y1, x2, y2 = canvas.bbox("target")
                assert 0 < left < right < width and 0 < top < bottom < height, percent
                assert x2 <= left or right <= x1 or y2 <= top or bottom <= y1, percent
                if y == 0:
                    assert y2 <= top, percent
                if y == height:
                    assert bottom <= y1, percent
    finally:
        canvas.destroy()


def test_independent_controls_do_not_leak_drafts(ui,monkeypatch):
    monkeypatch.delenv("SKYDIVE_SETTLE_MS",raising=False)
    p = create(ui)
    p.editor.insert("1.0","不应保存到偏好文件")
    p.session = Mock()
    p.session.over.is_set.return_value=False
    actions,wait = menu(p)["键鼠速度"],menu(p)["操作后等待画面"]
    assert p.speed.get()==p.pace.get()=="balanced"
    actions.invoke(0)
    assert p.speed.get()=="deliberate" and p.pace.get()=="balanced"
    p.session.action_speed.assert_called_once_with("deliberate")
    p.session.pace.assert_not_called()
    wait.invoke(2)
    p.session.pace.assert_called_once_with("fast")
    assert json.loads(panel.PREFS.read_bytes())==dict(collapse=True,action_speed="deliberate",pace="fast")
    p.session.over.is_set.return_value=True
    actions.invoke(1)
    p.session.action_speed.assert_called_once_with("deliberate")
    assert json.loads(panel.PREFS.read_bytes())==dict(collapse=True,pace="fast")


@pytest.mark.parametrize("saved,result",[("fast","fast"),("deliberate","deliberate"),(1,"balanced"),
                                        (["slow"],"balanced"),(None,"balanced")])
def test_override_only_locks_frame_selection(ui,monkeypatch,saved,result):
    monkeypatch.setenv("SKYDIVE_SETTLE_MS","310")
    panel.PREFS.write_text(json.dumps(dict(action_speed=saved)),encoding="utf8")
    p=create(ui)
    assert p.speed.get()==result
    assert "键鼠速度" in menu(p) and "操作后等待画面" not in menu(p)


def test_restricted_window_keeps_reference_settings(ui):
    p=create(ui,123)
    assert not set(menu(p)) & {"键鼠速度","操作后等待画面"}


def test_menu_only_reaches_local_examples(ui):
    p=demo.Demo(ui)
    assert p.menu.index("end")==2
    assert all(p.menu.type(i)=="command" for i in range(3))
    p.toggle_keyboard()
    p.remove_hint()
    p.editor.insert("1.0","未发送的内容")
    p.mic.invoke()
    assert p.pending and p.recording
    p.menu.invoke(0)
    assert not p.pending and not p.recording and p.status["text"]=="回答"
    assert "展开实时日志" in p.detail["text"]
    p.menu.invoke(1)
    assert p.sample.winfo_toplevel()==ui
    assert not p.hud and not p.drawing
    p.draw_sample(0,0)
    p.menu.invoke(2)
    assert p.sample is None and p.status["text"].startswith("已自动停止")
    assert p.editor.get("1.0","end-1c")=="未发送的内容"
    p.menu.invoke(1)
    p.mic.invoke()
    assert p.sample is None and p.pending
    p.pause()
    assert not panel.PREFS.exists() and not p.pending
    assert not any("未发送" in str(item) for item in p.activity.rows)
    with pytest.raises(RuntimeError,match="cannot connect"):
        p.start("offline")
