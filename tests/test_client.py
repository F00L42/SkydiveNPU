"""Offline safety/transport regressions. These tests never inject physical input."""
import ctypes as C
import io
import json
import queue
import struct
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from client.audio import Format, Header
from client.desktop import Hands, Input, Interrupted, Paused, Refused, View, absolute, points
from client.reference import Reader, wire
from client.session import Session, endpoint, ms, parse_packet


class Screen:
    size = (128, 96)
    hwnd = 3
    view = View((-128, 0, 128, 96), size, 3)
    paused = False
    def __init__(self):
        self.pixels = np.zeros((96, 128, 3), np.uint8)
    def capture(self):
        if self.paused:
            raise Paused
        return self.pixels.copy(), self.view
    def pointer(self):
        return -1, 95
    def close(self):
        pass
    def check(self, view):
        if view != self.view:
            raise Refused("old focus")
    def target(self, view, point):
        pass


class Link:
    def __init__(self):
        self.rows = []
        self.backlog = 0
        self.inbox = queue.Queue()
    def send(self, kind, data):
        self.rows.append((kind, data))
    def recv(self, wait):
        try:
            return self.inbox.get(timeout=wait / 1000)
        except queue.Empty:
            return None
    def waiting(self):
        return self.backlog
    def close(self):
        pass
    def frames(self):
        return [wire.parse_frame(d) for k, d in self.rows if k == wire.FRAME]
    def ctrl(self):
        return [json.loads(d) for k, d in self.rows if k == wire.CTRL]


class FakeHands:
    def __init__(self):
        self.steps = []
        self.drops = 0
    def perform(self, step, view, units):
        points(step, view, units)
        self.steps.append(step)
    def drop(self):
        self.drops += 1


@pytest.fixture
def live():
    s = Session("127.0.0.1:9000", Screen())
    s.hands = FakeHands()
    s.link = Link()
    s.units = (127, 95)
    s.active = True
    s._capture()
    return s


def test_legacy_preview_flag_opens_regular_panel(monkeypatch, capsys):
    from client import __main__ as cli
    monkeypatch.setattr(cli, "enable_dpi", lambda: None)
    monkeypatch.setitem(sys.modules, "client.panel", SimpleNamespace(show=lambda args: args))
    with pytest.raises(SystemExit) as done:
        cli.main(["--help"])
    assert done.value.code == 0
    help_text = capsys.readouterr().out
    assert "--gui" in help_text and "--preview" not in help_text
    old = cli.main(["--preview", "--task", "test"])
    assert old == cli.main(["--gui", "--task", "test"])
    assert old.gui and not hasattr(old, "preview")


def test_captures_stay_on_wire_without_ui_images(live):
    notices = []
    live.notify = lambda event, **fields: notices.append((event, fields))
    assert live._capture()
    assert len(live.link.frames()) == 2
    assert notices == []


def test_preconnect_handoff_is_logged_on_worker_without_window_data(live):
    live.handoff("say", True, True, 8.228)
    live.handoff("private window title", False, False, 5)
    live.events = io.StringIO()
    live._commands()
    row = json.loads(live.events.getvalue())
    assert row["kind"] == "handoff" and row["entry"] == "say"
    assert row["request"] == 1 and row["own_foreground"] and row["external_ready"]
    assert row["elapsed_ms"] == 8.23
    assert "private" not in live.events.getvalue() and not live.link.ctrl()


def test_switch_cannot_complete_with_pre_switch_image(live):
    live.on_act(1, 0, True, "«key!alt,tab»", ms())
    live.on_act(2, 0, True, "«done!»", ms())
    assert live.active and live.link.ctrl()[-1]["error"].startswith("stale:")
    assert live._capture()
    live.on_act(3, 1, True, "«done!»", ms())
    assert not live.active


def test_same_window_cannot_finish_after_page_replacement(live):
    live.desk.pixels[:] = 235
    assert live._capture()
    live.on_act(1, 0, True, "«fail!»", ms())
    assert live.active and live.link.ctrl()[-1]["error"].startswith("stale:")
    live.on_act(2, 1, True, "«done!»", ms())
    assert not live.active


@pytest.mark.parametrize("dpi", [96, 120, 144])
@pytest.mark.parametrize("left", [0, -1920, 1920])
def test_dpi_physical_edges_and_padding(dpi, left):
    v = View((left, -90, 1920, 1080), (1280, 736), 1, dpi)
    assert v.content == (0, 8, 1280, 720)
    assert v.map(0, 8, (1279, 735)) == (left, -90)
    assert v.map(1279, 727, (1279, 735)) == (left + 1919, 989)
    assert v.pointer((left - 1, 0)) == (wire.OFF, wire.OFF)
    assert v.pointer((left + 1919, 989)) == (999, 988)
    assert v.map(999, 988, (999, 999)) == (left + 1919, 989)
    with pytest.raises(Refused):
        v.map(1279, 728, (1279, 735))
    for x in (left, left + 1, left + 1000, left + 1919):
        assert absolute(x, left, 1920) * 1920 // 65536 + left == x


@pytest.mark.parametrize("program", ["click!128,0", "click!-1,30", "drag!0,0,1,96",
                                     "scroll!11", "scroll!3,128,0", "scroll!0.5",
                                     "mark!0,0,-1,0", "note!1,96,x", "click!NaN,1"])
def test_bounded_coordinates(live, program):
    live.on_act(1, 0, True, "«" + program + "»", ms())
    assert not live.hands.steps
    assert live.errors == 1
    assert "error" in live.link.ctrl()[-1]


def test_gaps_duplicates_and_suffix_only(live):
    a = live.on_act
    a(2, 0, True, "«click!1,2»", ms())
    a(2, 0, True, "«click!1,2»", ms())
    assert live.acted == 0 and not live.hands.steps
    a(1, 0, False, '«type!"你', ms())
    a(1, 0, False, '«type!"你', ms())
    a(1, 0, True, '«type!"你好吗"»', ms())
    a(1, 0, True, '«type!"你好吗"»', ms())
    assert live.hands.steps == [("text", "你"), ("text", "好吗"), ("event", "click", ["1", "2"], [])]
    assert [d["did"] for d in live.link.ctrl()] == [1, 1, 2]
    assert live.acted == 2 and not live.acts
    live._capture()
    assert live.link.frames()[-1][5] == 2


def test_reject_unknown_source_rewrite_and_truncation(live):
    live._capture()
    a = live.on_act
    a(1, 55, True, "«click!1,2»", ms())
    a(1, 0, False, "«click!12", ms())
    a(1, 1, True, "«click!12,5»", ms())
    a(1, 0, True, "«click!43,5»", ms())
    a(1, 0, True, "«click!1", ms())
    assert not live.hands.steps
    a(1, 0, True, "«click!12,5»", ms())
    assert len(live.hands.steps) == 1
    payload = wire.tokens([(2, 1, True, "«click!3,2»".encode()), (3, 1, True, b"ok")])
    for i in range(len(payload)):
        live._message((wire.TOKENS, payload[:i], ms()))
    assert live.acted == 1
    with pytest.raises(ValueError):
        parse_packet(payload + b"a")
    live._message((wire.TOKENS, payload, ms()))
    assert live.acted == 3


def test_frame_chain_backlog_and_resync(live):
    live._capture()
    live.link.backlog = 1
    assert not live._capture()
    live.desk.pixels[:, 2, :] = 1
    live.link.backlog = 0
    live._capture()
    live._message((wire.LOG, wire.ctrl(resync=2), ms()))
    live._capture()
    frames = live.link.frames()
    assert [f[2] for f in frames] == [wire.NONE, 0, 1, wire.NONE]
    assert [bytes(f[-1])[:4] for f in frames] == [b"KEY1", b"", b"RTD1", b"KEY1"]
    assert frames[0][6:8] == (999, 999)
    live.desk.paused = True
    assert not live._capture()
    live.desk.paused = False
    live._capture()
    assert live.link.frames()[-1][2] == wire.NONE


def test_stop_drops_inflight_and_stale_actions_not_new_session(live):
    live.on_act(1, 0, False, "«click!12", ms())
    live.stop()
    live._commands()
    assert live.hands.drops == 1
    assert live.link.ctrl() == [{"stop": True}]
    live.on_act(1, 0, True, "«click!12,3»", ms())
    live.say("执行新任务")
    live._commands()
    live._capture()
    live.on_act(2, 0, True, "«click!4,5»", ms())
    live.on_act(3, 1, True, "«click!6,8»", ms())
    assert live.hands.steps == [("event", "click", ["6", "8"], [])]
    other = Session("", Screen())
    live.close()
    live.on_act(4, 1, True, "«click!6,8»", ms())
    assert live.acted == 3 and not live.acts
    assert not other.active and not other.acts and other.acted == other.n == 0
    assert other.id != live.id and other.previous is None


def test_audio_clock_and_heard_do_not_send_say(live):
    live._audio(b"\x02\x03", 1234.5)
    live._audio(bytes(640), 1254.5)
    assert live.link.rows[-2:] == [
        (wire.AUDIO, struct.pack("<Id", 0, 1234.5) + b"\x02\x03"),
        (wire.AUDIO, struct.pack("<Id", 1, 1254.5) + bytes(640))]
    live._message((wire.LOG, wire.ctrl(words="停"), ms()))
    live._message((wire.LOG, wire.ctrl(heard="停止", last=1254, end=1454), ms()))
    assert not live.link.ctrl() and live.active
    assert all(k != wire.SAY for k, _ in live.link.rows)


@pytest.mark.parametrize("offset", [-100, 0, None, 500])
def test_late_asr_cannot_resume_after_escape(live, offset):
    live.events = io.StringIO()
    notices = []
    live.notify = lambda event, **kw: notices.append(event)
    live.stop()
    live._commands()
    live._capture()
    t = live.stop_time
    packet = dict(heard="private speech", end=t + 100)
    if offset is not None:
        packet["last"] = t + offset
    live._message((wire.LOG, wire.ctrl(**packet), t + 150))
    assert not live.active and live.last_sound is None and "heard" not in notices
    assert live.link.ctrl() == [{"stop": True}, {"stop": True}]
    live.on_act(1, 1, True, "«click!1,2»", t + 200)
    assert not live.hands.steps
    live._message((wire.LOG, wire.ctrl(heard="new speech", last=t + 300, end=t + 500), t + 550))
    assert live.active and notices.count("heard") == 1
    live._capture()
    live.on_act(2, 2, True, "«click!3,4»", t + 600)
    assert live.hands.steps == [("event", "click", ["3", "4"], [])]
    assert "speech" not in live.events.getvalue()


@pytest.mark.parametrize("state", ["queued", "pending", "sent", "voice"])
def test_late_asr_does_not_interrupt_fresh_command(live, state):
    live.stop()
    live._commands()
    t = live.stop_time
    if state == "voice":
        live._message((wire.LOG, wire.ctrl(heard="新指令", last=t + 5, end=t + 205), t + 250))
    else:
        live.say("新指令")
        if state != "queued":
            live._commands()
        if state == "sent":
            live._capture()
    live._message((wire.LOG, wire.ctrl(heard="上个任务", last=t - 20, end=t + 180), t + 300))
    assert live.link.ctrl() == [{"stop": True}]
    assert live.last_sound == (t + 5 if state == "voice" else None)
    live._commands()
    live._capture()
    assert live.active


def test_escape_skips_pending_mic_start_but_allows_mute_and_restart(live, monkeypatch):
    changes = []
    monkeypatch.setattr(live, "_microphone", lambda enabled, *, requested: changes.append(enabled))
    live.listen(True)
    live.listen(False)
    live.stop()
    live._commands()
    assert changes == [False]
    live.listen(True)
    live._commands()
    assert changes == [False, True]


def test_suspend_stops_all_capture_and_resumes_text_on_whole_frame(live, monkeypatch):
    notices = []
    live.notify = lambda event, **kw: notices.append(event)
    live.say("old")
    live._commands()
    live.on_act(1, 0, False, "«click!12", ms())
    live.listen(True)
    live.suspend()
    live.suspend()
    assert live.suspended.is_set() and live.cancel.is_set()
    live._audio(b"old", ms())
    with monkeypatch.context() as m:
        m.setattr(live.desk, "capture", lambda: pytest.fail("capture while suspended"))
        m.setattr(live, "_microphone", lambda _: pytest.fail("stale mic start"))
        assert not live._capture()
        live._commands()
        live._audio(b"old", ms())
        assert not live._capture()
    assert not live.pending and not live.active and live.previous is None
    assert not live.cancel.is_set() and not live.over.is_set()
    assert live.hands.drops == 1 and live.pieces == 0
    assert sum("stop" in row for row in live.link.ctrl()) == 1
    live.on_act(1, 0, True, "«click!12,3»", ms())
    live._message((wire.LOG, wire.ctrl(words="old", heard="old", last=ms()), ms()))
    assert notices == ["suspended"] and not live.active
    # A second Esc invalidates a resume already waiting in the worker queue.
    live.say("cancelled")
    live.suspend()
    live._commands()
    assert live.suspended.is_set() and not live.pending
    live.say("new")
    live._commands()
    assert not live.suspended.is_set() and live._capture()
    assert live.link.frames()[-1][2] == wire.NONE
    assert not any(k == wire.SAY for k, _ in live.link.rows)
    live.link.backlog = 1
    assert not live._capture()
    live.link.backlog = 0
    assert live._capture()
    assert [wire.parse_say(d)[1] for k, d in live.link.rows if k == wire.SAY] == ["new"]
    live._message((wire.LOG, wire.ctrl(heard="late", last=ms()), ms()))
    live.on_act(2, 0, True, "«done!»", ms())
    live.on_act(3, 1, True, "«click!4,5»", ms())
    assert notices == ["suspended", "resumed", "sent", "step"]
    assert live.hands.steps == [("event", "click", ["4", "5"], [])]


def test_text_resume_requires_two_frames_of_current_window(live):
    live.active = False
    live.suspend()
    live.say("next")
    live._commands()
    assert live._capture()
    live.desk.view = View((0, 0, 128, 96), (128, 96), 5)
    assert live._capture()
    assert not any(k == wire.SAY for k, _ in live.link.rows)
    assert live._capture()
    assert live.floor == 2
    assert [k for k, _ in live.link.rows].count(wire.SAY) == 1


def test_immediate_text_resume_waits_for_interrupted_prefill(live, monkeypatch):
    now = [ms()]
    monkeypatch.setattr("client.session.ms", lambda: now[0])
    live.suspend()
    now[0] += 20
    live.say("next")
    live._commands()
    for _ in range(3):
        now[0] += 100
        assert live._capture()
    assert not live.active and live.pending == ["next"]
    now[0] += 100
    live.on_act(1, 0, True, "«key!tab»", now[0])
    assert not live.hands.steps
    assert live._capture() and live.pending
    assert live._capture() and live.active
    assert live.floor == 4
    assert [k for k, _ in live.link.rows].count(wire.SAY) == 1


def test_suspend_voice_retires_previous_reader_before_new_utterance(live, monkeypatch):
    from client import audio

    class Device:
        def __init__(self, emit):
            self.emit = emit
            self.closed = False
        def start(self):
            pass
        def close(self):
            self.closed = True
            self.emit(b"last buffer", ms())

    monkeypatch.setattr(audio, "Microphone", Device)
    notices = []
    live.notify = lambda event, **kw: notices.append((event, kw))
    live.listen(True)
    live._commands()
    old = live.mic
    old.emit(b"old", ms())
    live.suspend()
    live._commands()
    assert old.closed and live.mic is None and live.pieces == 1
    assert notices[-2:] == [("mic", {"enabled": False}), ("suspended", {})]
    ping = live.link.ctrl()[-1]["ping"]
    live.listen(False)
    live._commands()
    assert live.suspended.is_set()
    live.listen(True)
    live._commands()
    assert notices[-2:] == [("resumed", {}), ("mic", {"enabled": True})]
    assert live.mic is not old and not live.active and live._capture()
    assert live.link.frames()[-1][2] == wire.NONE
    live._message((wire.LOG, wire.ctrl(words="old"), ms()))
    live._message((wire.LOG, wire.ctrl(error="ASR unavailable"), ms()))
    live._message((wire.LOG, wire.ctrl(pong=ping, at=ms()), ms()))
    live._message((wire.LOG, wire.ctrl(heard="old", last=live.stop_time - 1), ms()))
    assert not live.active and not live.mic.closed
    last = ms()
    live.mic.emit(b"new", last)
    live._message((wire.LOG, wire.ctrl(words="new"), ms()))
    live._message((wire.LOG, wire.ctrl(heard="new", last=last), ms()))
    assert live.active and live.pieces == 2
    assert [kw["text"] for _, kw in notices if "text" in kw] == ["new", "new"]


def test_suspend_keeps_heartbeat_without_spinning(live, monkeypatch):
    clock = [ms()]
    monkeypatch.setattr("client.session.ms", lambda: clock[0])
    live.suspend()
    live.timeout = .08
    waits = []

    def wait(timeout):
        assert timeout > 0
        waits.append(timeout)
        clock[0] += timeout * 1000
        return False

    monkeypatch.setattr(live.changed, "wait", wait)
    assert live.play() == "timeout"
    assert waits == pytest.approx([.03, .03, .02]) and len(live.link.frames()) == 1
    assert sum("ping" in row for row in live.link.ctrl()) >= 2


@pytest.mark.skipif(sys.platform != "win32", reason="native Win32 struct definitions")
def test_sendinput_abi_and_release(monkeypatch):
    assert (C.sizeof(Input), C.sizeof(Header), C.sizeof(Format)) == (40, 48, 18)
    desk = Screen()
    h = Hands(desk)
    injected = []
    monkeypatch.setattr(h, "_send", lambda *data: injected.extend(data))
    h.perform(("text", "中🙂"), desk.view, (127, 95))
    assert [e.body.key.flags for e in injected] == [4, 6] * 3
    assert injected[0].body.key.scan == ord("中")
    injected.clear()
    h.perform(Reader().feed("«key!win,E»")[0], desk.view, (127, 95))
    assert [e.body.key.vk for e in injected] == [91, 69, 69, 91]
    assert all(e.body.key.scan for e in injected)
    injected.clear()
    h.perform(Reader().feed("«key!ctrl,enter»")[0], desk.view, (127, 95))
    assert [e.body.key.scan for e in injected] == [0x1d, 0x1c, 0x1c, 0x1d]
    h.perform(Reader().feed("«keydown!ctrl,shift»")[0], desk.view, (127, 95))
    h.perform(Reader().feed("«mousedown!»")[0], desk.view, (127, 95))
    assert h.keys == [17, 16] and h.buttons == [2]
    h.cancel.set()
    with pytest.raises(Interrupted):
        h.perform(("text", "old"), desk.view, (127, 95))
    h.drop()
    assert not h.keys and not h.buttons
    h.cancel.clear()
    desk.view = View((0, 0, 128, 96), desk.size, 4)
    with pytest.raises(Refused, match="old focus"):
        h.perform(("text", "old"), Screen.view, (127, 95))


def test_stale_frame_after_focus_or_window_movement(live, monkeypatch):
    h = Hands(live.desk)
    live.hands = h
    injected = []
    monkeypatch.setattr(h, "_send", lambda *data: injected.extend(data))
    live.desk.view = View((0, 0, 128, 96), live.desk.size, 5, generation=2)
    live.on_act(1, 0, True, '«type!"stale"»', ms())
    assert not injected and live.errors == 1
    live._capture()
    live.on_act(2, 1, True, '«type!"新"»', ms())
    assert len(injected) == 2


def test_asr_unavailable_preserves_text_session(live, monkeypatch):
    from client import audio
    class Device:
        def __init__(self, emit):
            self.closed = False
        def start(self):
            pass
        def close(self):
            self.closed = True
    monkeypatch.setattr(audio, "Microphone", Device)
    live.listen(True)
    live._commands()
    device = live.mic
    live._message((wire.LOG, wire.ctrl(error="ASR unavailable"), ms()))
    assert device.closed and live.mic is None and not live.over.is_set()
    live.say("文字仍可用")
    live._commands()
    live._capture()
    assert wire.parse_say(live.link.rows[-1][1])[1] == "文字仍可用"


def test_relay_check():
    assert endpoint("127.0.0.1:9000") == "127.0.0.1:9000"
    for addr in ("8.8.8.8:9000", "127.0.0.1", "127.0.0.1:65536"):
        with pytest.raises(ValueError):
            endpoint(addr)


def test_text_loop_new_frame_and_redaction(monkeypatch, tmp_path):
    class Service(Link):
        sent = False
        def send(self, kind, data):
            super().send(kind, data)
            if kind == wire.CTRL and "ping" in (ctrl := json.loads(data)):
                self.inbox.put((wire.LOG, wire.ctrl(units=[127, 95])))
                self.inbox.put((wire.LOG, wire.ctrl(pong=ctrl["ping"], at=ms())))
            if kind == wire.SAY:
                self.inbox.put((wire.LOG, wire.ctrl(turn={"say":"secret", "n":1})))
                self.inbox.put((wire.TOKENS, wire.tokens([(1, 0, True, '«type!"secret"»'.encode())])))
            if kind == wire.FRAME and wire.parse_frame(data)[5] == 1 and not self.sent:
                self.sent = True
                self.inbox.put((wire.TOKENS, wire.tokens([(2, 1, True, '«done!"secret"»'.encode())])))
    link = Service()
    monkeypatch.setattr(wire, "Net", lambda lib: type("Net", (), {"connect": lambda self, relay: link})())
    monkeypatch.setenv("LIVE_KEY", "secret")
    s = Session("127.0.0.1:9000", Screen(), task="secret", timeout=3, out=tmp_path, once=True)
    s.hands = FakeHands()
    assert s.run() == "done"
    assert [f[5] for f in link.frames()] == [0, 1, 2]
    opts = link.ctrl()[0]["options"]
    assert opts["sizes"] == [[128, 96]] and opts["units"] == [128, 96]
    assert "Windows" in opts["machine"] and not opts["dump"]
    assert "secret" not in (tmp_path / "events.jsonl").read_text(encoding="utf8")
    assert [p.name for p in tmp_path.iterdir()] == ["events.jsonl"]
