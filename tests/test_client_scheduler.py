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
    assert s.over.is_set() and s.result == "full" and s.online_full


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


def test_busy_during_mute_reopen_honors_retirement_and_keeps_the_new_mic(live, monkeypatch):
    monkeypatch.setattr("client.audio.Microphone", lambda emit: SimpleNamespace(
        emit=emit, start=Mock(), close=Mock()))
    live._microphone(True)
    live._microphone(False)
    original_ping = live._speech_fence
    live._microphone(True)
    mic = live.mic
    receive(live, error="ASR busy", asr_error=True)
    assert live.retiring_until and live.mic is mic
    mic.emit(b"skipped", ms())
    assert live.pieces == 0
    receive(live, pong=original_ping, at=ms())
    receive(live, retired=1, through_action=0)
    mic.emit(b"current", ms())
    assert live.pieces == 1
    receive(live, error="ASR busy", asr_error=True)
    assert live.mic is None and live.retiring_until
    mic.close.assert_called_once()


def test_pace_controls_selection_only_and_honors_site_overrides(live, monkeypatch):
    monkeypatch.delenv("SKYDIVE_SETTLE_MS", raising=False)
    live.desk.hwnd = None
    live.pace("fast")
    live.pace("fast")
    live.pace("deliberate")
    live.pace("balanced")
    with pytest.raises(ValueError):
        live.pace("unknown")
    live._commands()
    assert live.link.ctrl() == [{"settle_ms": delay} for delay in (400, 1200, 800)]
    monkeypatch.setenv("SKYDIVE_SETTLE_MS", "220")
    live.pace("fast")
    assert live.commands.empty()
    monkeypatch.delenv("SKYDIVE_SETTLE_MS")
    live.desk.hwnd = 1
    live.pace("fast")
    assert live.commands.empty()


def test_physical_pause_forgets_raw_and_encoded_observations(live):
    live.desk.converter = Mock()
    assert live._capture()
    assert live.previous is not None and live.guard.samples
    live.suspend()
    live._commands()
    live.desk.converter.clear.assert_called_once_with()
    assert live.previous is None and not live.guard.samples


def test_idle_play_observes_real_control_deadlines_without_a_busy_loop(live, monkeypatch):
    clock = [0.]
    monkeypatch.setattr("client.session.ms", lambda: clock[0])
    waits = []

    def wait(timeout):
        assert timeout > 0
        waits.append(timeout)
        clock[0] += timeout * 1000

    monkeypatch.setattr(live.changed, "wait", wait)
    live.timeout = 2
    assert live.play() == "timeout"
    assert len(live.link.frames()) == 20
    assert len(waits) < 32 and max(waits) == pytest.approx(.10)
    assert sum("ping" in row for row in live.link.ctrl()) == 9


def test_esc_wins_an_already_queued_action_when_the_worker_wakes(live):
    live.say("first")
    live._commands()
    assert live._capture()
    packet = (wire.LOG, wire.ctrl(words="late"), ms())
    live.incoming.put_nowait(packet)
    live.suspend()
    live._wait(ms() + 1000)
    assert live.incoming.qsize() == 1 and live.changed.is_set() is False
    live._commands()
    live._wait(ms() + 1000)
    assert live.suspended.is_set() and not live.active
    assert not any(c.args[0] == "words" for c in live.notify.call_args_list)


@pytest.mark.parametrize("command", ["suspend", "stop", "listen", "say", "close", "pace", "handoff"])
def test_local_commands_wake_idle_worker_without_consuming_packet_capacity(live, command):
    live.desk.hwnd = None
    args = {"listen": [False], "say": ["new"], "pace": ["fast"],
            "handoff": ["say", False, True, 2.]}
    live.changed.clear()
    getattr(live, command)(*args.get(command, []))
    assert live.changed.is_set() and live.incoming.empty()


def test_no_lost_wake_between_queue_check_and_wait(live, monkeypatch):
    original = live.changed.wait

    def race(timeout):
        live.say("in flight")
        assert original(0)
        return True

    monkeypatch.setattr(live.changed, "wait", race)
    live._wait(ms() + 5000)
    live._commands()
    assert live.pending == ["in flight"]


def test_active_takeover_keeps_fast_sampling(live, monkeypatch):
    clock = [100.]
    monkeypatch.setattr("client.session.ms", lambda: clock[0])
    live.timeout = .105
    live.active = True

    def wait(timeout):
        assert 0 < timeout <= .010
        clock[0] += timeout * 1000

    monkeypatch.setattr(live.changed, "wait", wait)
    assert live.play() == "timeout"
    assert len(live.link.frames()) == 2


def test_overlong_team_text_does_not_resume_a_paused_session(live):
    live.suspend()
    live._commands()
    receive(live, retired=1, through_action=0)
    live.say("长" * 4097)
    live._commands()
    live.notify.assert_called_with("long_draft")
    assert not live.pending and live.suspended.is_set()
    live.say("长" * 4096)
    live._commands()
    assert live.pending and not live.suspended.is_set()


@pytest.mark.parametrize("when", ["before_capture", "after_encode", "audio", "action"])
def test_desktop_switch_requires_fresh_consent(live, when, monkeypatch):
    from client.desktop import DesktopInactive
    live.say("first")
    live._commands()
    assert live._capture()
    live._input_ready = Mock(return_value=False)
    if when == "audio":
        live._audio(b"test", ms())
    elif when == "action":
        live.hands.perform = Mock(side_effect=DesktopInactive())
        live.on_act(1, 0, True, "«key!enter»", ms())
    else:
        if when == "after_encode":
            live._input_ready.side_effect = [True, False]
        live.desk.capture = Mock(wraps=live.desk.capture)
        assert not live._capture()
        assert live.desk.capture.call_count == int(when == "after_encode")
    assert live.cancel.is_set() and live.suspended.is_set()
    assert len(live.link.frames()) == 1 and not live.pieces
    live._commands()
    live.notify.assert_called_with("suspended", reason="desktop")
    assert live.hands.drops and not live.active and not live.previous
    assert not any("did" in r for r in live.link.ctrl())
    receive(live, retired=1, through_action=1)
    live._input_ready = lambda: False
    live.say("stale resume")
    live._commands()
    assert not live.pending
    live._input_ready = lambda: True
    assert not live._capture()  # unlock or desktop restoration is not a resume
    live.say("fresh request")
    live._commands()
    assert live._capture()
    assert live.link.frames()[-1][2] == wire.NONE
    assert [row["say"] for row in live.link.ctrl() if "say" in row] == ["first", "fresh request"]


def test_inactive_desktop_quiets_a_microphone_before_worker_close(live, monkeypatch):
    mic = SimpleNamespace(start=Mock(), close=Mock())
    monkeypatch.setattr("client.audio.Microphone", lambda emit: mic)
    live._microphone(True)
    live._input_ready = lambda: False
    live._audio(bytes(640), ms())
    assert live.suspended.is_set() and not live.pieces
    live._commands()
    assert not live.mic
    mic.close.assert_called_once()
    # Both audio_close and stop are followed by ordered speech barriers.
    close, fence, stop, final = live.link.ctrl()
    assert close["audio_close"] and fence["ping"] == close["audio_until"]
    assert stop["stop"] and stop["audio_until"] <= final["ping"]
    assert all(kind != wire.AUDIO for kind, _ in live.link.rows)


def test_desktop_lookup_failure_never_means_ready(monkeypatch):
    from client import desktop
    api = Mock()
    monkeypatch.setattr(desktop, "user", api, raising=False)
    assert not desktop.receives_input(None)
    api.GetUserObjectInformationW.return_value = 0
    assert not desktop.receives_input(42)
    api.GetUserObjectInformationW.assert_called_once()
    assert api.GetUserObjectInformationW.call_args.args[:2] == (42, 6)




def test_admission_connection_key_matches_the_server_without_copying_the_session():
    from deploy.diagnose import session_key

    s = Session("127.0.0.1:9000", Screen())
    s.log = Mock()
    session = "live" + "04ac" * 8
    receive(s, admission="request-fifo-v1", epoch=0, session=session)
    assert session_key(session) and session_key(session) not in session
    s.log.assert_called_once_with("admission", trace=session_key(session))
    assert session not in repr(s.log.call_args)




@pytest.mark.parametrize("condition,expected", [
    ("silent", 24), ("legacy", 40), ("listening", 40),
    ("moving", 40), ("active", 40), ("recent_audio", 40), ("held", 40),
])
def test_only_quiet_muted_team_sessions_reduce_capture_rate(live, monkeypatch, condition, expected):
    clock = [0.]
    monkeypatch.setattr("client.session.ms", lambda: clock[0])
    monkeypatch.setattr("client.session.escape.last_input", lambda: -1000)
    live.request_fifo = condition != "legacy"
    live.active = condition == "active"
    if condition == "moving":
        live.desk.pointer = lambda: (-1, int(clock[0] // 100))
    if condition == "listening":
        live.mic = SimpleNamespace(failed=False)
    if condition == "recent_audio":
        live.last_audio = 3150.
    if condition == "held":
        live.hands.keys = [17]
        live.timeout = .5   # held keys are also subject to an independent timeout
        clock[0] = 3000.
        for _ in range(24):
            assert live._capture()
        expected = 29
    else:
        live.timeout = 4
    def wait(seconds):
        assert seconds > 0
        clock[0] += seconds * 1000
    monkeypatch.setattr(live.changed, "wait", wait)
    assert live.play() == "timeout"
    assert len(live.link.frames()) == expected


@pytest.mark.parametrize("command", ["text", "mic", "stop", "suspend", "resync", "heard"])
def test_idle_capture_interval_is_preemptible(live, monkeypatch, command):
    clock = [0.]
    monkeypatch.setattr("client.session.ms", lambda: clock[0])
    monkeypatch.setattr("client.session.escape.last_input", lambda: -1000)
    monkeypatch.setattr("client.audio.Microphone", lambda emit: SimpleNamespace(start=Mock(), failed=False))
    live.timeout = 2.18
    first = []
    def wait(seconds):
        assert seconds > 0
        if not first and clock[0] + seconds * 1000 > 2140:
            clock[0] = 2140.
            first.append(live.n)
            if command == "text":
                live.say("fresh")
            elif command == "mic":
                live.listen(True)
            elif command == "stop":
                live.stop()
            elif command == "suspend":
                live.suspend()
            elif command == "resync":
                receive(live, resync=live.n)
            elif command == "heard":
                receive(live, heard="new command", end=2120., last=2100.)
        else:
            clock[0] += seconds * 1000
    monkeypatch.setattr(live.changed, "wait", wait)
    assert live.play() == "timeout"
    assert first == [21]
    if command in ("stop", "suspend"):
        assert live.n == first[0] and live.hands.drops and live.retiring_until
    else:
        assert live.n == first[0] + 1 and live.link.frames()[-1][1] == 2140
        if command == "text":
            assert [r["min_frame"] for r in live.link.ctrl() if "say" in r] == [first[0]]
        if command == "resync":
            assert live.link.frames()[-1][2] == wire.NONE


def test_desktop_switch_checks_stay_frequent_in_idle_capture_mode(live, monkeypatch):
    clock = [0.]
    monkeypatch.setattr("client.session.ms", lambda: clock[0])
    monkeypatch.setattr("client.session.escape.last_input", lambda: -1000)
    live._input_ready = lambda: clock[0] < 2010
    live.timeout = 2.25
    monkeypatch.setattr(live.changed, "wait", lambda seconds: clock.__setitem__(0, clock[0]+seconds*1000))
    assert live.play() == "timeout"
    assert live.stop_time <= 2110
    assert live.suspended.is_set() and live.hands.drops and not live.guard.samples
    assert len(live.link.frames()) == 21


def test_session_reports_a_busy_upgrade_instead_of_a_transport_error(live, tmp_path, monkeypatch):
    import json
    import threading
    from deploy.relay import DesktopStatus, ERRORS

    live.out = tmp_path
    live.link = None
    live.gateway_status = DesktopStatus({}, threading.Event())
    live.gateway_status.denial = "busy"
    monkeypatch.setattr(live, "open", Mock(side_effect=ConnectionError("private value")))
    monkeypatch.setattr(live.desk, "close", Mock(), raising=False)
    assert live.run() == "error"
    live.notify.assert_any_call("error", code="AccessError", detail=ERRORS["busy"])
    data = (tmp_path/"events.jsonl").read_text(encoding="utf8")
    assert "private value" not in data and ERRORS["busy"] not in data
    error, = [e for e in map(json.loads, data.splitlines()) if e["kind"] == "error"]
    assert error["code"] == "AccessError" and error["access"] == "busy"


def test_immediate_mute_gates_pcm_even_before_command_handler_and_global_stop_keeps_mic(live, monkeypatch):
    def open_mic(emit):
        return SimpleNamespace(emit=emit, start=Mock(), close=Mock(), failed=False)

    monkeypatch.setattr("client.audio.Microphone", open_mic)
    live.listen(True)
    live._commands()
    active = live.mic
    active.emit(b"first", ms())
    live.listen(False)
    active.emit(b"after-mute", ms())
    live.listen(True)
    live._commands()
    active.emit(b"late", ms())
    live.mic.emit(b"next", ms())
    live.stop()
    live._commands()
    assert live.mic is not None
    assert [data[12:] for kind, data in live.link.rows if kind == wire.AUDIO] == [b"first", b"next"]


@pytest.mark.parametrize("outcome", ["online", "timeout", "failed", "cancel", "suspended", "over"])
def test_pending_mic_ui_and_session_mirror_hardware(live, monkeypatch, outcome):
    mic = SimpleNamespace(start=Mock(), close=Mock(), failed=False, opening=True)
    monkeypatch.setattr("client.audio.Microphone", lambda emit: mic)
    live._microphone(True)
    live.notify.assert_called_with("mic_opening")
    live.notify.reset_mock()
    if outcome == "cancel":
        live._microphone(False)
    else:
        if outcome == "timeout":
            live._mic_start = ms() - 4000
        elif outcome == "failed":
            mic.failed = True
        else:
            if outcome == "suspended":
                live.suspended.set()
            if outcome == "over":
                live.over.set()
            mic.opening = False
        live._check_mic()
    assert live._mic_start is None
    if outcome == "online":
        live.notify.assert_called_once_with("mic", enabled=True)
        assert live.mic is mic
        mic.close.assert_not_called()
    else:
        assert not live.mic
        mic.close.assert_called_once()
        live.notify.assert_any_call("mic", enabled=False)
        if outcome in ("timeout", "failed"):
            live.notify.assert_called_with("mic_error")
        else:
            assert live.notify.call_count == 1
