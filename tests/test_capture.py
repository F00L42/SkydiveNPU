"""Bounded foreground capture, staged commits and urgent release with synthetic pixels."""
from dataclasses import replace
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bench import frame_control
from client import capture, desktop, escape, pixels
from client.reference import wire
from client.session import Session, ms
from test_client import FakeHands, Link, Screen


class Source:
    def __init__(self):
        self.in_grab = threading.Event()
        self.resume = threading.Event()
        self.resume.set()
        self.closed = threading.Event()
        self.owners = []
        self.raw = bytearray(128*96*4)

    def grab(self, view, cancelled):
        self.owners.append(threading.get_ident())
        self.in_grab.set()
        if not self.resume.wait(3):
            raise TimeoutError
        return SimpleNamespace(raw=self.raw.copy(), size=view.size)

    def close(self):
        self.owners.append(threading.get_ident())
        self.closed.set()


@pytest.fixture
def live(monkeypatch):
    d, source = Screen(), Source()
    d.hwnd = None
    d.video = capture.CaptureWorker(lambda: source)
    d.current = lambda: d.view
    d.capture = Mock(side_effect=AssertionError("used inline fallback"))
    monkeypatch.setattr(escape, "_last_input", float("-inf"))
    s = Session("", d, notify=Mock())
    s.hands, s.link = FakeHands(), Link()
    s.request_fifo = True
    s.units = (127, 95)
    try:
        yield s, source
    finally:
        source.resume.set()
        s.close()
        d.video.close()
        assert not d.video.thread or not d.video.thread.is_alive()


def test_one_owner_exact_order_and_release(live):
    s, source = live
    for i in range(12):
        if i % 2 == 0:
            source.raw[i*4] += 1
        s.acted = i
        assert s._capture()
        packets = s.link.frames()
        n, at, base, w, h, acted, x, y, data = packets[-1]
        assert (n, at, base, acted, (x, y)) == (i, s.frames[i][0], i-1 if i else wire.NONE, i, (999, 999))
        assert len(data) > 0 if i%2 == 0 else not data
        assert s.previous[0, i, 2] == int(i%2 == 0)
        assert s.guard.samples[i].flags.owndata
    s.video.close()
    s.video.close()
    assert source.closed.is_set() and len(source.owners) == 13
    assert len(set(source.owners)) == 1 and source.owners[0] != threading.get_ident()
    assert s.video.converter.raw is None and s.video.requests.empty()
    with pytest.raises(RuntimeError, match="closed"):
        s._capture()


@pytest.mark.parametrize("change", ["origin", "foreground", "dpi", "generation", "screen", "focus"])
def test_completed_picture_must_pass_foreground_check_again(live, change):
    s, source = live
    view = s.desk.view
    before = s.desk.view

    def current():
        if not source.in_grab.is_set():
            return before
        if change == "screen":
            raise desktop.DesktopInactive()
        if change == "focus":
            raise desktop.Paused()
        if change == "origin":
            return replace(view, box=(20, 0, 128, 96))
        return replace(view, **{change: getattr(view, change)+1})

    s.desk.current = current
    s.say("first")
    s._commands()
    assert not s._capture()
    s._commands()
    assert s.n == 0 and not s.link.frames() and not s.guard.samples
    assert not any("say" in v for v in s.link.ctrl())
    assert s.paused is (change != "screen") and s.suspended.is_set() is (change == "screen")
    assert s.video.converter.raw is None


@pytest.mark.parametrize("stage", ["grab", "convert", "encode"])
def test_paused_computation_cannot_repopulate_cache_or_publish_on_quick_resume(live, monkeypatch, stage):
    s, source = live
    assert s._capture()
    cache = s.video.converter
    assert cache.raw is not None
    old = s.previous
    source.in_grab.clear()
    source.resume.clear()
    entered = threading.Event()
    if stage == "grab":
        entered = source.in_grab
    else:
        hold = source.resume
        gate = threading.Event()
        gate.set()
        source.resume = gate
        target, attr = (cache, "convert") if stage == "convert" else (pixels, "encode")
        original = getattr(target, attr)

        def block(*args):
            entered.set()
            assert hold.wait(3)
            return original(*args)

        monkeypatch.setattr(target, attr, block)
    gate = source.resume if stage == "grab" else hold
    s.say("discard")
    s._commands()
    source.raw[0] = 17
    outcome = []
    thread = threading.Thread(target=lambda: outcome.append(s._capture()), daemon=True)
    try:
        thread.start()
        assert entered.wait(1)
        s.suspend()
        thread.join(1)
        assert outcome == [False] and s.video.busy.is_set()
        s._commands()
        assert s.suspended.is_set() and s.video.converter is not cache
        assert s.previous is None and not s.guard.samples and not s.pending
        s._message((wire.LOG, wire.ctrl(retired=1, through_action=0), ms()))
        s.say("fresh")
        s._commands()
        assert not s.suspended.is_set()
        for _ in range(15):
            assert not s._capture()
        assert s.video.requests.empty() and len(source.owners) == 2
    finally:
        gate.set()
        thread.join(2)
    deadline = time.monotonic() + 2
    while s.video.busy.is_set() and time.monotonic() < deadline:
        time.sleep(.001)
    assert not s.video.busy.is_set() and s.video.converter.raw is None
    source.raw[0] = 94
    assert s._capture()
    assert len(s.link.frames()) == 2 and s.link.frames()[-1][2] == wire.NONE
    assert s.previous[0, 0, 2] == 94 and old[0, 0, 2] == 0
    assert [d["say"] for d in s.link.ctrl() if "say" in d] == ["fresh"]
    assert s.link.ctrl()[-1]["min_frame"] == 1


@pytest.mark.parametrize("mode", ["pause", "close", "input", "desktop"])
def test_interrupt_at_packet_build_cannot_publish(live, monkeypatch, mode):
    s, _ = live
    s.active = True
    original = wire.frame

    def during_pack(*args):
        packet = original(*args)
        if mode == "pause":
            s.suspend()
        elif mode == "close":
            s.close()
        elif mode == "input":
            escape._mark_input(s.input_changed)
        else:
            s._input_ready = lambda: False
        return packet

    monkeypatch.setattr(wire, "frame", during_pack)
    assert not s._capture()
    assert not s.link.frames() and not s.guard.samples and s.previous is None
    assert s.n == 0
    if mode == "input":
        assert not s.active and s.retiring_until is not None
    elif mode == "desktop":
        assert s.suspended.is_set()


@pytest.mark.parametrize("case", frame_control.CASES)
def test_active_frame_stall_interrupts_before_release(case, monkeypatch):
    monkeypatch.setattr(frame_control, "STALL_MS", 170)
    drop, sent, early, stall, frames, hit = frame_control.trial(case, True)
    assert frames == 0 and hit and early and drop <= sent < stall


def test_timeout_never_piles_up_new_work(live, monkeypatch):
    s, source = live
    monkeypatch.setattr(capture, "TIMEOUT", .08)
    source.resume.clear()
    with pytest.raises(capture.CaptureTimeout):
        s._capture()
    with pytest.raises(capture.CaptureTimeout):
        s._capture()
    assert not s.n and s.video.requests.empty()
    assert len(source.owners) == 1 and s.video.converter.raw is None


def test_inactive_desktop_during_wait_interrupts_without_a_new_frame(live):
    s, source = live
    source.resume.clear()
    s._input_ready = lambda: not source.in_grab.is_set()
    assert not s._capture()
    assert s.suspended.is_set() and not s.link.frames()
    s._commands()
    s.notify.assert_any_call("suspended", reason="desktop")


def test_worker_propagates_failure_and_does_not_emit_fallback(live):
    s, source = live
    source.grab = Mock(side_effect=desktop.Paused())
    assert not s._capture() and s.paused
    source.grab.side_effect = OSError("driver unavailable")
    with pytest.raises(OSError):
        s._capture()
    assert s.video.converter.raw is None and not s.link.frames()
    s.desk.capture.assert_not_called()


def test_input_wake_filters_and_preexisting_event(live):
    s, _ = live
    s.active = True
    press = Mock()
    wake = Mock(side_effect=s.input_changed)
    anchor = escape._mouse(0x200, 0, 50, 50, None, wake)
    escape._keyboard(0x100, 0x1B, 0, press, wake)
    escape._keyboard(0x100, 0x20, 0x10, press, wake)
    escape._mouse(0x201, 1, 50, 50, anchor, wake)
    escape._mouse(0x200, 0, 52, 51, anchor, wake)
    press.assert_called_once_with()
    wake.assert_not_called()
    escape._mouse(0x200, 0, 77, 70, anchor, wake)
    escape._keyboard(0x100, 0x20, 0, press, wake)
    assert wake.call_count == 2 and s.changed.is_set()
    s.changed.wait = Mock(side_effect=AssertionError("lost physical wakeup"))
    s._wait(ms()+1000)
    s._commands()
    assert not s.active and s.hands.drops == 1


@pytest.mark.parametrize("mode", ["ok", "cancel", "moved", "lock", "resize"])
def test_screen_source_never_captures_after_a_revocation(monkeypatch, mode):
    import mss
    monkeypatch.setattr(desktop, "enable_dpi", lambda: None)
    active = [True]
    box = [(-128, 0, 128, 96)]
    front = [3]
    m = Mock()
    monkeypatch.setattr(mss, "MSS", lambda: m)
    monkeypatch.setattr(desktop, "user", SimpleNamespace(GetForegroundWindow=lambda: front[0]), raising=False)
    monkeypatch.setattr(desktop, "virtual_screen", lambda: box[0])
    monkeypatch.setattr(desktop, "input_desktop", lambda: active[0])
    d = desktop.Desk()
    assert d.video is not None and d.video.thread is None
    source = desktop.ScreenSource()

    def acquire(region):
        assert region == (-128, 0, 0, 96)
        if mode == "lock":
            active[0] = False
        if mode == "moved":
            front[0] = 22
        if mode == "resize":
            box[0] = (0, 0, 128, 96)
        return "frame"

    m.grab.side_effect = acquire
    try:
        if mode in ("moved", "lock", "resize"):
            with pytest.raises(desktop.DesktopInactive if mode == "lock" else desktop.Paused):
                source.grab(Screen.view, lambda: False)
        elif mode == "cancel":
            assert source.grab(Screen.view, lambda: True) is None
            m.grab.assert_not_called()
        else:
            assert source.grab(Screen.view, lambda: False) == "frame"
    finally:
        source.close()
        d.close()
    m.close.assert_called_once()


def test_abandoned_grab_retains_neither_cache_nor_previous_frame(live):
    import gc
    import weakref
    s, source = live
    assert s._capture()
    cache = weakref.ref(s.video.converter)
    previous = weakref.ref(s.previous)
    source.in_grab.clear()
    source.resume.clear()
    outcomes = []
    t = threading.Thread(target=lambda: outcomes.append(s._capture()), daemon=True)
    t.start()
    try:
        assert source.in_grab.wait(1)
        s.suspend()
        t.join(1)
        s._commands()
        assert outcomes == [False] and s.video.busy.is_set()
        gc.collect()
        assert cache() is None and previous() is None
    finally:
        source.resume.set()
        t.join(1)


def test_reconnecting_after_stuck_driver_does_not_overlap_system_owners(monkeypatch):
    import mss
    driver = Mock()
    create = Mock(side_effect=[OSError("no GDI"), driver, driver])
    monkeypatch.setattr(mss, "MSS", create)
    monkeypatch.setattr(desktop, "enable_dpi", lambda: None)
    with pytest.raises(OSError):
        desktop.ScreenSource()
    source = desktop.ScreenSource()
    try:
        for _ in range(20):
            with pytest.raises(capture.CaptureTimeout):
                desktop.ScreenSource()
        assert create.call_count == 2
    finally:
        driver.close.side_effect = OSError("release failed")
        with pytest.raises(OSError):
            source.close()
        source.close()
    driver.close.side_effect = None
    new = desktop.ScreenSource()
    new.close()
    assert create.call_count == 3 and driver.close.call_count == 2


def test_close_handshake_can_report_a_cleanup_failure_without_throwing_in_worker(live):
    s, source = live
    source.close = Mock(side_effect=OSError("untrusted driver error"))
    assert s._capture()
    s.video.close()
    assert s.video.close_failed and not s.video.finished and not s.video.thread.is_alive()


def test_timeout_close_budget_does_not_depend_on_driver_return(live):
    s, source = live
    source.resume.clear()
    outcomes = []
    t = threading.Thread(target=lambda: outcomes.append(s._capture()), daemon=True)
    t.start()
    try:
        assert source.in_grab.wait(1)
        s.close()
        t.join(1)
        assert outcomes == [False]
        s.video.close()
        assert not s.video.finished and not source.closed.is_set()
    finally:
        source.resume.set()
        t.join(2)
        s.video.thread.join(2)
    assert s.video.finished and source.closed.is_set()


def test_release_is_measured_before_microphone_close_and_ctrl_dispatch(live, monkeypatch):
    from client import session
    s, _ = live
    now = [10]
    monkeypatch.setattr(session, "ms", lambda: now[0])
    s.mic = object()
    s.hands.drop = Mock(side_effect=lambda: now.__setitem__(0, 11))
    monkeypatch.setattr(s, "_microphone", lambda value: now.__setitem__(0, 33))
    monkeypatch.setattr(s, "ctrl", lambda **kw: now.__setitem__(0, 86))
    s.log = Mock()
    s._halt(10, suspend=True)
    s.log.assert_any_call("stop", requested=10, released=11, sent=86, acted=s.acted, reason=None)
    s.mic = None


def test_takeover_between_two_combined_requests_cannot_send_second_instruction(live):
    s, _ = live
    s.say("first")
    s.say("second")
    s._commands()
    ctrl = s.ctrl

    def submit(**fields):
        ctrl(**fields)
        if fields.get("say") == "first":
            escape._mark_input(s.input_changed)

    s.ctrl = submit
    assert not s._capture()
    assert [f["say"] for f in s.link.ctrl() if "say" in f] == ["first"]
    assert not s.pending and not s.active and s.retiring_until is not None
