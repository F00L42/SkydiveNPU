"""Offline package paths and reproducibility. Do not require a compiler or v3."""

import hashlib
import io
import os
from pathlib import Path
import tarfile
import zipfile

import pytest

from deploy import kit, portable, release, stage


def test_library_is_pinned_before_use(tmp_path, monkeypatch):
    source = tmp_path / "archive"
    target = tmp_path / "lib"
    with tarfile.open(source, mode="w:gz") as tar:
        for name in ["liblivenet.new", "other"]:
            item = tarfile.TarInfo(name)
            item.size = len(name)
            tar.addfile(item, io.BytesIO(name.encode()))
    with pytest.raises(ValueError, match="pinned"):
        kit.unpack_library(source, target)
    assert not target.exists()
    monkeypatch.setattr(kit, "V3", release.digest(source))
    monkeypatch.setattr(kit, "LIBRARY", hashlib.sha256(b"liblivenet.new").hexdigest())
    kit.unpack_library(source, target)
    assert target.read_bytes() == b"liblivenet.new" and not (tmp_path / "other").exists()
    with pytest.raises(FileExistsError):
        kit.unpack_library(source, target)
    with pytest.raises(FileExistsError):
        kit.build(source, tmp_path)


def test_identical_contents_ignore_host_paths_and_timestamps(tmp_path):
    outputs = []
    for i in (0, 1):
        source = tmp_path / f"file-{i}"
        source.write_bytes(b"\x7fELF\x02\x01" + bytes(10) + b"\x03\x00\xb7\x00")
        os.utime(source, (1000000000+i*60, 1000000000+i*60))
        windows = io.BytesIO()
        with zipfile.ZipFile(windows, "w") as z:
            portable.add(z, source, "runtime/sample.dll")
            portable.store(z, "使用说明.txt", "短说明")
        linux = io.BytesIO()
        stage.build_package(linux, source, tests=True)
        outputs.append((windows.getvalue(), linux.getvalue()))
    assert outputs[0] == outputs[1]


def test_upgrade_checks_packaged_bytes_including_line_endings(tmp_path, monkeypatch):
    previous = tmp_path / "v3.tar.gz"
    server = tmp_path / "team.tar.gz"
    prompt = "upstream/FlashCUA/live/prompt.txt"
    inputs = {p: p.encode("ascii") + b"\r\n" for p in kit.layout.REUSED}
    with tarfile.open(previous, "w:gz") as archive:
        for path, data in inputs.items():
            item = tarfile.TarInfo(path)
            item.size = len(data)
            archive.addfile(item, io.BytesIO(data))
    current = dict(inputs)
    monkeypatch.setattr(release, "server_files", lambda path: current if path == server else {})
    kit.check_upgrade(previous, server)
    for name in inputs:
        current[name] = b"x" * len(inputs[name])
        with pytest.raises(ValueError, match="v3 upgrade input differs") as error:
            kit.check_upgrade(previous, server)
        assert name in str(error.value)
        current[name] = inputs[name]
    current[prompt] = current[prompt].replace(b"\r\n", b"\n")
    with pytest.raises(ValueError, match="prompt.txt"):
        kit.check_upgrade(previous, server)


def test_support_includes_isolated_checker_and_no_private_roots():
    assert {"deploy/release.py", "deploy/provision.py", "deploy/layout.py",
            "deploy/practice.py", "docs/Windows_Check.html"} <= set(kit.SUPPORT)
    assert all(Path(name).is_file() and name.startswith(("docs/", "deploy/"))
               and not set(Path(name).parts) & {"runs", ".local", ".."}
               for name in kit.SUPPORT)


def test_failed_build_leaves_no_delivery(tmp_path, monkeypatch):
    def fail(lib, temporary):
        temporary.write_bytes(b"test")
        raise ValueError("invalid input")
    monkeypatch.setattr(kit, "unpack_library", fail)
    with pytest.raises(ValueError, match="invalid input"):
        kit.build(tmp_path / "invalid", tmp_path / "out")
    assert not list(tmp_path.iterdir())
