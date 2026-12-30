"""A package preflight has no reason to import the archives or talk to either host."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import zipfile

import pytest

from deploy import layout, release


def pe(machine=0x8664, subsystem=2):
    data = bytearray(192)
    data[:2] = b"MZ"
    data[60] = 64
    data[64:70] = b"PE\x00\x00" + machine.to_bytes(2, "little")
    data[88:90] = b"\x0b\x02"
    data[156] = subsystem
    return bytes(data)


@pytest.fixture
def files():
    server = {name: b"#!/bin/sh\n" if name.endswith(".sh") else b"data"
              for name in layout.SERVER}
    server["liblivenet.new"] = b"\x7fELF\x02\x01" + bytes(10) + b"\x03\x00\xb7\x00"
    server["server/scheduler.py"] = layout.PROTOCOL.encode()
    app = release.APP
    client = {app + f"{package}/{name}.py": b"data" for package, names in layout.MODULES.items()
              for name in names}
    client.update({"Skydive/" + name: b"public" for name in release.PUBLIC})
    client.update({
        "Skydive/Skydive.exe": pe(), "Skydive/runtime/python312.dll": pe(),
        "Skydive/Skydive-Demo.exe": pe() + "--offline-demo".encode("utf-16le"),
        release.TRANSPORT: pe(), release.ISOLATED: b"Lib\nDLLs\nLib/site-packages\napp\n",
        "Skydive/runtime/tcl/tk8.6/tk.tcl": b"",
        "Skydive/使用说明.txt": b"guide", app + "client/session.py": layout.PROTOCOL.encode(),
        app + "deploy/portable_entry.py": b"--offline-demo --diagnose",
        app + "upstream/FlashCUA/live/wire.py": b"data",
        app + "upstream/FlashCUA/live/ril.py": b"data",
        app + "upstream/FlashCUA/ril/frame_codec.py": b"data",
    })
    for exe in ("Skydive.exe", "Skydive-Demo.exe"):
        client["Skydive/" + exe] += layout.client_source_tag(lambda rel: client[app + rel]).encode("utf-16le")
    return server, client


def bundle(tmp_path, files, *, duplicate=False):
    server, client = files
    with tarfile.open(tmp_path / layout.SERVER_NAME, "w:gz") as t:
        for name, data in server.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
            if duplicate:
                t.addfile(info, io.BytesIO(data))
    with zipfile.ZipFile(tmp_path / layout.CLIENT_NAME, "w") as z:
        for name, data in client.items():
            z.writestr(name, data)


@pytest.mark.parametrize("tests", [True, False])
def test_roundtrip_and_preinstalled_dependencies(files, tmp_path, tests):
    if tests:
        files[0].update(dict.fromkeys(layout.TESTS, b"test\n"))
    bundle(tmp_path, files)
    result = release.verify(tmp_path, write_sums=True)
    assert result["tests"] is tests
    assert result["client_source"].startswith("src-") and len(result["client_source"]) == 16
    sums = tmp_path / layout.SUMS_NAME
    original = sums.read_bytes()
    assert b"\r" not in original and len(original.splitlines()) == 2
    with pytest.raises(FileExistsError):
        release.verify(tmp_path, write_sums=True)
    assert original == sums.read_bytes() and result == release.verify(tmp_path)
    root = tmp_path / "installed"
    for name in layout.REUSED:
        target = root / ("liblivenet.so" if name == "liblivenet.new" else name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(files[0][name])
    assert release.verify(tmp_path, existing=root)["existing_checked"]
    incoming = root / "liblivenet.new"
    incoming.write_bytes(b"pending")
    with pytest.raises(ValueError, match="pending"):
        release.verify(tmp_path, existing=root)
    incoming.unlink()
    (root / "liblivenet.so").write_bytes(b"unexpected")
    with pytest.raises(ValueError, match="liblivenet.so"):
        release.verify(tmp_path, existing=root)
    with (tmp_path / layout.CLIENT_NAME).open("ab") as f:
        f.write(b"damaged")
    with pytest.raises(ValueError, match="Checksum"):
        release.verify(tmp_path)


@pytest.mark.parametrize("member,payload", [
    ("server/scheduler.py", b"fifo-v2"), ("liblivenet.new", b"MZ"),
    ("deploy/service.sh", b"#!/bin/sh\r\n"), (layout.TESTS[0], b"partial"),
    ("unexpected.pem", b"private"), ("server/live.py", b"-----BEGIN EC PRIVATE KEY-----\n"),
    ("../config", b"escape"), ("server/model.py", None),
])
def test_bad_server_fails_before_publishing(tmp_path, files, member, payload):
    if payload is None:
        del files[0][member]
    else:
        files[0][member] = payload
    bundle(tmp_path, files)
    with pytest.raises(release.InvalidPair):
        release.verify(tmp_path, write_sums=True)
    assert not (tmp_path / layout.SUMS_NAME).exists()


def test_duplicate_tar_member(tmp_path, files):
    bundle(tmp_path, files, duplicate=True)
    with pytest.raises(release.InvalidPair):
        release.verify(tmp_path, write_sums=True)


@pytest.mark.parametrize("member,payload", [
    ("Skydive/Skydive.exe", pe(subsystem=3)), ("Skydive/runtime/python312.dll", b"MZ"),
    ("Skydive/Skydive-Demo.exe", None), ("Skydive/Skydive-Demo.exe", pe()),
    (release.APP + "client/strip.py", b"mixed client version"),
    (release.TRANSPORT, pe(machine=0xAA64)), (release.ISOLATED, b"app\nimport site\n"),
    (release.APP + "deploy/portable_entry.py", b"old"), (release.APP + "client/session.py", b"fifo-v2"),
    (release.APP + "deploy/portable_entry.py", b"--offline-demo"),
    (release.APP + "deploy/diagnose.py", b"old"),
    (release.APP + "deploy/relay.py", b"mismatch"), (release.APP + "client/strip.py", None),
    ("Skydive/.local/ssh.json", b"private"), ("Skydive/.local/grant.json", b"device"),
    ("Skydive/runs/report.txt", b"logs"), ("Skydive/runtime/Lib/dev.pth", b"path"),
    ("Skydive/runtime/Lib/fake.py", b"-----BEGIN PRIVATE KEY-----\n"),
    ("Skydive/runtime/app/extra.py", b"x"), ("Skydive/skydive.exe", pe()),
])
def test_stale_malformed_or_personalized_windows_bundle(tmp_path, files, member, payload):
    if payload is None:
        del files[1][member]
    else:
        files[1][member] = payload
    bundle(tmp_path, files)
    with pytest.raises(release.InvalidPair):
        release.verify(tmp_path, write_sums=True)
    assert not (tmp_path / layout.SUMS_NAME).exists()


def test_isolated_cli_returns_json_and_does_not_echo_input(tmp_path, files):
    bundle(tmp_path, files)
    cmd = [sys.executable, "-I", "-S", str(Path(release.__file__).resolve()), "--dir", str(tmp_path)]
    ok = subprocess.run([*cmd, "--write-sums"], capture_output=True, cwd=tmp_path)
    assert ok.returncode == 0 and json.loads(ok.stdout)["ok"]
    sums = tmp_path / layout.SUMS_NAME
    for bad in (b"", sums.read_bytes() * 2, b"a" * 64 + b"  ../../secret"):
        sums.write_bytes(bad)
        result = subprocess.run(cmd, capture_output=True, cwd=tmp_path)
        assert result.returncode == 1 and not json.loads(result.stdout)["ok"]
        assert b"secret" not in result.stdout and not result.stderr


def delivery(tmp_path, files):
    from deploy import kit

    base = tmp_path/"kit"
    base.mkdir()
    files[0].update({name: b"offline tests" for name in layout.TESTS})
    bundle(base, files)
    release.verify(base, write_sums=True)
    for name in kit.SUPPORT:
        path = base/name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(name.encode())
    (base/kit.MANIFEST).write_bytes(kit.manifest(base))
    return base


def test_transfer_includes_only_verified_public_files(tmp_path, files, monkeypatch):
    from deploy import kit, transfer

    source = delivery(tmp_path, files)
    (source/"invite").write_text("fake canary")
    (source/"docs"/"scratch").write_text("fake canary")
    dest = tmp_path/"交付.zip"
    a = transfer.package(source, dest)
    assert a == transfer.package(source, tmp_path/"repeat.zip")
    assert a["kit_manifest"] == release.digest(source/kit.MANIFEST)
    with zipfile.ZipFile(dest) as z:
        assert z.namelist() == ["team/"+rel for rel in (*kit.CONTENTS, kit.MANIFEST)]
        assert all(z.read("team/"+rel) == (source/rel).read_bytes()
                   for rel in (*kit.CONTENTS, kit.MANIFEST))
        z.extractall(tmp_path/"unpack")
    assert transfer.check((tmp_path/"unpack"/"team").resolve()) == kit.manifest(source)
    monkeypatch.chdir(tmp_path)
    assert transfer.check(Path("unpack/team")) == kit.manifest(source)
    with pytest.raises(FileExistsError):
        transfer.package(source, dest)
    assert release.digest(dest) == a["sha256"]


@pytest.mark.parametrize("broken", ["guide", "archive", "extra", "changed"])
def test_transfer_rejects_mismatch_before_publishing(tmp_path, files, monkeypatch, broken):
    from deploy import kit, transfer

    source = delivery(tmp_path, files)
    if broken == "guide":
        (source/"deploy"/"PORTABLE.md").write_bytes(b"changed")
    elif broken == "archive":
        (source/layout.CLIENT_NAME).write_bytes(b"damaged")
        (source/kit.MANIFEST).write_bytes(kit.manifest(source))
    elif broken == "extra":
        with (source/kit.MANIFEST).open("ab") as f:
            f.write(b"0"*64 + b"  ../invite\n")
    else:
        check = transfer.check

        def modified(path):
            previous = check(path)
            (source/"deploy"/"PORTABLE.md").write_bytes(b"changed")
            return previous

        monkeypatch.setattr(transfer, "check", modified)
    dest = tmp_path/"deliver.zip"
    with pytest.raises(ValueError):
        transfer.package(source, dest)
    assert not dest.exists()
