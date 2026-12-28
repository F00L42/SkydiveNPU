"""Offline pinning tests with a synthetic public key. Never use local credentials."""
import base64
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

import paramiko
import pytest

from deploy import blue, windows


def pin(host):
    # SSH public key record for exercising Paramiko's real known_hosts parser.
    msg = paramiko.Message()
    msg.add_string("ssh-ed25519")
    msg.add_string(bytes(range(32)))
    return host + " ssh-ed25519 " + base64.b64encode(msg.asbytes()).decode("ascii") + "\n"


def write(conf, **changes):
    data = json.loads(conf.read_text(encoding="utf-8"))
    data.update(changes)
    conf.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def config(monkeypatch, tmp_path):
    for k in ("SKYDIVE_CONFIG", "BLUE_CONFIG", "SKYDIVE_SERVER"):
        monkeypatch.delenv(k, raising=False)
    path = tmp_path / "ssh.json"
    inventory = json.loads(Path(blue.__file__).with_name("ssh.example.json").read_text("utf-8"))
    inventory["known_hosts_path"] = "trusted"
    target = inventory["endpoints"][0]
    target["private_key_path"] = "synthetic-key"
    target["entrypoint"] = {"host": "site.invalid", "port": 2222, "username": "tester"}
    path.write_text(json.dumps(inventory), encoding="utf-8")
    (tmp_path / "synthetic-key").touch()
    (tmp_path / "trusted").write_text(pin("[site.invalid]:2222"), encoding="ascii")
    monkeypatch.setattr(blue, "LOCAL_CONFIG", path)
    monkeypatch.setattr(blue, "LEGACY_CONFIG", tmp_path / "legacy.json")
    client = paramiko.SSHClient()
    client.connect = Mock()
    client.get_transport = Mock()
    monkeypatch.setattr(blue.paramiko, "SSHClient", lambda: client)
    monkeypatch.setattr(blue.socket, "create_connection", Mock())
    return path, client, target


def test_yellow_alias_and_key_login(config, monkeypatch):
    path, client, _ = config
    assert blue.default_server() == "yellow"
    assert blue.connect("yellow") is client
    assert isinstance(client._policy, paramiko.RejectPolicy)
    client.connect.assert_called_once_with(
        "site.invalid", port=2222, username="tester", sock=blue.socket.create_connection.return_value,
        key_filename=str(path.parent / "synthetic-key"), allow_agent=False, look_for_keys=False,
        timeout=8, banner_timeout=8, auth_timeout=10)
    client.get_transport.return_value.set_keepalive.assert_called_once_with(20)
    monkeypatch.setenv("SKYDIVE_SERVER", "another")
    assert blue.default_server() == "another"
    monkeypatch.setattr(sys, "argv", ["windows", "--gui", "--server", "yellow"])
    entry = SimpleNamespace(main=Mock(return_value=0))
    monkeypatch.setitem(sys.modules, "client.__main__", entry)
    assert windows.main() == 0
    entry.main.assert_called_once_with(["--gui"], server="yellow")


def test_initial_tcp_timeout_retries_same_pinned_endpoint_once(config):
    _, client, _ = config
    sock = Mock()
    tcp = blue.socket.create_connection
    tcp.side_effect = [TimeoutError("site.invalid"), sock]
    assert blue.connect("yellow") is client
    assert tcp.call_args_list == [call(("site.invalid", 2222), timeout=6)] * 2
    assert isinstance(client._policy, paramiko.RejectPolicy)
    client.connect.assert_called_once()
    assert client.connect.call_args.kwargs["sock"] is sock
    client.get_transport.return_value.set_keepalive.assert_called_once_with(20)


@pytest.mark.parametrize("failures", [
    (TimeoutError, TimeoutError), (TimeoutError, ConnectionRefusedError),
    (ConnectionRefusedError,), (ConnectionResetError,), (OSError,), (blue.socket.gaierror,),
])
def test_tcp_failure_bounded_and_sanitized(config, failures):
    _, client, _ = config
    tcp = blue.socket.create_connection
    tcp.side_effect = [error("site.invalid") for error in failures]
    with pytest.raises(RuntimeError) as exc:
        blue.connect("yellow")
    assert str(exc.value) == f"TCP {failures[-1].__name__}, authentication not attempted"
    assert tcp.call_args_list == [call(("site.invalid", 2222), timeout=6)] * len(failures)
    client.connect.assert_not_called()


@pytest.mark.parametrize("error", [TimeoutError, paramiko.AuthenticationException])
def test_ssh_failure_never_retries_connection_or_authentication(config, error):
    _, client, _ = config
    client.connect.side_effect = error("site.invalid")
    with pytest.raises(paramiko.SSHException) as exc:
        blue.connect("yellow")
    assert "site.invalid" not in str(exc.value)
    blue.socket.create_connection.assert_called_once()
    client.connect.assert_called_once()
    blue.socket.create_connection.return_value.close.assert_called_once()


def test_inventory_selection_and_legacy_password_reference(config, monkeypatch):
    path, client, target = config
    target.pop("private_key_path")
    target["id"] = "910b3"
    target["credential_ref"] = {"selector_regex": r"TEST (.+)", "password_capture_group": 1}
    source = path.parent / "mock-input"
    source.write_text("ignore\nTEST dummy\n", encoding="ascii")
    path.rename(blue.LEGACY_CONFIG)
    write(blue.LEGACY_CONFIG, endpoints=[target],
          credential_source={"path": str(source), "encoding": "ascii"})
    assert blue.default_server() == "910b3"
    assert blue.connect("910b3") is client
    assert client.connect.call_args.kwargs["password"] == "dummy"
    monkeypatch.setenv("BLUE_CONFIG", str(blue.LEGACY_CONFIG))
    assert blue._config() == blue.LEGACY_CONFIG
    monkeypatch.setenv("SKYDIVE_CONFIG", str(path))
    # A missing explicit config must not fall back to any other inventory.
    with pytest.raises(blue.SSHConfigError):
        blue.connect("910b3")
    client.connect.assert_called_once()


@pytest.mark.parametrize("record", [None, "", "bad", "site.invalid",
                                     "[different.invalid]:2222", "[site.invalid]:2223"])
def test_absent_or_wrong_pin_never_opens_tcp_or_reads_credentials(config, monkeypatch, record):
    path, client, _ = config
    known = path.parent / "trusted"
    if record is None:
        known.unlink()
    else:
        known.write_text(pin(record) if record and record != "bad" else record, encoding="ascii")
    monkeypatch.setattr(blue, "_auth", Mock())
    with pytest.raises(blue.HostKeyError) as error:
        blue.connect("yellow")
    assert "site.invalid" not in str(error.value)
    blue._auth.assert_not_called()
    blue.socket.create_connection.assert_not_called()
    client.connect.assert_not_called()


def test_mismatch_closes_socket_and_does_not_update_pin(config, capsys):
    path, client, _ = config
    known = path.parent / "trusted"
    prior = known.read_bytes()
    client.connect.side_effect = paramiko.BadHostKeyException("site.invalid", Mock(), Mock())
    with pytest.raises(blue.HostKeyError) as error:
        blue.connect("yellow")
    blue.socket.create_connection.return_value.close.assert_called_once()
    assert prior == known.read_bytes()
    assert "site.invalid" not in str(error.value) + str(capsys.readouterr())


@pytest.mark.parametrize("method", ["passphrase", "password"])
def test_separate_local_secret_file_and_default_port(config, method):
    path, client, target = config
    target["entrypoint"]["port"] = 22
    if method == "password":
        target.pop("private_key_path")
    target[method + "_file"] = "mock-input"
    write(path, endpoints=[target])
    (path.parent / "trusted").write_text(pin("site.invalid"), encoding="ascii")
    (path.parent / "mock-input").write_text("fixture\n", encoding="ascii")
    blue.connect("yellow")
    assert client.connect.call_args.kwargs[method] == "fixture"


@pytest.mark.parametrize("problem", ["duplicate", "missing-id", "mixed", "missing-file", "bad-secret"])
def test_bad_inventory_never_connects(config, problem):
    path, client, target = config
    if problem == "duplicate":
        write(path, endpoints=[target, target])
    elif problem == "missing-id":
        write(path, endpoints=[])
    elif problem == "mixed":
        write(path, endpoints=[dict(target, password_file="mock-input")])
    elif problem == "missing-file":
        write(path, endpoints=[dict(target, private_key_path="missing")])
    else:
        write(path, endpoints=[dict(target, passphrase_file="mock-input")])
        (path.parent / "mock-input").write_text("fixture\nprivate\n", encoding="ascii")
    with pytest.raises(blue.SSHConfigError) as exc:
        blue.connect("yellow")
    assert "private" not in str(exc.value)
    blue.socket.create_connection.assert_not_called()
    client.connect.assert_not_called()
