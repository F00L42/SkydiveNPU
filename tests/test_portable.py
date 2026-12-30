"""Portable startup and release hygiene. All hosts are fictional."""
import io
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch
import zipfile

import pytest

from deploy import blue, portable, portable_entry, windows


@pytest.fixture
def package(tmp_path, monkeypatch):
    root = tmp_path / "同事 1" / "Skydive"
    local = root / ".local"
    local.mkdir(parents=True)
    old = tmp_path / "old.json"
    old.write_text(json.dumps(portable.EXAMPLE))
    monkeypatch.setattr(blue, "LEGACY_CONFIG", old)
    monkeypatch.setattr(blue, "LOCAL_CONFIG", old)
    monkeypatch.setattr(sys, "executable", str(root / "Skydive.exe"))
    monkeypatch.setattr(sys, "argv", ["Skydive.exe", "--check"])
    monkeypatch.setattr(windows, "connect", Mock(side_effect=AssertionError("unexpected SSH")))
    with patch.dict(os.environ, SKYDIVE_CONFIG=str(old), SKYDIVE_SERVER="other",
                    SKYDIVE_REQUIRE_FIFO="0", SKYDIVE_PROFILE="graph", BLUE_CONFIG=str(old),
                    LIVENET_LIB="old.dll", LIVE_KEY="inherited", LIVE_RELAY="inherited"):
        yield root


def check(package):
    return json.loads((package / "runs/check.json").read_text(encoding="utf-8"))


def test_no_legacy_fallback(package):
    assert portable_entry.main() == 1
    assert check(package) == dict(ok=False, status="error", error="MissingConfig")
    assert blue._config() == package / ".local/ssh.json"
    assert os.environ["SKYDIVE_REQUIRE_FIFO"] == "1"
    assert not {"LIVE_KEY", "LIVE_RELAY", "LIVENET_LIB", "SKYDIVE_SERVER",
                "BLUE_CONFIG", "SKYDIVE_PROFILE"}.intersection(os.environ)
    windows.connect.assert_not_called()


def test_offline_demo_cannot_fall_through_to_live_startup(package, monkeypatch):
    entry = SimpleNamespace(show=Mock(return_value=0))
    monkeypatch.setitem(sys.modules, "client.demo", entry)
    monkeypatch.setattr(windows.sites, "Book", Mock(side_effect=AssertionError("profile lookup")))
    for run in (portable_entry.main, windows.main):
        monkeypatch.setattr(sys, "argv", ["Skydive.exe", "--offline-demo"])
        assert run() == 0
    assert entry.show.call_count == 2
    monkeypatch.setattr(sys, "argv", ["Skydive.exe", "--offline-demo", "--mic"])
    assert portable_entry.main() == 1
    with pytest.raises(SystemExit):
        windows.main()
    windows.connect.assert_not_called()
    assert not (package / "runs").exists()


@pytest.mark.parametrize("malformed", ["bad json", "{}", '{"default_server":"invalid"}'])
def test_invalid_profile_never_connects(package, malformed):
    (package / ".local/ssh.json").write_text(malformed)
    assert portable_entry.main() == 1
    assert check(package)["error"] == "SSHConfigError"
    windows.connect.assert_not_called()


@pytest.mark.parametrize("args", [
    [], ["--standby"], ["--mic"], ["--gui", "--task", "打开浏览器", "--hwnd", "0x1234",
                                  "--activate", "--out", "我的 日志", "--timeout", "10"],
])
def test_client_args_and_relative_paths(package, monkeypatch, args):
    local = package / ".local"
    (local / "ssh.json").write_text(json.dumps(portable.EXAMPLE))
    monkeypatch.setattr(sys, "argv", ["Skydive.exe", *args])
    entry = SimpleNamespace(main=Mock(return_value=0))
    monkeypatch.setitem(sys.modules, "client.__main__", entry)
    assert portable_entry.main() == 0
    entry.main.assert_called_once_with(args, server="yellow")
    inventory, target = blue.endpoint("yellow")
    assert Path(inventory["known_hosts_path"]) == local / "known_hosts"
    assert Path(target["private_key_path"]) == local / "id_ed25519"


@pytest.mark.parametrize("code,status,message", [
    (0, "ready", "Loaded qwen4 RTT (ms) 1.1 units [1280, 736]"),
    (3, "busy", "Service busy"),
])
def test_check_result(package, monkeypatch, code, status, message):
    def probe():
        print(message)
        return code

    (package / ".local/ssh.json").write_text(json.dumps(portable.EXAMPLE))
    monkeypatch.setattr(windows, "main", probe)
    assert portable_entry.main() == code
    assert check(package) == dict(ok=not code, status=status, message=message)


def test_check_failure_omits_secret_details(package, monkeypatch):
    (package / ".local/ssh.json").write_text(json.dumps(portable.EXAMPLE))
    monkeypatch.setattr(windows, "main", Mock(side_effect=RuntimeError("sensitive")))
    assert portable_entry.main() == 1
    assert check(package) == dict(ok=False, status="error", error="RuntimeError")


@pytest.mark.parametrize("filename,content", [
    (".local/ssh.json", "{}"), (".local/known_hosts", "host"), ("runs/session.json", "data"),
    ("runtime/log.txt", "-----BEGIN OPENSSH PRIVATE KEY-----"),
    ("runtime/binary.dll", str(portable.ROOT)), ("../escape", ""),
])
def test_public_release_refuses_accidental_private_data(filename, content):
    with zipfile.ZipFile(io.BytesIO(), "w") as archive:
        archive.writestr("Skydive/.local/ssh.example.json", json.dumps(portable.EXAMPLE))
        portable.verify_contents(archive)
        archive.writestr("Skydive/" + filename, content)
        with pytest.raises(ValueError):
            portable.verify_contents(archive)




def test_diagnostic_launcher_cannot_start_a_session(package, monkeypatch):
    start = Mock(side_effect=AssertionError("Unexpected startup"))
    monkeypatch.setattr(portable_entry, "start", start)
    name = "20261229-233108-012345abcdef"
    bad = [["--diagnose"], ["--diagnose", "--check"], ["--check", "--diagnose", name],
           ["--diagnose", name, "--mic"], ["--diagnose", ".."], ["--offline-demo", "--diagnose"]]
    for args in bad:
        monkeypatch.setattr(sys, "argv", ["Skydive.exe", *args])
        assert portable_entry.main() == 1
    folder = package / "runs" / name
    folder.mkdir(parents=True)
    (folder / "events.jsonl").write_text('{"session":"012345abcdef","kind":"open","secret":"never"}\n')
    monkeypatch.setattr(sys, "argv", ["Skydive.exe", "--diagnose", name])
    assert portable_entry.main() == 0
    assert "never" not in (folder / "diagnosis.json").read_text()
    start.assert_not_called()


@pytest.mark.parametrize("error,code", [("not_ready", "not_ready"), ("invalid_device", "invalid_device"),
                                        ("sensitive URL", "network")])
def test_check_keeps_only_known_access_denials(package, monkeypatch, error, code):
    from deploy import relay, sites

    (package / ".local/ssh.json").write_text(json.dumps(portable.EXAMPLE))
    book = Mock()
    book.selected.return_value.check.side_effect = relay.AccessError(error)
    monkeypatch.setattr(sites, "Book", Mock(return_value=book))
    assert portable_entry.main() == 1
    assert check(package) == dict(ok=False, status="error", error="AccessError", access=code)
