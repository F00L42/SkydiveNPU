"""Reproduce this particular offline field handoff from its validated components.

Run on a Windows build host. The team kit, Display and Pilot were measured
independently. Never substitute a site, configured install, or evaluation run.
The guide is built afresh from the same source and evidence as the report.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import zipfile

from deploy import kit, release, transfer
from . import handbook


DISPLAY = "Skydive-Display-Windows-x64.zip"
PILOT = "Skydive-Pilot-Windows-x64.zip"
# Use the exact tools tested with this snapshot.
TOOLS = {
    DISPLAY: "1f1375cfcbb24649b77a443d4323ca5a3df104d881d859abacdc2932062ce243",
    PILOT: "c4b5eb1dc271c0b26471913f42fdb3b4a92a61092d2aec5aa53a3e3b99265768",
}
PAGES = ("Guide.html", "Display_Review.html", "Trace_Review.html", "Windows_Check.html",
         "report.html", "Examples/clients.json", "Examples/server.json")
START = "START.txt"
PREFIX = "SkydiveNPU/"
SUMS = "FIELD-SHA256SUMS"
CONTENTS = frozenset([*PAGES, *TOOLS, START, *("team/" + k for k in (*kit.CONTENTS, kit.MANIFEST))])


def sha(body):
    return hashlib.sha256(body).hexdigest()


def checked(path, expected):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected a regular input file")
    body = path.read_bytes()
    if sha(body) != expected:
        raise ValueError(f"unexpected field input: {path.name}")
    return body


def inputs(team, display, pilot, tmp):
    raw = transfer.check(team)
    package = json.loads((handbook.ROOT / "docs/evidence/offline-windows-v1.json").read_bytes())["packages"]
    if sha(raw) != package[kit.MANIFEST]:
        raise ValueError("team kit and offline results differ")
    files = {}
    for line in raw.decode("ascii").splitlines():
        name = line[66:]
        files["team/" + name] = checked(team / name, line[:64])
    files["team/" + kit.MANIFEST] = raw
    files[DISPLAY] = checked(display, TOOLS[DISPLAY])
    files[PILOT] = checked(pilot, TOOLS[PILOT])
    guide = tmp / "handbook"
    handbook.build(guide, include_report=True)
    manifest = json.loads((guide / "handbook-v1.json").read_bytes())
    if set(manifest["files"]) != set(PAGES):
        raise ValueError("unexpected guide outputs")
    files.update({name: checked(guide / name, manifest["files"][name]) for name in PAGES})
    if files["Windows_Check.html"] != files["team/docs/Windows_Check.html"]:
        raise ValueError("inconsistent practice page")
    text = Path(__file__).with_name("FIELD_START.txt").read_text("utf8")
    files[START] = (text.rstrip() + "\n").replace("\n", "\r\n").encode("utf-8-sig")
    return files


def write(archive, files):
    # No directory scans. An explicit name set is the entire field handoff.
    if set(files) != CONTENTS or not all(files.values()):
        raise ValueError("unexpected field contents")
    sums = "".join(sha(body) + "  " + name + "\n" for name, body in sorted(files.items())).encode("ascii")
    members = {**files, SUMS: sums}
    with zipfile.ZipFile(archive, "x") as z:
        for name, data in sorted(members.items()):
            item = zipfile.ZipInfo(PREFIX + name, (2026, 12, 29, 12, 22, 2))
            item.create_system = 3
            item.external_attr = 0o100644 << 16
            kind = zipfile.ZIP_STORED if name.endswith((".zip", ".gz")) else zipfile.ZIP_DEFLATED
            z.writestr(item, data, compress_type=kind, compresslevel=6)
    with zipfile.ZipFile(archive) as z:
        if z.namelist() != [PREFIX + k for k in sorted(members)]:
            raise ValueError("field file set changed")
        for name, data in members.items():
            with z.open(PREFIX + name) as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != sha(data):
                    raise ValueError("field archive verification failed")
    return sha(sums)


def package(team, display, pilot, dest):
    if dest.exists() or dest.is_symlink() or dest.suffix.lower() != ".zip":
        raise FileExistsError("choose a new ZIP destination")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix="field-") as tmp:
        source = Path(tmp) / "field.zip"
        files = inputs(team.resolve(strict=True), display, pilot, Path(tmp))
        manifest = write(source, files)
        digest = release.digest(source)
        with source.open("rb") as src, dest.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        if release.digest(dest) != digest:
            raise ValueError("field archive changed")
    return dict(files=len(CONTENTS) + 1, size_bytes=dest.stat().st_size, sha256=digest, manifest=manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--display", type=Path, required=True)
    parser.add_argument("--pilot", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    print(json.dumps(package(a.kit, a.display, a.pilot, a.out)))
