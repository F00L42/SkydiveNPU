"""Exercise the offline delivery without a network, GPU, NPU or real credentials."""
import hashlib
import io
from pathlib import Path
import sys
import tarfile

import pytest

from deploy import prepare, stage, weights


def test_archive_is_allowlisted_and_self_contained(tmp_path, monkeypatch):
    monkeypatch.setattr(stage, "connect", lambda *_: pytest.fail("must be offline"))
    lib = tmp_path / "test.so"
    lib.write_bytes(b"\x7fELF\x02\x01" + bytes(10) + b"\x03\x00\xb7\x00")
    output = tmp_path / "offline.tar.gz"
    monkeypatch.setattr(sys, "argv", ["stage", "--bundle", str(output), "--lib", str(lib), "--tests"])
    assert stage.main() == 0
    with pytest.raises(FileExistsError):
        stage.main()
    with tarfile.open(output) as tar:
        names = set(tar.getnames())
        assert all(f.isfile() and not f.name.startswith("/") and ".." not in Path(f.name).parts
                   for f in tar.getmembers())
        assert {"liblivenet.new", "deploy/bootstrap.sh", "deploy/service.sh", "deploy/tunnel.py",
                "deploy/prepare.py", "deploy/provision.py", "deploy/weights.json", "deploy/asr-requirements.txt",
                "server/asr/stream.py", "server/asr/worker.py", "server/scheduler.py",
                "deploy/check_team.py", "deploy/gateway.py", "deploy/relay.py", "deploy/__init__.py",
                "server/live.py", "server/speech_prime.py",
                "server/vision_cache.py", "upstream/FlashCUA/live/session.py",
                "upstream/FlashCUA/ril/frame_codec.py", "third_party/FlashCUA/LICENSE",
                "third_party/FlashCUA/NOTICE", "tests/test_asr.py", "tests/test_admission.py"} <= names
        assert not any(p.startswith(("runs/", ".local/", "client/", "docs/")) or
                       p.endswith((".key", ".pem", "ssh.json", "blue.py", ".safetensors")) for p in names)
        assert tar.extractfile("liblivenet.new").read() == lib.read_bytes()
        for name in ("deploy/bootstrap.sh", "deploy/service.sh"):
            assert b"\r" not in tar.extractfile(name).read()
    lib.write_bytes(lib.read_bytes() + b"C:/Users/somebody/project")
    with pytest.raises(ValueError, match="personal Windows path"):
        stage.main()
    lib.write_bytes(b"MZ")
    with pytest.raises(ValueError, match="AArch64"):
        stage.build_package(io.BytesIO(), lib=lib)


def test_offline_weights_never_download(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(weights.subprocess, "run", lambda *_a, **_k: pytest.fail("network access"))
    manifest = [{"Path": "model.pt", "Size": 4, "Sha256": hashlib.sha256(b"good").hexdigest()}]
    with pytest.raises(ValueError):
        weights.fetch("owner/repo", manifest, verify_only=True)
    assert not Path("repo").exists()
    Path("repo").mkdir()
    Path("repo/model.pt").write_bytes(b"evil")
    with pytest.raises(ValueError):
        weights.fetch("owner/repo", manifest, verify_only=True)
    Path("repo/model.pt").write_bytes(b"good")
    weights.fetch("owner/repo", manifest, verify_only=True)


def test_prepare_preserves_key_and_checks_new_library_before_replacing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(prepare.os, "umask", lambda _: None)
    incoming = tmp_path / "liblivenet.new"
    ready = tmp_path / "liblivenet.so"
    ready.write_bytes(b"old")
    incoming.write_bytes(b"new")
    monkeypatch.setattr(prepare.ctypes, "CDLL", lambda path: (_ for _ in ()).throw(OSError("bad")))
    with pytest.raises(OSError):
        prepare.prepare(tmp_path)
    assert ready.read_bytes() == b"old"
    monkeypatch.setattr(prepare.ctypes, "CDLL", lambda path: None)
    prepare.prepare(tmp_path)
    assert ready.read_bytes() == b"new"
    key = (tmp_path / "live.key").read_text()
    prepare.prepare(tmp_path)
    assert len(key) == 64 and key == (tmp_path / "live.key").read_text()
    assert key not in capsys.readouterr().out
