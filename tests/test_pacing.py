"""No OS input. Exercise setup, races, cleanup and fallback for gesture deadlines."""
import ctypes
from unittest.mock import Mock, call

import pytest

from bench import gesture_cost as gestures
from client import desktop, escape, pacing
from client.session import Session


@pytest.fixture
def kernel(monkeypatch):
    fake = Mock()
    fake.CreateWaitableTimerExW.return_value = 321
    fake.CreateEventW.return_value = 123
    fake.SetWaitableTimer.return_value = True
    fake.WaitForMultipleObjects.return_value = 1
    monkeypatch.setattr(pacing, "_kernel", fake)
    return fake


@pytest.mark.parametrize("delay", [.002, .004, .005, .01, .012, .035])
def test_timer_uses_relative_100ns_single_shot_and_anonymous_handles(kernel, delay):
    e = pacing.Interrupt()

    def set_timer(h, ptr, period, apc, data, resume):
        assert h == 321 and period == 0 and not apc and not data and not resume
        assert ctypes.cast(ptr, ctypes.POINTER(ctypes.c_longlong))[0] == -round(delay * 10_000_000)
        return True

    kernel.SetWaitableTimer.side_effect = set_timer
    e.hold(delay, lambda: False)
    kernel.CreateWaitableTimerExW.assert_called_once_with(None, None, 2, 0x100002)
    kernel.CreateEventW.assert_called_once_with(None, False, False, None)
    count, handles, both, timeout = kernel.WaitForMultipleObjects.call_args.args
    assert count == 2 and list(handles) == [123, 321] and not both and 35 < timeout <= 250
    assert kernel.CloseHandle.call_args_list == [call(123), call(321)]
    assert e._event is None and e._high_resolution
    e.set()
    kernel.SetEvent.assert_not_called()


@pytest.mark.parametrize("stage", ["timer", "event", "schedule", "wait"])
def test_fallback_remembers_failure_and_closes_every_successful_allocation(kernel, stage):
    e = pacing.Interrupt()
    e.wait = Mock()
    if stage == "timer":
        kernel.CreateWaitableTimerExW.return_value = None
    if stage == "event":
        kernel.CreateEventW.return_value = None
    if stage == "schedule":
        kernel.SetWaitableTimer.return_value = 0
    if stage == "wait":
        kernel.WaitForMultipleObjects.return_value = 0xffffffff
    for _ in range(2):
        e.hold(.035, lambda: False)
    assert kernel.CreateWaitableTimerExW.call_count == 1
    assert e.wait.call_args_list == [call(.035), call(.035)]
    expected = {"timer": [], "event": [call(321)]}.get(stage, [call(123), call(321)])
    assert kernel.CloseHandle.call_args_list == expected
    assert e._event is None and not e._high_resolution


def test_stale_wakeup_does_not_shorten_gesture(kernel):
    e = pacing.Interrupt()
    kernel.WaitForMultipleObjects.side_effect = [0, 1]
    e.hold(.035, lambda: False)
    assert kernel.WaitForMultipleObjects.call_count == 2
    kernel.SetWaitableTimer.assert_called_once()


def test_interruption_while_allocating_cannot_be_lost(kernel):
    e = pacing.Interrupt()
    kernel.SetWaitableTimer.side_effect = lambda *a: e.set() or True
    e.hold(.01, lambda: False)
    kernel.WaitForMultipleObjects.assert_not_called()
    assert kernel.CloseHandle.call_count == 2 and e.is_set()
    e.hold(.01, lambda: False)
    kernel.SetWaitableTimer.assert_called_once()


@pytest.mark.parametrize("reason", ["stop", "pause", "takeover", "disconnect"])
def test_session_wakes_owner_and_drops_held_mouse_during_drag(kernel, reason, monkeypatch):
    monkeypatch.setattr(escape, "_last_input", float("-inf"))
    monkeypatch.setattr(desktop, "user", object(), raising=False)
    monkeypatch.setattr(desktop, "virtual_screen", lambda: gestures.BOX)
    d = gestures.Cursor()
    d.hwnd = None
    s = Session("", d)
    h = s.hands = gestures.Recorder()
    h.cancel = s.cancel
    s.active = True

    def during_hold(*a):
        if not h.buttons:
            return 1
        if reason == "takeover":
            escape._mark_input(s.input_changed)
        elif reason == "disconnect":
            s._disconnect()
        elif reason == "stop":
            s.stop()
        else:
            s.suspend()
        return 0

    kernel.WaitForMultipleObjects.side_effect = during_hold
    with pytest.raises(desktop.Takeover if reason == "takeover" else desktop.Interrupted):
        h.perform(("event", "drag", ["30", "24", "414", "228"], []), d.view, d.units)
    assert [k for k, _, _ in h.events] == [0xC001, 2, 4]
    assert not h.buttons and not h.keys
    kernel.SetEvent.assert_called_once_with(123)
    assert kernel.CloseHandle.call_count == 4 and s.cancel._event is None


def test_always_release_mouse_button_when_an_exception_interrupts_a_click(monkeypatch):
    h = gestures.Recorder()
    monkeypatch.setattr(desktop, "user", object(), raising=False)
    monkeypatch.setattr(desktop, "virtual_screen", lambda: gestures.BOX)
    monkeypatch.setattr(h, "_hold", Mock(side_effect=[None, RuntimeError("interrupted")]))
    with pytest.raises(RuntimeError, match="interrupted"):
        h.perform(("event", "click", ["30", "24"], []), h.desk.view, h.desk.units)
    assert not h.buttons and [k for k, _, _ in h.events] == [0xC001, 2, 4]


def test_synthetic_cursor_workload_without_real_user_api():
    r = gestures.measure(1)
    assert r["exact_events"] and set(r["results"]) == {*gestures.GESTURES, "drag_stop", "drag_takeover"}
    for item in r["results"].values():
        assert item["n"] == 1 and 0 <= item["median"] == item["worst"]


@pytest.mark.parametrize("terminal", [True, False])
def test_blocked_ui_response_wakes_on_interruption(terminal):
    import threading
    event = pacing.Interrupt()
    ready, started = threading.Event(), threading.Event()

    def waiting():
        started.set()
        return False

    t = threading.Thread(target=event.wait_for, args=(ready, 10, waiting), daemon=True)
    t.start()
    assert started.wait(1)
    (event.set if terminal else event.wake)()
    t.join(1)
    assert ready.is_set() and not t.is_alive() and event._waiting is None
    assert event.is_set() == terminal
