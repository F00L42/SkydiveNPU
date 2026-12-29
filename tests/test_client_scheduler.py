"""Request admission, ordered cancellation and speech isolation on the client."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from client.reference import wire
from client.session import Session, ms
from test_client import FakeHands, Link, Screen


def receive(client, **fields):
    client._message((wire.LOG, wire.ctrl(**fields), ms()))


@pytest.fixture
def live():
    s = Session("127.0.0.1:9000", Screen(), notify=Mock())
    s.expected_admission = "request-fifo-v1"
    s.hands, s.link = FakeHands(), Link()
    receive(s, admission=s.expected_admission, epoch=0, session="one")
    receive(s, units=[127, 95])
    return s


def test_new_gateway_rejects_missing_or_malformed_capabilities():
    s = Session("127.0.0.1:9000", Screen(), mic=True, task="no replay")
    s.expected_admission = "request-fifo-v1"
    s.link = Link()
    with pytest.raises(ConnectionError):
        receive(s, units=[127, 95])
    with pytest.raises(ConnectionError):
        receive(s, admission=s.expected_admission, epoch=1, session="old")
    assert not s.units and not s.mic and not s.link.rows
    receive(s, error="online full")
    assert s.over.is_set() and s.result == "full"


def test_esc_with_partial_action_waits_for_ack_before_fresh_text(live):
    live.say("first")
    live._commands()
    assert live._capture()
    assert live.link.ctrl()[-1]["min_frame"] == 0
    assert live.link.ctrl()[-1]["say"] == "first"
    assert not any(k == wire.SAY for k, _ in live.link.rows)
    live.on_act(1, 0, False, "«key!ct", ms())
    receive(live, model_queue=2, seq=5, epoch=0)
    receive(live, model_queue=1, seq=4, epoch=0)
    assert live.model_position == 2
    live.suspend()
    live._commands()
    assert live.retiring_until and live.epoch == 1 and not live.model_position
    stopped, = [row for row in live.link.ctrl() if "stop" in row]
    assert stopped["audio_until"] >= live.stop_time
    live.say("second")
    live._commands()
    assert not live._capture()
    live.on_act(1, 0, True, "«key!ctrl,a»", ms())
    receive(live, model_queue=2, seq=6, epoch=0)
    receive(live, heard="old", last=ms())
    receive(live, retired=0, through_action=0)
    assert live.retiring_until and not live.model_position and not live.hands.steps
    receive(live, retired=1, through_action=2)
    assert live.acted == 2 and not live.acts and not any("did" in row for row in live.link.ctrl())
    assert live._capture()
    assert live.link.ctrl()[-1]["say"] == "second"
    assert live.link.ctrl()[-1]["min_frame"] == 1
    live.on_act(2, 0, True, "«key!tab»", ms())
    assert not live.hands.steps
    live.on_act(3, 1, True, "«key!tab»", ms())
    assert len(live.hands.steps) == 1


def test_multiple_stops_only_last_ack_allows_resume(live):
    live.stop()
    live.stop()
    live._commands()
    assert live.epoch == 2
    receive(live, retired=1, through_action=4)
    assert live.retiring_until
    receive(live, retired=2, through_action=5)
    assert live.retiring_until is None and live.acted == 5
    live.stop()
    live._commands()
    with pytest.raises(ConnectionError):
        receive(live, retired=3, through_action=4)


@pytest.mark.parametrize("error", ["Too many instructions", "Model queue timeout", "ASR busy",
                                   "Action confirmation timed out", "Model generation timeout"])
def test_overload_stops_even_if_no_action_was_visible(live, error):
    live.pending.append("queued instruction")
    receive(live, error=error)
    assert not live.pending and live.retiring_until and live.link.ctrl()[-1]["stop"]
    live.retiring_until = ms() - 1
    with pytest.raises(TimeoutError):
        live.play()
    assert not live.link.frames()


def test_held_buttons_are_released_while_waiting(live):
    live.hands.buttons = [1]
    live.held_since = ms() - 4000
    live.once = True
    assert live.play() == "stopped"
    assert live.hands.drops == 1 and live.link.ctrl()[-1]["stop"]


def test_audio_close_pending_callbacks_cannot_reach_new_mic(live, monkeypatch):
    def microphone(emit):
        return SimpleNamespace(emit=emit, start=Mock(), close=lambda: emit(b"late", ms()))
    monkeypatch.setattr("client.audio.Microphone", microphone)
    live._microphone(True)
    old = live.mic
    old.emit(b"first", ms())
    live._microphone(False)
    fence, ping = live.link.ctrl()[-2:]
    assert fence["audio_close"] and fence["audio_until"] == ping["ping"]
    live._microphone(True)
    old.emit(b"old", ms())
    receive(live, pong=ping["ping"], at=ms())
    receive(live, heard="old", last=fence["audio_until"] - 1)
    assert not live.active and live.pieces == 1
    live.mic.emit(b"second", ms())
    receive(live, heard="second", last=ms())
    assert live.active and live.pieces == 2
