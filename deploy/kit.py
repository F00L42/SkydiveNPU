"""Build and verify an offline TEAM delivery. Never connect, serve or enroll.

Run from the project root in the prepared Windows x64 Python 3.12 environment.
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

from . import layout, portable, release, stage


V3 = "19e1d44f6919795d97074a03bbfa8eb57dc5095a8670d7742dede3249d09d355"
LIBRARY = "1af55d8036efe1ca2d47cd07d4b1f0b02b9db653da9392426ca3eef31c1dd0a7"
SUPPORT = ("deploy/layout.py", "deploy/provision.py", "deploy/release.py", "deploy/diagnose.py",
           "deploy/PORTABLE.md", "deploy/practice.py", "docs/Windows_Check.html",
           "docs/Offline_Upgrade.md", "docs/Team_Gateway.md", "docs/Yellow_910B4.md")
CONTENTS = (*SUPPORT, layout.SUMS_NAME, layout.SERVER_NAME, layout.CLIENT_NAME)
MANIFEST = "KIT-SHA256SUMS"


def manifest(folder):
    return "".join(f"{release.digest(folder / rel)}  {rel}\n" for rel in CONTENTS).encode("ascii")


def unpack_library(source, target):
    if source.is_symlink() or not source.is_file() or release.digest(source) != V3:
        raise ValueError("Expected the pinned stage1-910b4-v3 ARM64 service archive")
    with tarfile.open(source, "r:gz") as archive:
        member = archive.getmember("liblivenet.new")
        if not member.isfile() or not 0 < member.size <= 64 * 1024**2:
            raise ValueError("Expected the v3 transport library")
        with target.open("xb") as out, archive.extractfile(member) as src:
            shutil.copyfileobj(src, out)
    if release.digest(target) != LIBRARY:
        raise ValueError("Unexpected v3 transport library")


def check_upgrade(source, server):
    """Compare the built server with the v3 archive already pinned by unpack_library."""
    files = release.server_files(server)
    with tarfile.open(source, "r:gz") as archive:
        for name in layout.REUSED:
            entry = archive.getmember(name)
            if entry.isfile() and entry.size == len(files[name]):
                with archive.extractfile(entry) as original:
                    if original.read() == files[name]:
                        continue
            raise ValueError(f"v3 upgrade input differs: {name}. Check the revision and line endings.")


def build(source, dest):
    if Path.cwd().resolve() != portable.ROOT:
        raise ValueError("Run from the SkydiveNPU project root")
    if dest.exists() or dest.is_symlink():
        raise FileExistsError("Choose a new delivery directory")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix="build-") as work:
        lib = Path(work) / "liblivenet.new"
        unpack_library(source, lib)
        kit = Path(work) / "kit"
        for rel in SUPPORT:
            path = Path(rel)
            if path.is_symlink() or not path.resolve().is_relative_to(portable.ROOT):
                raise ValueError("Unexpected support file")
            (kit / path.parent).mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, kit / path)
        stage.bundle(kit / layout.SERVER_NAME, lib, tests=True)
        check_upgrade(source, kit / layout.SERVER_NAME)
        portable.package(kit / layout.CLIENT_NAME)
        report = release.verify(kit, write_sums=True)
        # Verify the three-file standalone checker exactly as on the Linux host.
        check = subprocess.run([sys.executable, "-I", "-S", "-B", "deploy/release.py", "--dir", "."],
                               cwd=kit, capture_output=True, check=True, timeout=90)
        if report != json.loads(check.stdout) or not report["tests"]:
            raise RuntimeError("Inconsistent release check")
        checksum = kit / MANIFEST
        with checksum.open("xb") as out:
            out.write(manifest(kit))
        report["kit_manifest"] = release.digest(checksum)
        kit.rename(dest)  # Windows refuses to replace an existing destination.
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--v3", type=Path, required=True, help="local skydive-b4-v3.tar.gz")
    p.add_argument("--out", type=Path, required=True, help="new offline delivery directory")
    args = p.parse_args()
    print(json.dumps(build(args.v3.absolute(), args.out.absolute()), indent=2))


if __name__ == "__main__":
    main()
