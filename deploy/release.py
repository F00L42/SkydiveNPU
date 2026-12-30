"""Check the *unconfigured* Windows and ARM64 archives offline, without extracting them.

Run only from a trusted source tree. A checksum list detects a damaged copy;
authenticate the list independently before installing either archive.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import tarfile
import zipfile
import zlib

if __package__:
    from . import layout
    from .provision import validate_client
else:  # python3 -I -S deploy/release.py, standard library only
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import layout
    from provision import validate_client


APP = "Skydive/runtime/app/"
TRANSPORT = APP + "upstream/FlashCUA/live/net/target/release/livenet.dll"
ISOLATED = "Skydive/runtime/python312._pth"
FILES = (layout.SERVER_NAME, layout.CLIENT_NAME)
PRIVATE_KEY = re.compile(rb"(?m)^-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")
RUNTIME_DIRS = ("Skydive/runtime/DLLs/", "Skydive/runtime/Lib/", "Skydive/runtime/tcl/")
PUBLIC = ("runtime/python3.dll", "runtime/vcruntime140.dll", "runtime/vcruntime140_1.dll",
          "runtime/LICENSE.txt", "third_party/FlashCUA/LICENSE", "third_party/FlashCUA/NOTICE",
          "third_party/README.md", "third_party/Cargo.txt", "third_party/Zig.txt",
          "third_party/MinGW.txt", "third_party/Rust.html", "transport/windows.patch",
          ".local/ssh.example.json")


class InvalidPair(ValueError):
    """A message safe to include in operator output."""


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def checksum_list(path):
    expected = {}
    for line in path.read_text("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match or match[2] not in FILES or match[2] in expected:
            raise InvalidPair("Unexpected checksum entry")
        expected[match[2]] = match[1]
    if expected.keys() != set(FILES):
        raise InvalidPair("Missing checksum")
    return expected


def server_files(path):
    required = set(layout.SERVER) | {"liblivenet.new"}
    allowed = required | set(layout.TESTS)
    files = {}
    size = 0
    with tarfile.open(path, mode="r|gz") as archive:
        for f in archive:
            size += f.size
            if (not f.isfile() or f.name not in allowed or f.name in files or
                    not 0 <= f.size <= 64 * 1024**2 or size > 128 * 1024**2 or f.mode & 0o6000):
                raise InvalidPair("Unexpected ARM64 archive member")
            data = archive.extractfile(f).read()
            if PRIVATE_KEY.search(data):
                raise InvalidPair("Private key in server bundle")
            if f.name.endswith(".sh") and (not data.startswith(b"#!") or b"\r" in data):
                raise InvalidPair("Expected Linux shell scripts with LF line endings")
            files[f.name] = data
    if files.keys() not in (required, allowed):
        raise InvalidPair("ARM64 archive is missing runtime files or part of the test set")
    lib = files["liblivenet.new"]
    if lib[:6] != b"\x7fELF\x02\x01" or lib[16:20] != b"\x03\x00\xb7\x00":
        raise InvalidPair("Expected a little-endian AArch64 shared library")
    if layout.PROTOCOL.encode() not in files["server/scheduler.py"]:
        raise InvalidPair("Missing TEAM scheduler")
    return files


def check_pe(data, *, gui=False):
    """Check the COFF machine, PE32+ header and the launcher's GUI subsystem."""
    i = int.from_bytes(data[60:64], "little")
    if (data[:2] != b"MZ" or i < 64 or i + 94 > len(data)
            or data[i:i + 6] != b"PE\x00\x00\x64\x86"
            or data[i + 24:i + 26] != b"\x0b\x02"
            or gui and struct.unpack_from("<H", data, i + 24 + 68)[0] != 2):
        raise InvalidPair("Expected an x64 Windows runtime with a GUI launcher")


def windows_files(path, server):
    try:
        validate_client(path)
    except ValueError:
        raise InvalidPair("Expected the original, unconfigured Windows ZIP") from None
    required = {APP + f"{package}/{name}.py" for package, names in layout.MODULES.items()
                for name in names}
    required.update(("Skydive/Skydive.exe", "Skydive/Skydive-Demo.exe", "Skydive/runtime/python312.dll", TRANSPORT,
                     ISOLATED, "Skydive/runtime/tcl/tk8.6/tk.tcl", "Skydive/使用说明.txt",
                     APP + "upstream/FlashCUA/live/ril.py", APP + "upstream/FlashCUA/ril/frame_codec.py"))
    required.update(APP + name for name in layout.SHARED)
    required.update("Skydive/" + name for name in PUBLIC)
    with zipfile.ZipFile(path) as z:
        if not required.issubset(z.namelist()):
            raise InvalidPair("Incomplete Windows runtime or pre-upgrade ZIP")
        if (sum(f.file_size for f in z.infolist()) > 512 * 1024**2 or
                any(f.file_size > 64 * 1024**2 for f in z.infolist())):
            raise InvalidPair("Unexpected Windows runtime size")
        tag = layout.client_source_tag(lambda rel: z.read(APP + rel))
        for entry in z.infolist():
            member = entry.filename
            key = member.casefold()
            if (member not in required and not member.startswith(RUNTIME_DIRS)
                    or key.endswith((".key", ".pem", ".pfx", ".pyc", ".pth"))
                    or entry.flag_bits & 1):
                raise InvalidPair("Unexpected Windows runtime member")
            data = z.read(entry)
            if PRIVATE_KEY.search(data):
                raise InvalidPair("Private key in Windows runtime")
            if member in (TRANSPORT, "Skydive/Skydive.exe", "Skydive/Skydive-Demo.exe",
                          "Skydive/runtime/python312.dll"):
                check_pe(data, gui=member.endswith(".exe"))
            if member == "Skydive/Skydive-Demo.exe" and "--offline-demo".encode("utf-16le") not in data:
                raise InvalidPair("Expected the dedicated offline launcher")
            if member.endswith(".exe") and tag.encode("utf-16le") not in data:
                raise InvalidPair("Windows launcher and client source differ")
            if member == ISOLATED and data.splitlines() != [b"Lib", b"DLLs", b"Lib/site-packages", b"app"]:
                raise InvalidPair("Unexpected Python search path")
            if member == APP + "client/session.py" and layout.PROTOCOL.encode() not in data:
                raise InvalidPair("Missing TEAM client handshake")
            if member == APP + "deploy/portable_entry.py" and (
                    b"--offline-demo" not in data or b"--diagnose" not in data):
                raise InvalidPair("Missing offline demo or diagnostics")
            if member.startswith(APP) and member[len(APP):] in layout.SHARED:
                if data != server[member[len(APP):]]:
                    raise InvalidPair("Shared wire or gateway files differ between builds")
    return tag


def compare(root, files):
    # prepare.py promotes an incoming library if one is still present.
    # It must not silently undo the successful check of the installed .so.
    if (root / "liblivenet.new").exists() or (root / "liblivenet.new").is_symlink():
        raise InvalidPair("Check pending liblivenet.new before upgrading")
    for name in layout.REUSED:
        target = "liblivenet.so" if name == "liblivenet.new" else name
        current = root / target
        if (not current.is_file() or current.is_symlink()
                or digest(current) != hashlib.sha256(files[name]).hexdigest()):
            raise InvalidPair(f"Check the deployed copy of {target} before upgrading")


def verify(folder, *, write_sums=False, existing=None):
    sums = folder / layout.SUMS_NAME
    if write_sums and existing is not None:
        raise InvalidPair("Only the build host should write checksums")
    check = FILES if write_sums else (*FILES, layout.SUMS_NAME)
    if any((folder / name).is_symlink() or not (folder / name).is_file() for name in check):
        raise InvalidPair("Expected regular release files")
    actual = {name: digest(folder / name) for name in FILES}
    if not write_sums and checksum_list(sums) != actual:
        raise InvalidPair("Checksum mismatch")
    files = server_files(folder / layout.SERVER_NAME)
    tag = windows_files(folder / layout.CLIENT_NAME, files)
    if existing is not None:
        compare(existing, files)
    if write_sums:
        with sums.open("x", encoding="ascii", newline="\n") as stream:
            for name in FILES:
                stream.write(f"{actual[name]}  {name}\n")
    return dict(ok=True, sha256=actual, admission=layout.PROTOCOL, client_source=tag,
                server="linux-aarch64", client="windows-x64", shared=list(layout.SHARED),
                tests=all(name in files for name in layout.TESTS), existing_checked=existing is not None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, required=True, help="folder containing both base packages")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write-sums", action="store_true", help="build host only, never overwrite a list")
    mode.add_argument("--existing", type=Path, help="also compare unchanged files on the upgrade host")
    a = parser.parse_args()
    try:
        result = verify(a.dir, write_sums=a.write_sums, existing=a.existing)
    except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile,
            RuntimeError, EOFError, zlib.error, struct.error) as exc:
        # Never include local paths, profile fields, payloads or arbitrary exception text.
        error = str(exc) if isinstance(exc, InvalidPair) else type(exc).__name__
        result = dict(ok=False, error=error)
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
