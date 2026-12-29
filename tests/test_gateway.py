"""Offline SSH gateway checks. No network sockets or deployment credentials."""
from io import BytesIO
import json
import os
import shutil
import subprocess
import sys
from unittest.mock import MagicMock

import pytest

from deploy import tunnel, windows


@pytest.mark.parametrize("before", [None, "prior"])
def test_failed_check_releases_temporary_live_key(monkeypatch, before):
    if before is None:
        monkeypatch.delenv("LIVE_KEY", raising=False)
    else:
        monkeypatch.setenv("LIVE_KEY", before)
    with pytest.raises(SystemExit):
        with windows._check_key("synthetic"):
            assert os.getenv("LIVE_KEY") == "synthetic"
            raise SystemExit(1)
    assert os.getenv("LIVE_KEY") == before


def _setup(base, profile, mode, port):
    folder = base / "runs" / profile
    folder.mkdir(parents=True)
    status = dict(mode=mode, port=port, pid=61, startup_ms=195)
    (folder / "ready").write_text(json.dumps(status), encoding="ascii")
    (base / "live.key").write_bytes(b"test-only-token\n")
    return status


def _helper(base, request, success=True):
    script = base / "deploy" / "tunnel.py"
    script.parent.mkdir(exist_ok=True)
    shutil.copyfile(tunnel.__file__, script)
    proc = subprocess.run([sys.executable, "-I", "-S", "-u", str(script),
                           "--gateway", request], input=b"", capture_output=True, timeout=8)
    assert proc.returncode == (0 if success else 1)
    assert not proc.stderr
    return proc.stdout


@pytest.mark.parametrize("terminal", ["stdin", "stdout"])
def test_interactive_invocation_cannot_print_credentials(tmp_path, monkeypatch, terminal):
    _setup(tmp_path, "q4", "qwen4", 19970)
    send = MagicMock()
    monkeypatch.setattr(tunnel, "_stdout", send)
    monkeypatch.setattr(tunnel.sys, terminal, MagicMock(isatty=lambda: True))
    with pytest.raises(SystemExit):
        tunnel._gateway_start(tmp_path, "auto")
    send.assert_not_called()


@pytest.mark.parametrize("clients", [None, 1, 2, 3, 4, 5])
def test_fifo_capacity_survives_gateway_without_inventing_legacy_value(tmp_path, clients):
    status = _setup(tmp_path, "q4", "qwen4", 19970)
    status["admission"] = "fifo-v2"
    if clients is not None:
        status["clients"] = clients
    (tmp_path / "runs/q4/ready").write_text(json.dumps(status), encoding="ascii")
    key, actual = tunnel._receive_gateway(BytesIO(_helper(tmp_path, "auto")).read, "q4")
    assert key == "test-only-token" and actual == status


@pytest.mark.parametrize("active,override,targets,request_name,profile,mode,port", [
    (None, "", False, "auto", "q4", "qwen4", 19970),
    ("graph", "", False, "auto", "graph", "qwen4", 19972),
    ("q4", "graph", False, "graph", "graph", "qwen4", 19972),
    ("graph", "q4", False, "q4", "q4", "qwen4", 19970),
    ("graph", "graph", True, "targets", "targets", "replay", 19971),
])
def test_one_ssh_channel_no_sftp(tmp_path, monkeypatch, capsys, active, override,
                                  targets, request_name, profile, mode, port):
    status = _setup(tmp_path, profile, mode, port)
    if active:
        (tmp_path / "active-profile").write_text(active + "\n", encoding="ascii")
    response = BytesIO(_helper(tmp_path, request_name))
    ssh, listener = MagicMock(), MagicMock()
    ssh.__enter__.return_value = ssh
    session = ssh.get_transport.return_value.open_session
    channel = session.return_value
    channel.recv.side_effect = lambda n: response.read(min(n, 3))
    listener.getsockname.return_value = (tunnel.HOST, 1234)
    listener.accept.side_effect = OSError
    monkeypatch.setattr(tunnel.socket, "socket", lambda *args: listener)
    monkeypatch.setattr(windows, "connect", lambda name: ssh)
    monkeypatch.setenv("SKYDIVE_PROFILE", override)
    monkeypatch.setenv("SKYDIVE_TUNNEL_TIMING", "1")
    with windows.gateway("mock", targets) as (relay, key, actual):
        assert (relay, key, actual) == ("127.0.0.1:1234", "test-only-token", status)
    session.assert_called_once()
    ssh.open_sftp.assert_not_called()
    channel.exec_command.assert_called_once_with(
        f"python3 -I -S -u {tunnel.REMOTE} --gateway {request_name}")
    channel.close.assert_called_once()
    assert "test-only-token" not in str(capsys.readouterr())


@pytest.mark.parametrize("bad", ["targets", "../q4", "q4; echo private", "q4\n"])
def test_invalid_local_override_never_connects(monkeypatch, bad):
    connect = MagicMock()
    monkeypatch.setattr(windows, "connect", connect)
    monkeypatch.setenv("SKYDIVE_PROFILE", bad)
    with pytest.raises(windows.NotReady):
        with windows.gateway("mock"):
            pytest.fail()
    connect.assert_not_called()


@pytest.mark.parametrize("file,data", [
    ("active-profile", b"targets"),
    ("active-profile", b"../q4"),
    ("runs/q4/ready", b'{"mode":"qwen4","port":19972}'),
    ("runs/q4/ready", b'{"mode":"replay","port":19970}'),
    ("runs/q4/ready", b'{"mode":"qwen4","port":19970.0}'),
    ("runs/q4/ready", b'{"mode":"qwen4","port":19970,"clients":true}'),
    ("runs/q4/ready", b'{"mode":"qwen4","port":19970,"clients":6}'),
    ("runs/q4/ready", b'{"mode":"qwen4","port":19970,"clients":4,"admission":"request-fifo-v1"}'),
    ("runs/q4/ready", b"not JSON"),
    ("runs/q4/ready", None),
    ("live.key", b""),
    ("live.key", b"test-only-token\r\nsecond"),
    ("live.key", b"test-only-token\x00"),
    ("live.key", b"test-only-token\xff"),
    ("live.key", b"x" * (tunnel.MAX_KEY + 1)),
    ("live.key", None),
])
def test_remote_refuses_invalid_files_without_sending_key(tmp_path, file, data):
    _setup(tmp_path, "q4", "qwen4", 19970)
    path = tmp_path / file
    if data is None:
        path.unlink()
    else:
        path.write_bytes(data)
    response = _helper(tmp_path, "auto", False)
    assert response == tunnel.GATEWAY.pack(tunnel.MAGIC, 0, 0)
    with pytest.raises(windows.NotReady):
        tunnel._receive_gateway(BytesIO(response).read, "auto")


@pytest.mark.parametrize("case", ["wrong-profile", "targets", "bad-key", "truncated",
                                  "oversize", "invalid-header", "legacy", "not-ready"])
def test_gateway_fails_closed_no_fallback_or_secret_logs(case, capsys, monkeypatch):
    ssh = MagicMock()
    session = ssh.get_transport.return_value.open_session
    channel = session.return_value
    key = b"test-only-token"
    if case == "bad-key":
        key += b"\xff"
    data = b'{"mode":"qwen4","port":19970}'
    if case == "targets":
        data = b'{"mode":"replay","port":19971}'
    packet = tunnel.GATEWAY.pack(tunnel.MAGIC, len(data), len(key)) + data + key
    response = BytesIO({
        "truncated": packet[:-1],
        "oversize": tunnel.GATEWAY.pack(tunnel.MAGIC, 65535, 65535),
        "invalid-header": key,
        "legacy": b"",
        "not-ready": tunnel.GATEWAY.pack(tunnel.MAGIC, 0, 0),
    }.get(case, packet))
    channel.recv.side_effect = response.read
    monkeypatch.setenv("SKYDIVE_TUNNEL_TIMING", "1")
    t = tunnel.Tunnel(ssh, profile="graph" if case == "wrong-profile" else "auto")
    with pytest.raises(ConnectionError) as exc:
        t._warm()
    if case == "not-ready":
        assert isinstance(exc.value, windows.NotReady)
    assert "test-only-token" not in str(exc.value) + str(capsys.readouterr())
    assert t.pool is None and t.channel is None
    channel.close.assert_called_once()
    session.assert_called_once()
    channel.recv_exit_status.assert_not_called()
    with pytest.raises(windows.NotReady):
        t.take_credentials()
