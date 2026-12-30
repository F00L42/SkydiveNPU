"""Publish only the live runtime to the dedicated Linux workspace, via pinned SSH."""
import argparse
import gzip
import hashlib
from pathlib import Path
import re
import tarfile
import tempfile

from .blue import connect, run
from .layout import SERVER, TESTS

BASE = "/opt/skydive-stage1"
LIB = Path("upstream/rust-tools/linux-target/aarch64-unknown-linux-gnu/release/liblivenet.so")


def metadata(info):
    info.mtime = 315532800  # Same fixed date as the Windows package.
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    info.mode = 0o755 if info.name.endswith(".sh") else 0o644
    return info


def build_package(package, lib=None, tests=False):
    # Only ship known runtime files, never a workstation inventory or an SSH key.
    files = [Path(name) for name in SERVER + (TESTS if tests else ())]
    with gzip.GzipFile(filename="", mode="wb", fileobj=package, mtime=0) as compressed, \
            tarfile.open(fileobj=compressed, mode="w") as archive:
        for f in files:
            if not f.is_file() or f.is_symlink() or not f.resolve().is_relative_to(Path.cwd()):
                raise ValueError(f"Unexpected file: {f}")
            archive.add(f, arcname=f.as_posix(), recursive=False, filter=metadata)
        if lib:
            if not lib.is_file() or lib.is_symlink():
                raise ValueError(f"Build the Linux library first: {lib}")
            with lib.open("rb") as stream:
                header = stream.read(20)
            if header[:6] != b"\x7fELF\x02\x01" or header[16:20] != b"\x03\x00\xb7\x00":
                raise ValueError("Expected an AArch64 Linux shared library")
            archive.add(lib, arcname="liblivenet.new", recursive=False, filter=metadata)


def upload(ssh, lib=None, tests=False):
    with tempfile.TemporaryFile() as package:
        build_package(package, lib, tests)
        package.seek(0)
        if run(ssh, f"umask 077; mkdir -p {BASE}"):
            raise RuntimeError("Unable to create service directory")
        with ssh.open_sftp() as sftp:
            sftp.putfo(package, BASE+"/runtime.tar.gz")
    return run(ssh, f"""set -eu
umask 077
cd {BASE}
tar xzmf runtime.tar.gz
python3 deploy/prepare.py
""")


def bundle(output, library, *, tests=False):
    """Offline-only builder. No SSH inventory or default deployment target."""
    if library.is_file() and re.search(rb"(?i)[a-z]:[\\/]users[\\/]", library.read_bytes()):
        raise ValueError("Library contains a personal Windows path. Rebuild with transport/build.ps1")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile() as package:
        build_package(package, library, tests)
        package.seek(0)
        data = package.read()
    with output.open("xb") as archive:
        archive.write(data)
    print(hashlib.sha256(data).hexdigest(), output.name)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    target = p.add_mutually_exclusive_group()
    target.add_argument("--server")
    target.add_argument("--bundle", type=Path, help="write an offline runtime archive including Linux ARM64 livenet")
    p.add_argument("--lib", type=Path, nargs="?", const=LIB)
    p.add_argument("--tests", action="store_true", help="also send the Linux server and ASR tests")
    p.add_argument("--start", choices=["targets", "model", "asr"])
    p.add_argument("--tp", type=int, choices=(2, 4), default=2, help="for --start only")
    a = p.parse_args()
    if a.bundle:
        if a.start:
            p.error("--bundle cannot start a remote service")
        bundle(a.bundle, a.lib or LIB, tests=a.tests)
        return 0
    from .blue import default_server
    with connect(a.server or default_server()) as ssh:
        status = upload(ssh, a.lib, a.tests)
        if not status and a.start:
            status = run(ssh, f"cd {BASE} && TP={a.tp} bash deploy/service.sh {a.start}")
        return status


if __name__ == "__main__":
    raise SystemExit(main())
