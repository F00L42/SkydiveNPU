"""Task and focus boundaries with fake frames, timestamps and input only."""
import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from client import desktop, escape, session
from client.guard import MAX_AGE_MS, QUIET_MS
from client.reference import wire
from tests.test_client import FakeHands, Link, Screen


@pytest.fixture
def live(monkeypatch):
    clock = [10_000.]
    monkeypatch.setattr(session, "ms", lambda: clock[0])
    monkeypatch.setattr(escape, "_last_input", float("-inf"))
    notices = []
    s = session.Session("offline", Screen(), notify=lambda *a, **kw: notices.append((a[0], kw)))
    s.events = io.StringIO()
    s.clock, s.notices = clock, notices
    s.units, s.link, s.hands = (127, 95), Link(), FakeHands()
    s.active = True
    assert s._capture()
    return s


def act(s, program, *, frame=None, final=True):
    s.on_act(s.acted + 1, s.n - 1 if frame is None else frame,
             final, "«" + program + ("»" if final else ""), s.clock[0])


def stops(s):
    return sum(bool(r.get("stop")) for r in s.link.ctrl())


@pytest.mark.parametrize("mode", ["voice", "text"])
def test_one_button_does_not_repeat_when_selection_changes(live, mode):
    live.active = False
    if mode == "voice":
        live._message((wire.LOG, wire.ctrl(heard="请点击保存按钮。", last=9900, end=10000), 10000))
    else:
        live.pending.append("点击保存按钮，只点击一次。")
    live._capture()
    act(live, "click!62,45")
    live.desk.pixels[32:60, 35:88] = 255
    live.clock[0] += 3500
    live._capture()
    act(live, "click!63,45")
    assert len(live.hands.steps) == 1 and stops(live) == 1
    assert live.notices[-1] == ("guarded", {"reason": "repeat"})


@pytest.mark.parametrize("task", ["请双击窗口按钮", "点击两次保存按钮", "请依次点击打开和确认按钮",
                                  "请点击保存按钮，然后点击确认按钮", "点击重试按钮直到成功"])
def test_multi_step_command_allows_two_clicks(live, task):
    live.guard.reset(task)
    act(live, "click!62,45")
    live._capture()
    act(live, "click!62,45")
    assert len(live.hands.steps) == 2


def test_window_changed_without_waiting_for_sendinput(live):
    old = live.desk.view
    live.desk.view = desktop.View(old.box, old.size, 4, generation=1)
    live._capture()
    act(live, 'type!"private"', frame=0)
    assert not live.hands.steps
    assert live.link.ctrl()[-1]["error"].startswith("focus:")
    act(live, 'type!"new"')
    assert live.hands.steps == [("text", "new")]


@pytest.mark.parametrize("chord", ["win,r", "win,e", "alt,tab", "alt,f4"])
def test_switch_requires_new_frame_even_if_os_has_not_yet_changed_window(live, chord):
    act(live, f'key!{chord}>type!"unsafe"')
    assert len(live.hands.steps) == 1
    assert live.link.ctrl()[-1]["error"].startswith("focus:")
    act(live, "keyup!")
    assert len(live.hands.steps) == 2
    # Windows can reuse the original HWND. A new capture is enough.
    live._capture()
    act(live, 'type!"new"')
    assert live.hands.steps[-1] == ("text", "new")


def test_oscillating_between_same_two_windows_is_detected(live):
    view = live.desk.view
    for i in range(5):
        live.desk.view = desktop.View(view.box, view.size, 3 + i % 2, generation=i)
        live.desk.pixels[:] = i % 2 * 255
        live._capture()
        act(live, "key!alt,tab")
    assert len(live.hands.steps) == 4
    assert live.notices[-1] == ("guarded", {"reason": "repeat"})


def test_focus_pause_invalidates_even_same_hwnd_after_return(live):
    live.desk.paused = True
    assert not live._capture()
    live.desk.paused = False
    assert live._capture()
    act(live, "key!win,r", frame=0)
    assert live.link.ctrl()[-1]["error"].startswith("focus:")
    assert not live.hands.steps
    act(live, "key!win,r")
    assert len(live.hands.steps) == 1


def test_idle_speech_fence_uses_end_of_audio_not_log_arrival(live):
    live.active = False
    for _ in range(3):
        live.clock[0] += 100
        assert live._capture()
    live._message((wire.LOG, wire.ctrl(heard="start", last=9900, end=10050), 10310))
    act(live, "key!win,r", frame=0)
    assert not live.hands.steps
    act(live, "key!win,r", frame=1)
    assert len(live.hands.steps) == 1


@pytest.mark.parametrize("end", ["done", "fail", "answer"])
def test_stale_terminal_cannot_finish_new_view(live, end):
    old = live.desk.view
    live.desk.view = desktop.View(old.box, old.size, 4, generation=1)
    live._capture()
    act(live, end + '!"ok"', frame=0)
    assert live.link.ctrl()[-1]["error"].startswith("stale:")
    assert live.active
    act(live, end + '!"ok"')
    assert not live.active


@pytest.mark.parametrize("change", ["none", "pixel", "pointer", "view", "resync",
                                    "idle", "task", "input", "answer", "fail"])
def test_delayed_done_requires_current_unchanged_post_click_frame(live, change):
    act(live, "click!62,45")
    live.desk.pixels[42:49, 59:66] = 255
    live._capture()
    source = live.n - 1
    for _ in range(65):
        live.clock[0] += 109
        live._capture()
    if change == "pixel":
        live.desk.pixels[1, 1] = 255
        live._capture()
        live.desk.pixels[1, 1] = 0
    elif change == "pointer":
        live.desk.pointer = lambda: (-80, 45)
    elif change == "view":
        old = live.desk.view
        live.desk.view = desktop.View(old.box, old.size, 3, generation=1)
    elif change == "resync":
        live.resync = True
    elif change == "task":
        live.task_no += 1
    live._capture()
    live.clock[0] += QUIET_MS + 1 if change == "idle" else 16
    program = {"input": "click!62,45", "answer": 'answer!"ok"', "fail": 'fail!"no"'}
    act(live, program.get(change, "done!"), frame=source)
    if change == "none":
        assert not live.active and not live.errors
        assert [s[1] for s in live.hands.steps] == ["click", "done"]
    else:
        assert live.active and live.link.ctrl()[-1]["error"].startswith("stale:")
        assert len(live.hands.steps) == 1


def test_expired_completion_cannot_use_frame_before_click(live):
    act(live, "click!62,45")
    live.clock[0] += MAX_AGE_MS + 1
    live._capture()
    act(live, "done!", frame=0)
    assert live.active and live.link.ctrl()[-1]["error"].startswith("stale:")


@pytest.mark.parametrize("change", ["age", "whole", "target"])
def test_expired_or_visually_changed_source_requests_fresh_frame(live, change):
    if change == "age":
        live.clock[0] += MAX_AGE_MS + 1
    elif change == "whole":
        live.desk.pixels[:] = 255
    else:
        live.desk.pixels[42:49, 59:66] = 255
    live._capture()
    act(live, "click!62,45", frame=0)
    assert not live.hands.steps and live.acted == 1
    assert live.link.ctrl()[-1]["error"].startswith("stale:")
    act(live, "click!62,45")
    assert len(live.hands.steps) == 1


def test_old_task_retires_with_error_without_delaying_next_action(live):
    live.stop()
    live._commands()
    live.clock[0] += 10
    live.say("private command")
    live._commands()
    live._capture()
    act(live, "key!win,r", frame=0)
    assert live.link.ctrl()[-1]["error"].startswith("stale:")
    act(live, "key!alt,tab")
    live._capture()
    assert live.link.frames()[-1][5] == 2 and len(live.hands.steps) == 1
    assert stops(live) == 1 and live.active
    assert "private" not in live.events.getvalue()
    step, = [json.loads(row) for row in live.events.getvalue().splitlines()
             if json.loads(row)["kind"] == "step"]
    assert step["task"] == 1 and step["age_ms"] >= 0 and step["did"]


def test_three_rejections_with_same_foreground_pause_only_current_task(live):
    for _ in range(3):
        act(live, 'privatecommand!"private text"')
        live._capture()
    assert live.acted == 3 and not live.active
    assert stops(live) == 1
    assert live.notices[-2:] == [("stopped", {"reason": "invalid"}), ("guarded", {"reason": "invalid"})]
    act(live, "click!62,45")
    assert not live.hands.steps
    assert "private" not in live.events.getvalue() + repr(live.link.ctrl())
    live.clock[0] += 20
    live.say("try again")
    live._commands()
    live._capture()
    act(live, "click!62,45")
    assert live.active and len(live.hands.steps) == 1


@pytest.mark.parametrize("programs", [
    ["click!62,45", "click!63,45", "click!62,46"],
    ["click!"] * 3,
    ["key!ctrl,a"] * 3,
    ["key!ctrl,l", "key!ctrl,a"] * 2 + ["key!ctrl,l"],
    ["key!win,r", "key!ctrl,l", "key!enter"] * 2 + ["key!win,r"],
    ["key!ctrl,l", "key!ctrl,a", "key!ctrl,c", "key!enter"] * 2 + ["key!ctrl,l"],
    ["double!62,45", "click!23,21"] * 2 + ["double!63,45"],
    ["triple!62,45", "click!23,21"] * 2 + ["triple!62,46"],
])
def test_repeat_guard_compares_distinct_action_numbers_and_ignores_clock_noise(live, programs):
    for i, program in enumerate(programs):
        live.desk.pixels[:2, :2] = (255 if i % 2 else 0)
        live._capture()
        act(live, program)
    assert len(live.hands.steps) == len(programs) - 1
    assert live.notices[-1] == ("guarded", {"reason": "repeat"})
    assert stops(live) == 1


def test_tab_loop_is_bounded_but_a_new_screen_can_take_more_tabs(live):
    for color in (0, 255):
        live.desk.pixels[:] = color
        for _ in range(4):
            live._capture()
            act(live, "key!tab")
    assert len(live.hands.steps) == 8 and live.active
    act(live, "key!tab")
    assert live.notices[-1] == ("guarded", {"reason": "repeat"})
    assert len(live.hands.steps) == 8 and stops(live) == 1


@pytest.mark.parametrize("name", ["double", "triple"])
def test_multiclick_is_one_event_and_visible_progress_resets_run(live, name):
    for color in (0, 255):
        live.desk.pixels[42:49, 59:66] = color
        for _ in range(4):
            live._capture()
            act(live, f"{name}!62,45")
    assert len(live.hands.steps) == 8 and live.active
    act(live, f"{name}!63,45")
    assert live.notices[-1] == ("guarded", {"reason": "repeat"})
    assert len(live.hands.steps) == 8 and stops(live) == 1


@pytest.mark.parametrize("change", [None, "pixels", "window", "target"])
def test_four_step_loop_compares_the_screen_and_target_at_each_phase(live, change):
    view = live.desk.view
    cycle = ["click!60,20", "double!30,45", "click!70,80", "click!80,50"]
    for i, program in enumerate(cycle * 2 + cycle[:1]):
        phase = i % 4
        hwnd = 3 if phase == 0 else 4
        live.desk.pixels[:] = phase * 60
        if i == 5:
            if change == "pixels":
                live.desk.pixels[42:49, 27:34] = 255
            elif change == "window":
                hwnd = 5
            elif change == "target":
                program = "double!40,45"
        live.desk.view = desktop.View(view.box, view.size, hwnd, generation=i)
        live._capture()
        act(live, program)
    if change is None:
        assert len(live.hands.steps) == 8 and stops(live) == 1
        assert live.notices[-1] == ("guarded", {"reason": "repeat"})
    else:
        assert len(live.hands.steps) == 9 and live.active and not live.errors


def test_drag_distinct_endpoints_and_invalid_multiclicks(live):
    for program in ("double!1", "triple!1,2,3"):
        act(live, program)
        assert live.link.ctrl()[-1]["error"].startswith("invalid:")
    assert not live.hands.steps
    for x in range(10, 120, 10):
        act(live, f"drag!20,30,{x},45")
    assert len(live.hands.steps) == 11 and live.active


@pytest.mark.parametrize("target", ["", ",62,45"])
def test_eighth_scroll_in_same_direction_without_progress_stops(live, target):
    for i in range(8):
        live.desk.pixels[:2, :2] = 255 if i % 2 else 0
        live._capture()
        act(live, f"scroll!-{1 + i % 3}{target}")
    assert len(live.hands.steps) == 7 and stops(live) == 1
    assert live.notices[-1] == ("guarded", {"reason": "repeat"})


def test_scroll_in_a_small_list_or_different_direction_window_or_target(live):
    for i in range(16):
        live.desk.pixels[10:14, 10:16] = 255 if i % 2 else 0
        live._capture()
        act(live, "scroll!1")
    view = live.desk.view
    for hwnd, program in [(3, "scroll!-1"), (4, "scroll!-1"),
                          (4, "scroll!-1,62,45"), (4, "scroll!-1,12,45")]:
        live.desk.view = desktop.View(view.box, view.size, hwnd)
        for _ in range(7):
            live._capture()
            act(live, program)
    assert len(live.hands.steps) == 44 and live.active and not live.errors


def test_visual_progress_legal_double_click_scroll_and_releases(live):
    for i in range(5):
        live.desk.pixels[42:49, 59:66] = (255 if i % 2 else 0)
        live._capture()
        act(live, "click!62,45")
    for program in ("double!62,45", "scroll!1", "key!right", "keyup!", "mouseup!"):
        for _ in range(4):
            act(live, program)
    live.clock[0] += MAX_AGE_MS + 1
    act(live, "keyup!")
    assert len(live.hands.steps) == 26 and not live.errors and not stops(live)


def test_old_mouseup_cannot_reposition_pointer_or_inject_modifiers(live):
    live.clock[0] += MAX_AGE_MS + 100
    act(live, "mouseup!62,45")
    act(live, "keyup!ctrl(alt)")
    assert not live.hands.steps and live.hands.drops == 2
    act(live, "mouseup!")
    assert len(live.hands.steps) == 1


def test_desktop_never_uses_client_foreground_and_checks_process_reuse(monkeypatch):
    monkeypatch.setattr(desktop, "input_desktop", lambda: True)
    desk = object.__new__(desktop.Desk)
    desk.size, desk.hwnd = (128, 96), None
    desk.previous, desk.generation = None, 0
    monkeypatch.setattr(desktop, "user", SimpleNamespace(
        GetForegroundWindow=lambda: 888, GetDpiForWindow=lambda hwnd: 96), raising=False)
    monkeypatch.setattr(desktop, "virtual_screen", lambda: (0, 0, 128, 96))
    process = [desktop.os.getpid()]
    monkeypatch.setattr(desktop, "pid", lambda hwnd: process[0])
    with pytest.raises(desktop.Paused):
        desk.current()
    process[0] += 1
    before = desk.current()
    process[0] += 1
    with pytest.raises(desktop.FocusChanged):
        desk.check(before)


def test_streamed_typing_uses_last_suffix_time_but_keeps_focus_guard(live):
    for n in range(1, 4):
        act(live, 'type!"' + "你" * n, final=False, frame=0)
        live.clock[0] += MAX_AGE_MS - 100
        live.desk.pixels[:] = (255 if n % 2 else 0)
        live._capture()
    assert live.hands.steps == [("text", "你")] * 3
    old = live.desk.view
    live.desk.view = desktop.View(old.box, old.size, 4, generation=1)
    live._capture()
    act(live, 'type!"你你你private"', frame=0)
    assert len(live.hands.steps) == 3 and "private" not in live.events.getvalue()


def test_manual_handoff_waits_for_quiet_and_valid_focus_before_single_say(live):
    live.active = False
    escape._last_input = live.clock[0]
    live.say("start")
    live._commands()
    assert not live._capture()
    live.clock[0] += QUIET_MS + 1
    live.desk.paused = True
    assert not live._capture()
    assert not live._capture()
    assert [d["reason"] for k, d in live.notices if k == "paused"] == ["user", "focus"]
    escape._last_input = live.clock[0]
    live.desk.paused = False
    assert not live._capture()
    live.clock[0] += QUIET_MS + 1
    assert live._capture() and live._capture()
    assert sum(k == wire.SAY for k, _ in live.link.rows) == 1 and not stops(live)
    assert live.active
    # Once a task has started, the same physical input is a real takeover.
    escape._last_input = live.clock[0] + 1
    live._commands()
    assert not live.active and stops(live) == 1
    assert live.notices[-1] == ("guarded", {"reason": "user"})


def test_live_user_takeover_during_text_or_drag_releases_held_keys(live, monkeypatch):
    h = live.hands = desktop.Hands(live.desk)
    sent = []
    def inject(*events):
        sent.extend(events)
        escape._last_input = live.clock[0] + 1
    monkeypatch.setattr(h, "_send", inject)
    monkeypatch.setattr(desktop, "user", SimpleNamespace(MapVirtualKeyW=lambda k, _: k), raising=False)
    act(live, "key!ctrl,enter")
    assert len(sent) == 2 and not h.keys and not h.buttons
    assert stops(live) == 1 and live.notices[-1][1]["reason"] == "user"


def test_hook_filters_injected_events_button_up_and_mouse_jitter(monkeypatch):
    mark, stop = Mock(), Mock()
    monkeypatch.setattr(escape, "_mark_input", mark)
    escape._keyboard(0x100, 0x1B, 0x10, stop)
    escape._keyboard(0x101, 0x20, 0, stop)
    escape._mouse(0x201, 1, 1, 2, None)
    anchor = escape._mouse(0x200, 0, 1, 2, None)
    escape._mouse(0x200, 0, 2, 3, anchor)
    escape._mouse(0x202, 0, 10, 10, anchor)
    mark.assert_not_called()
    stop.assert_not_called()
    escape._keyboard(0x100, 0x1B, 0, stop)
    stop.assert_called_once()
    escape._keyboard(0x100, 0x20, 0, stop)
    escape._mouse(0x201, 0, 1, 2, anchor)
    escape._mouse(0x200, 0, 30, 40, anchor)
    assert mark.call_count == 3


@pytest.mark.parametrize("strict", [False, True])
def test_scan_only_is_opt_in_and_never_affects_unicode(live, monkeypatch, strict):
    monkeypatch.setenv("SKYDIVE_SCAN_ONLY", "1" if strict else "0")
    monkeypatch.setattr(desktop, "user", SimpleNamespace(MapVirtualKeyW=lambda k, _: 0x4B), raising=False)
    h = live.hands = desktop.Hands(live.desk)
    sent = []
    monkeypatch.setattr(h, "_send", lambda *events: sent.extend(e.body.key for e in events))
    act(live, "key!left")
    assert [(k.vk, k.scan, k.flags) for k in sent] == [
        (0 if strict else 37, 0x4B, flags + (8 if strict else 0)) for flags in (1, 3)]
    act(live, 'type!"中"')
    assert [k.flags for k in sent[2:]] == [4, 6]


def test_confirmation_timeout_stops_once_and_new_heard_carries_stop_epoch(live):
    live.once = True
    live._message((wire.LOG, wire.ctrl(stuck=True, error="Action confirmation timed out"), live.clock[0]))
    live._commands()
    assert stops(live) == 1 and live.result == "stopped"
    assert live.notices[-1] == ("guarded", {"reason": "stale"})
    live._message((wire.LOG, wire.ctrl(heard="old", last=live.stop_time - 1), live.stop_time + 1))
    assert not any(k == "heard" for k, _ in live.notices)
    live._message((wire.LOG, wire.ctrl(heard="fresh", last=live.stop_time + 2), live.stop_time + 3))
    assert live.notices[-1][0] == "heard"
    assert live.notices[-1][1]["stop_time"] == live.stop_time
