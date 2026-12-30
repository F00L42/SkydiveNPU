"""Offline foreground and status handling. No Tk root or native input."""
import os
import struct
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from client.__main__ import console

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows panel")
if sys.platform == "win32":
    from client import panel


@pytest.fixture
def ui(monkeypatch):
    api = Mock()
    api.GetForegroundWindow.return_value = 10
    api.IsWindowVisible.return_value = True
    api.IsIconic.return_value = False
    owners = {10: os.getpid(), 11: os.getpid(), 21: 501, 22: 502}
    monkeypatch.setattr(panel, "user", api)
    monkeypatch.setattr(panel, "pid", owners.get)
    p = object.__new__(panel.Panel)
    p.args = SimpleNamespace(hwnd=None, activate=False)
    p.session = Mock(over=threading.Event(), cancel=threading.Event(), suspended=threading.Event(), stop_time=0)
    p.session.desk.hwnd = None
    p.closing = p.placeholder = p.recording = p.halted = p.pending_draft = False
    p.draft_changed = False
    p.root, p.editor, p.collapse = Mock(), Mock(), Mock()
    p.activity = panel.Activity()
    p.log_open = p.connecting = p.keyboard_open = False
    p.indicator, p.halt, p.live_controls = Mock(), Mock(), Mock()
    p.px = int
    p.set_connection = Mock()
    p.root.state.return_value = "normal"
    p.collapse.get.return_value = True
    p.editor.get.return_value = ""
    p.transcript = ""
    p.last_foreground = (21, 501)
    p.drawing = p.hud = None
    p.resize, p.status_text, p.restore = Mock(), Mock(), Mock()
    p.link_button, p.connection = Mock(), Mock()
    return p, api


def handoff(api):
    def transfer(hwnd):
        api.GetForegroundWindow.return_value = hwnd
        return 0  # The actual foreground, not the return value, is authoritative.
    api.SetForegroundWindow.side_effect = transfer


def verify_handoff(p, entry, mine, ok):
    p.session.handoff.assert_called_once()
    call = p.session.handoff.call_args
    assert not call.kwargs
    name, origin, success, elapsed = call.args
    assert name == entry and origin is mine and success is ok
    assert type(elapsed) is float and elapsed >= 0


@pytest.mark.parametrize("argv, task, mic", [
    ([], "", True), (["--gui"], "", True), (["--gui", "--standby"], "", False),
    (["--gui", "--task", "hello"], "hello", False),
])
def test_gui_startup_defaults_to_voice(monkeypatch, argv, task, mic):
    from client import __main__ as client

    monkeypatch.setattr(client, "enable_dpi", Mock())
    show = Mock(return_value=0)
    monkeypatch.setattr(panel, "show", show)
    assert client.main(argv, server="test") == 0
    args, = show.call_args.args
    assert (args.task, args.mic) == (task, mic)


def test_startup_shows_only_strip_even_in_manual_mode(ui):
    p, api = ui
    p.root.state.return_value = "withdrawn"
    api.GetForegroundWindow.return_value = 21
    p.collapse.get.return_value = False
    p.collapse_panel("mic")
    p.indicator.assert_called_once()
    p.restore.assert_not_called()
    api.SetForegroundWindow.assert_not_called()


def test_esc_during_startup_cancels_before_audio_or_capture(ui):
    p, _ = ui
    p.post, p.start = Mock(), Mock()
    current, p.session, p.autostart = p.session, None, True
    p.pause()
    p.begin()
    p.start.assert_not_called()
    p.restore.assert_called_once()
    p.session, p.connecting = current, True
    p.pause()
    current.close.assert_called_once()
    p.post.assert_called_with("cancelling", source=current)


def test_esc_suspends_and_reopens_only_after_worker_releases_inputs(ui):
    p, _ = ui
    p.pending_draft, p.halted = True, False
    p.pause()
    p.session.suspend.assert_called_once()
    p.session.close.assert_not_called()
    p.restore.assert_not_called()
    p.session.suspended.set()
    p.update("suspended", {})
    p.restore.assert_called_once()
    assert p.halted and not p.pending_draft
    p.halt.pack_forget.assert_called_once()
    p.set_connection.assert_called_with("已暂停", panel.MUTED)
    p.update("heard", dict(text="expired", stop_time=0))
    p.update("words", dict(text="late"))
    p.update("ready", {})
    p.session.handoff.assert_not_called()
    assert [r.text for r in p.activity.rows] == ["已暂停"]
    p.toggle_mic()
    p.session.listen.assert_called_once_with(True)
    p.session.suspended.clear()
    p.update("resumed", {})
    p.live_controls.assert_called_once_with(True)
    assert not p.halted
    p.set_connection.assert_called_with("共享桌面中", panel.GREEN)


def test_second_esc_cancels_queued_resume_without_losing_draft(ui):
    p, _ = ui
    p.session.suspended.set()
    p.pending_draft = True
    p.post = lambda event, **fields: p.update(event, fields)
    p.pause()
    p.session.suspend.assert_called_once()
    p.restore.assert_called_once()
    assert not p.pending_draft
    p.editor.delete.assert_not_called()


def test_sending_collapses_only_an_unchanged_text_draft(ui):
    p, _ = ui
    p.keyboard_open = True
    p.toggle_keyboard = Mock()
    p.editor.edit_modified.return_value = True
    p.pending_draft = True
    p.update("sent", {})
    p.toggle_keyboard.assert_not_called()
    p.editor.edit_modified.return_value = False
    p.pending_draft = True
    p.update("sent", {})
    p.toggle_keyboard.assert_called_once()


def test_wrapped_ime_edit_survives_delayed_send_receipt(ui):
    p, _ = ui
    p.pending_draft = p.keyboard_open = True
    p.editor = Mock(__getitem__=Mock(return_value=1))
    p.editor.edit_modified.side_effect = [True, None]
    p.editor.count.return_value = (4,)
    p.fit_draft()
    p.editor.config.assert_called_once_with(height=4)
    p.root.after_idle.assert_called_once_with(p.resize)
    p.editor.edit_modified.assert_called_with(False)
    p.update("sent", {})
    assert p.keyboard_open and p.draft_changed and not p.pending_draft
    p.editor.delete.assert_not_called()


@pytest.mark.parametrize("trigger", ["send", "mic", "voice"])
def test_explicit_request_yields_focus_before_collapse(ui, trigger):
    p, api = ui
    handoff(api)
    p.root.withdraw.side_effect = lambda: api.SetForegroundWindow.assert_called_once_with(21)
    if trigger == "send":
        p.editor.get.return_value = "test"
        p.send()
        p.session.say.assert_called_once_with("test")
    elif trigger == "mic":
        p.toggle_mic()
        p.session.listen.assert_called_once_with(True)
    else:
        p.recording = True
        p.update("stopped", {})
        p.update("heard", dict(text="test", stop_time=0))
        assert not p.halted
        p.session.say.assert_not_called()
    p.root.withdraw.assert_called_once()
    assert p.last_foreground == (21, 501)
    verify_handoff(p, {"send": "say", "mic": "mic", "voice": "heard"}[trigger], True, True)


@pytest.mark.parametrize("reason", ["reused", "hidden", "minimized", "refused"])
def test_failed_handoff_uses_readback_and_waits(ui, reason):
    p, api = ui
    if reason == "reused":
        p.last_foreground = (21, 503)
    if reason == "hidden":
        api.IsWindowVisible.return_value = False
    if reason == "minimized":
        api.IsIconic.return_value = True
    api.SetForegroundWindow.return_value = 1
    p.collapse_panel()
    p.root.withdraw.assert_called_once()
    assert api.SetForegroundWindow.call_count == int(reason == "refused")
    assert "目标窗口" in p.status_text.call_args.args[0]
    p.indicator.assert_called_once()
    verify_handoff(p, "say", True, False)


def test_handoff_never_takes_back_user_foreground(ui):
    p, api = ui
    api.GetForegroundWindow.side_effect = [10, 22, 22, 22]
    p.collapse_panel()
    api.SetForegroundWindow.assert_not_called()
    assert p.last_foreground == (22, 502)


@pytest.mark.parametrize("trigger", ["send", "mic", "voice"])
def test_manual_mode_waits_for_user_selection(ui, trigger):
    p, api = ui
    p.collapse.get.return_value = False
    if trigger == "send":
        p.editor.get.return_value = "draft"
        p.send()
        assert p.pending_draft
        assert "发送" in p.status_text.call_args.args[1]
        p.editor.delete.assert_not_called()
        p.send()
        p.session.say.assert_called_once_with("draft")
        p.update("stopped", {})
        assert not p.pending_draft
        p.editor.delete.assert_not_called()
    elif trigger == "mic":
        p.toggle_mic()
        p.session.listen.assert_called_once_with(True)
    else:
        p.recording = True
        p.update("heard", dict(text="speech", stop_time=0))
        assert "再说" in p.status_text.call_args.args[1]
    api.SetForegroundWindow.assert_not_called()
    p.session.desk.activate.assert_not_called()
    p.root.withdraw.assert_not_called()
    verify_handoff(p, {"send": "say", "mic": "mic", "voice": "heard"}[trigger], True, False)


def test_passive_connect_only_observes_focus(ui):
    p, api = ui
    p.collapse_panel("connect")
    verify_handoff(p, "connect", True, False)
    api.SetForegroundWindow.assert_not_called()
    p.root.withdraw.assert_not_called()
    p.status_text.assert_not_called()


def test_mic_starting_can_be_cancelled_before_first_buffer(ui):
    p, _ = ui
    p.hud_status, p.status, p.mic, p.line = "执行中", {"text": "执行中"}, Mock(), Mock()
    p.update("mic_opening", {})
    assert not p.recording and p.starting_mic and p.hud_content() == (None, "执行中", "暂停")
    p.mic.opening.assert_called_once()
    p.toggle_mic()
    p.session.listen.assert_called_once_with(False)
    p.update("mic", dict(enabled=False))
    assert not p.starting_mic and p.hud_content() == (False, "执行中", "暂停")
    p.mic.set_live.assert_called_once_with(False)


def test_strip_without_microphone_has_only_status_and_escape(ui):
    p, _ = ui
    p.connecting = True
    p.hud_status = "正在连接"
    assert p.hud_content() == (False, "正在连接", "取消")
    p.hud_status = "排队中 · 第 2 位"
    assert p.hud_content() == (False, "排队中 · 第 2 位", "取消")
    p.connecting = False
    assert p.hud_content()[-1] == "暂停"
    p.halted = True
    p.hud_status = "完成"
    assert p.hud_content() == (False, "完成", "暂停")


def test_log_and_private_text_never_enter_the_floating_strip(ui):
    p, _ = ui
    p.hud_status = "完成"
    p.status, p.show_notice = Mock(), Mock()
    p.status_text = panel.Panel.status_text.__get__(p)
    p.log_view = Mock()
    p.log_open = True
    p.recording = True
    p.update("words", dict(text="私密转写"))
    assert p.activity.rows[0].pending
    assert p.hud_content() == (True, "", "暂停")
    p.halt.pack.assert_not_called()
    p.update("heard", dict(text="完整转写"))
    p.halt.pack.assert_called_once()
    assert len(p.activity.rows) == 1 and p.activity.rows[0].text == "完整转写"
    p.update("step", dict(n=1, name="type"))
    p.update("step", dict(n=1, name="type"))
    assert p.hud_content() == (True, "第 1 步  ·  输入文字", "暂停")
    assert len(p.activity.rows) == 2
    p.update("result", dict(status="answer", text="私密回答"))
    assert "私密回答" in p.activity.rows[-1].text
    visible = p.hud_content()
    p.log_open = False
    p.halt.pack_forget.assert_called_once()
    assert visible == p.hud_content() == (True, "回答", "暂停")
    p.status = {"text": ""}
    p.clear_log()
    assert not p.activity.rows and not p.transcript
    p.log_view.render.assert_called_with([])


def test_mic_meter_reads_same_buffer_without_changing_uplink_or_clock(monkeypatch):
    from client import audio
    from client.audio import Header, Microphone, mic_level

    assert mic_level(bytes(640)) == mic_level(b"") == mic_level(b"\x00") == 0
    assert mic_level(struct.pack("<hh", 2500, -2500)) == .5
    assert mic_level(struct.pack("<hh", 32767, -32768)) == 1
    pcm = struct.pack("<hh", 2500, -2500) * 160
    buf = audio.C.create_string_buffer(pcm)
    device = Microphone(Mock(side_effect=lambda *args: device.stop.set()))
    device.api = Mock()
    device.api.waveInAddBuffer.return_value = 0
    device.headers = [Header(audio.C.addressof(buf), 640, 640, 0, 1)]
    monkeypatch.setattr(audio.time, "perf_counter", lambda: 1.25)
    device._stream()
    device.emit.assert_called_once_with(pcm, 1250)
    assert device.level == .5
    device.close()
    assert device.level == 0


def test_meter_poll_handles_synthetic_or_disconnected_device(ui):
    p, _ = ui
    p.root.state.return_value = "withdrawn"
    p.hud, p.pill = Mock(), Mock()
    p.messages = Mock()
    p.messages.empty.return_value = True
    p.recording = True
    for device, value in ((SimpleNamespace(level=.55), .55), (SimpleNamespace(), 0), (None, 0)):
        p.session.mic = device
        p.poll()
        p.pill.level.assert_called_once_with(value)
        p.pill.reset_mock()
    p.recording = False
    p.poll()
    p.pill.level.assert_not_called()


def test_settings_persist_only_collapse(ui, tmp_path, monkeypatch):
    p, _ = ui
    path = tmp_path / "panel-settings.json"
    monkeypatch.setattr(panel, "PREFS", path)
    assert panel.auto_collapse() is True
    p.line("私密转写", "语音")
    p.collapse.get.return_value = False
    p.save_settings()
    assert path.read_text("utf8") == '{"collapse": false}'
    assert panel.auto_collapse() is False
    path.write_text("invalid", encoding="utf8")
    assert panel.auto_collapse() is True


def test_restricted_session_records_validated_foreground_only(ui):
    p, api = ui
    p.session.desk.hwnd = 21
    p.session.desk.belongs.return_value = True
    api.GetForegroundWindow.return_value = 21
    p.collapse_panel("say")
    verify_handoff(p, "say", False, True)
    p.session.desk.belongs.assert_called_once_with(21)


def test_heard_external_window_observed_without_hiding_panel(ui):
    p, api = ui
    p.recording = True
    api.GetForegroundWindow.return_value = 22
    p.update("heard", dict(text="private speech", stop_time=0))
    verify_handoff(p, "heard", False, True)
    api.SetForegroundWindow.assert_not_called()
    p.root.withdraw.assert_not_called()


@pytest.mark.parametrize("result", ["done", "fail", "answer"])
def test_result_keeps_strip_and_survives_focus_pause(ui, result):
    p, _ = ui
    p.update("result", dict(status=result, text="outcome"))
    p.restore.assert_not_called()
    for reason in ("focus", "user", "focus"):
        p.update("paused", dict(reason=reason))
        p.update("ready", {})
    p.status_text.assert_called_once()
    assert p.status_text.call_args.args[:2] == (panel.STEPS[result], "outcome")
    p.update("sent", {})
    p.update("paused", dict(reason="focus"))
    assert "目标窗口" in p.status_text.call_args.args[0]


@pytest.mark.parametrize("edited", [False, True])
def test_only_acknowledged_unchanged_draft_is_cleared(ui, edited):
    p, api = ui
    p.editor.get.return_value = "draft"
    p.send()
    p.editor.delete.assert_not_called()
    p.editor.edit_modified.return_value = edited
    p.update("sent", {})
    assert not p.pending_draft
    assert p.editor.delete.call_count == int(not edited)


def test_guarded_signals_minimized_panel_without_stealing_focus(ui):
    p, api = ui
    p.root.state.return_value = "iconic"
    api.GetAncestor.return_value = 10
    p.update("stopped", dict(reason="user"))
    p.update("guarded", dict(reason="user"))
    api.FlashWindow.assert_called_once()
    p.restore.assert_not_called()
    api.SetForegroundWindow.assert_not_called()


def test_queued_voice_cannot_rearm_ui_after_escape(ui):
    p, api = ui
    p.session.stop_time = 100
    p.recording = p.halted = True
    p.post = lambda event, **fields: p.update(event, fields)
    p.session_event("heard", text="stale", stop_time=90)
    assert p.halted
    assert not p.activity.rows
    api.SetForegroundWindow.assert_not_called()


def test_restricted_session_only_activates_its_verified_target(ui):
    p, api = ui
    p.args.hwnd = p.session.desk.hwnd = 22
    p.args.activate = True
    p.session.desk.belongs.return_value = False
    p.collapse_panel()
    p.session.desk.activate.assert_not_called()
    p.session.desk.belongs.return_value = True
    p.collapse_panel()
    p.session.desk.activate.assert_called_once()
    api.SetForegroundWindow.assert_not_called()


def test_unsolicited_events_and_draft_never_collapse_or_steal(ui):
    p, api = ui
    p.recording = True
    p.update("ready", {})
    p.update("paused", dict(reason="focus"))
    p.update("reject", dict(reason="stale"))
    p.update("words", dict(text="partial"))
    p.update("heard", dict(text="old", stop_time=-1))
    p.editor.get.return_value = "draft"
    p.update("heard", dict(text="speech"))
    p.editor.get.return_value = ""
    api.GetForegroundWindow.return_value = 22
    p.update("heard", dict(text="speech"))
    p.root.withdraw.assert_not_called()
    p.editor.delete.assert_not_called()
    api.SetForegroundWindow.assert_not_called()


@pytest.mark.parametrize("reason", ["user", "focus", "stale", "invalid", "blocked", "repeat"])
def test_guarded_notice_survives_ready_until_new_request(ui, reason):
    p, api = ui
    p.update("reject", dict(reason=reason))
    assert p.status_text.call_args.args[:2] == panel.REJECTIONS[reason]
    assert p.status_text.call_args.args[2] == (panel.BLUE if reason in ("focus", "stale") else panel.DANGER)
    p.update("stopped", dict(reason=reason))
    p.update("guarded", dict(reason=reason))
    p.update("paused", dict(reason="focus"))
    p.update("ready", {})
    why, detail = panel.GUARDS[reason]
    assert why in p.status_text.call_args.args[0]
    assert p.status_text.call_args.args[1] == detail
    p.restore.assert_not_called()
    api.SetForegroundWindow.assert_not_called()
    p.update("sent", {})
    assert not p.halted


def test_overlay_only_repairs_its_own_focus_change(ui, monkeypatch):
    _, api = ui
    monkeypatch.setattr(panel, "passive", lambda _: True)
    api.GetAncestor.return_value = 11
    api.GetForegroundWindow.return_value = 21
    hud = Mock()
    handoff(api)
    hud.deiconify.side_effect = lambda: setattr(api.GetForegroundWindow, "return_value", 11)
    assert panel.show_passive(hud)
    api.SetForegroundWindow.assert_called_once_with(21)
    hud.deiconify.side_effect = lambda: setattr(api.GetForegroundWindow, "return_value", 22)
    assert panel.show_passive(hud)
    api.SetForegroundWindow.assert_called_once_with(21)


def test_console_reports_guard_category(capsys):
    console("guarded", reason="repeat")
    assert capsys.readouterr().out.strip() == "guarded repeat"


def test_log_resize_follows_latest_unless_reading_history():
    view = object.__new__(panel.LogView)
    view.text, view.bar = Mock(), Mock()
    view.scrolled("0.92", "1.0")
    view.resized(None)
    view.text.yview_moveto.assert_called_once_with(1)
    view.text.reset_mock()
    view.scrolled("0.1", "0.18")
    view.resized(None)
    view.text.yview_moveto.assert_not_called()


def test_one_shot_guard_returns_without_waiting_for_another_turn(capsys):
    from client.session import Session, ms

    s = Session("offline", SimpleNamespace(hwnd=None), once=True, notify=console)
    s.link = Mock()
    s.hands = Mock()
    s.active = True
    s._halt(ms(), "focus")
    assert s.result == "stopped" and s.play() == "stopped"
    assert "guarded focus" in capsys.readouterr().out
    s.link.recv.assert_not_called()


def test_visible_idle_disambiguates_muting_and_desktop_share(ui):
    p, _ = ui
    p.hud_status = "已就绪"
    assert p.hud_content() == (False, "共享桌面中", "暂停")
    p.args.hwnd = 17
    assert p.hud_content() == (False, "共享窗口中", "暂停")
    p.session.suspended.set()
    assert "共享" not in p.hud_content()[1]


def test_queue_updates_do_not_flood_history_or_revive_a_cancelled_task(ui):
    p, _ = ui
    for position in range(15, 0, -1):
        p.update("model_queue", dict(position=position))
    assert [r.text for r in p.activity.rows] == ["等待推理"]
    assert "第 1 位" in p.status_text.call_args.args[0]
    p.update("model_queue", dict(position=0))
    assert p.status_text.call_args.args[0] == "处理中"
    p.update("stopped", {})
    p.update("model_queue", dict(position=0))
    assert p.status_text.call_args.args[0] == "已停止"


def test_overlong_team_draft_never_hides_or_sends(ui):
    p, _ = ui
    p.session.request_fifo = True
    p.editor.get.return_value = "长" * 4097
    p.send()
    assert not p.pending_draft and p.status_text.call_args.args[0] == "指令过长"
    p.root.withdraw.assert_not_called()
    p.editor.delete.assert_not_called()
    p.session.say.assert_not_called()


def test_busy_feedback_follows_the_current_mic_state(ui):
    p, _ = ui
    p.recording = True
    p.update("guarded", dict(reason="asr_busy"))
    assert "仍开启" in p.status_text.call_args.args[1]
    p.recording = False
    p.update("guarded", dict(reason="asr_busy"))
    assert "重开" in p.status_text.call_args.args[1]


@pytest.mark.parametrize("change", ["steady", "new_window", "generation", "cancel", "closed", "detached"])
def test_queued_guidance_rechecks_view_before_tk_shows_it(ui, monkeypatch, change):
    from client.desktop import View
    p, api = ui
    api.GetForegroundWindow.return_value = 21
    view = View((0, 0, 128, 96), (128, 96), 21)
    p.session.last_view = view
    window = Mock()
    monkeypatch.setattr(panel, "Drawings", window)
    if change == "new_window":
        api.GetForegroundWindow.return_value = 22
    if change == "generation":
        p.session.last_view = View(view.box, view.size, 21, generation=1)
    if change == "cancel":
        p.session.cancel.set()
    if change == "closed":
        p.session.over.set()
    if change == "detached":
        p.session = None
    p.draw(dict(view=view, units=(127, 95), step=("event", "point", ["5", "6"], [])))
    if change == "steady":
        window.return_value.add.assert_called_once_with("point", [(5, 6)], "", int, p.clear_drawing)
    else:
        window.assert_not_called()
    old = p.drawing = Mock()
    p.draw(dict(step=("event", "clear", [], [])))
    old.destroy.assert_called_once()
    assert p.drawing is None
