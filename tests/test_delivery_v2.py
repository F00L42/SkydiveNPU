"""Portable-client admission and readiness checks. No SSH, QUIC or desktop access."""
import json
import os
import queue
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest

from client import session
from client.reference import wire
from deploy import tunnel, windows


@pytest.fixture
def client(monkeypatch):
    clock = SimpleNamespace(now=1000)
    desk = MagicMock(size=(1280, 736), hwnd=None)
    net = MagicMock()
    monkeypatch.setenv("LIVE_KEY", "test-key")
    monkeypatch.setattr(session, "ms", lambda: clock.now)
    monkeypatch.setattr(session, "endpoint", lambda value: value)
    monkeypatch.setattr(session.escape, "last_input", lambda: 0)
    monkeypatch.setattr(wire, "Net", lambda library: net)
    s = session.Session("mock", desk, notify=MagicMock())
    s._microphone = MagicMock()
    s.hands = MagicMock()
    s.receive = lambda: None  # Deliver timestamped packets below, without a socket.

    def handshake(*events):
        replies = iter(events)

        def read(timeout):
            delay, reply = next(replies)
            clock.now += delay
            if reply is None:
                raise queue.Empty
            return wire.LOG, wire.ctrl(**reply), clock.now

        monkeypatch.setattr(s.incoming, "get", read)
        s.open()

    return s, clock, handshake


def test_queue_heartbeats_extend_wait_without_starting_media_or_replaying_text(client):
    s, clock, handshake = client
    requested = clock.now
    s.listen(True)
    s.say("submitted before connecting")

    def notify(event, **fields):
        if event == "queued" and fields["position"] == 1:
            s.say("submitted while waiting")

    s.notify.side_effect = notify
    # More than the normal 30 s connection timeout. A repeated rank is a
    # heartbeat, not another UI notification or a grant.
    handshake((40, {"queue": 2}), *[(2000, {"queue": 2})] * 16,
              (2000, {"queue": 1}), (2000, {"units": [1279, 735]}))
    assert s.notify.call_args_list == [
        call("connecting"), call("queued", position=2), call("queued", position=1), call("ready")]
    assert s.queue_position == 0 and s.units == (1279, 735)
    s._microphone.assert_not_called()
    s.desk.capture.assert_not_called()
    s.desk.video.take.assert_not_called()
    packets = [args for args, _ in s.link.send.call_args_list]
    assert all(kind == wire.CTRL for kind, _ in packets)
    controls = [json.loads(data) for _, data in packets]
    assert "options" in controls[0] and "after_action" in controls[1]
    assert all(list(m) == ["ping"] for m in controls[2:])
    pings = [m["ping"] for m in controls[2:]]
    assert len(pings) >= 17 and max(b - a for a, b in zip(pings, pings[1:])) <= 2000
    clock.now += 1
    s.say("new instruction")
    s._commands()
    assert s.pending == ["new instruction"]
    assert call("resend") in s.notify.call_args_list
    s._microphone.assert_called_once_with(True, requested=requested)


def test_muting_in_legacy_queue_invalidates_the_original_open(client):
    s, clock, handshake = client
    s.listen(True)

    def mute(event, **fields):
        if event == "queued":
            s.listen(False)

    s.notify.side_effect = mute
    handshake((100, {"queue": 1}), (2000, {"units": [1279, 735]}))
    s._commands()
    s._microphone.assert_called_once_with(False, requested=1100)
    clock.now += 1
    s.listen(True)
    s._commands()
    assert s._microphone.call_args_list == [call(False, requested=1100), call(True, requested=clock.now)]


def test_immediate_grant_keeps_initial_text_and_ignores_late_queue_packet(client):
    s, clock, handshake = client
    s.say("initial instruction")
    handshake((600, {"units": [1279, 735]}))
    s._message((wire.LOG, wire.ctrl(queue=1), clock.now))
    s._commands()
    assert s.pending == ["initial instruction"] and not s.queue_position
    assert s.notify.call_args_list == [call("connecting"), call("ready")]


def test_invalid_rank_cannot_keep_stale_wait_alive(client):
    s, _, handshake = client
    with pytest.raises(TimeoutError):
        handshake((50, {"queue": 1}), (29000, {"queue": 5}), (1050, None))
    assert s.notify.call_args_list == [call("connecting"), call("queued", position=1)]
    s.desk.capture.assert_not_called()


@pytest.mark.parametrize("local", [True, False])
def test_leaving_queue_distinguishes_cancel_from_lost_network(client, local):
    s, _, handshake = client

    def leave(event, **fields):
        if event == "queued":
            if local:
                s.close()
            else:
                s._disconnect()

    s.notify.side_effect = leave
    if local:
        handshake((40, {"queue": 1}))
        assert s.play() == "stopped"
    else:
        with pytest.raises(ConnectionError):
            handshake((40, {"queue": 1}))
    s.desk.capture.assert_not_called()
    s._microphone.assert_not_called()


@pytest.mark.parametrize("reason,result", [("queue full", "full"), ("idle timeout", "idle")])
def test_explicit_refusal_or_expiry_stops_session(client, reason, result):
    s, clock, handshake = client
    if result == "full":
        handshake((50, {"error": reason}))
    else:
        handshake((600, {"units": [1279, 735]}))
        s._message((wire.LOG, wire.ctrl(error=reason), clock.now))
    assert s.over.is_set() and s.cancel.is_set()
    assert s.play() == result
    s.desk.capture.assert_not_called()
    s._microphone.assert_not_called()


@pytest.fixture
def check(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["windows", "--server", "mock", "--check"])
    monkeypatch.setenv("LIVE_KEY", "previous")
    monkeypatch.setenv("SKYDIVE_REQUIRE_FIFO", "1")
    monkeypatch.delenv("SKYDIVE_PROFILE", raising=False)
    monkeypatch.setattr(windows, "connect", MagicMock())
    helper = MagicMock()
    helper.__enter__.return_value = "fake-relay"
    monkeypatch.setattr(windows, "Tunnel", lambda ssh, profile: helper)
    net = MagicMock()
    net.l.ln_probe.return_value = 2400
    monkeypatch.setattr(wire, "Net", lambda library: net)

    def ready(**fields):
        data = json.dumps(dict(mode="qwen4", port=19970, **fields))
        helper.take_credentials.return_value = "synthetic-key", tunnel._status(data, "auto")

    return ready, net, helper


@pytest.mark.parametrize("fields", [{}, {"admission": "fifo-v1"}, {"admission": True}])
def test_portable_client_rejects_legacy_gateway_before_quic(check, fields):
    ready, net, helper = check
    ready(**fields)
    with pytest.raises(SystemExit, match="v2"):
        windows.main()
    net.l.ln_probe.assert_not_called()
    net.connect.assert_not_called()
    helper.__exit__.assert_called_once()
    assert os.environ["LIVE_KEY"] == "previous"


@pytest.mark.parametrize("reply,code", [
    ({"queue": 1}, 3), ({"error": "queue full"}, 3), ({"units": [1279, 735]}, 0)])
def test_check_reports_busy_or_available_without_joining_queue(check, capsys, reply, code):
    ready, net, helper = check
    ready(admission="fifo-v2")
    link = net.connect.return_value
    link.recv.return_value = wire.LOG, wire.ctrl(**reply)
    assert windows.main() == code
    net.connect.assert_called_once_with("fake-relay")
    link.recv.assert_called_once()
    link.send.assert_not_called()
    link.close.assert_called_once()
    helper.__exit__.assert_called_once()
    assert os.environ["LIVE_KEY"] == "previous"
    output = capsys.readouterr()
    assert ("Service busy" if code else "Loaded qwen4") in output.out
    assert "synthetic-key" not in str(output)
