"""Build a credential-free, relocatable Windows client from the pinned environment."""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import tomllib
import zipfile


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "upstream/rust-tools"
FLASH = ROOT / "upstream/FlashCUA"
REV = "963db43d376a270ca5e14d1bdd87da684d288d15"
EXAMPLE = {
    "default_server": "yellow",
    "known_hosts_path": "known_hosts",
    "endpoints": [{
        "id": "yellow", "private_key_path": "id_ed25519",
        "entrypoint": {"host": "ssh.example.invalid", "port": 22, "username": "operator"},
    }],
}
PACKAGES = ("bcrypt", "cffi", "cryptography", "invoke", "mss", "numpy", "paramiko",
            "pillow", "pycparser", "pynacl", "typing-extensions")
MODULES = {
    "bench": ("__init__", "parallel"),
    "client": ("__init__", "__main__", "activity", "audio", "desktop", "escape",
               "guard", "panel", "panel_widgets", "reference", "session", "site_dialog"),
    "deploy": ("__init__", "blue", "portable_entry", "tunnel", "windows", "sites", "relay"),
}


def launcher(work):
    binary = work / "Skydive.exe"
    env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(TOOLS / "zig-cache"),
               ZIG_LOCAL_CACHE_DIR=str(work))
    subprocess.run([TOOLS / "zig/ziglang/zig.exe", "cc", "-target", "x86_64-windows-gnu",
                    "-Os", "-s", "-municode", "-Wl,--subsystem,windows",
                    ROOT / "deploy/portable.c", "-o", binary, "-luser32", "-lshell32"],
                   check=True, env=env)
    data = binary.read_bytes()
    nt = struct.unpack_from("<I", data, 60)[0]
    if struct.unpack_from("<H", data, nt + 24 + 68)[0] != 2:
        raise ValueError("Expected a Windows GUI executable")
    return binary


def python_files():
    """Copy runtime files only. In particular, never copy a venv or user .pth files."""
    base = Path(sys.base_prefix)
    for name in ("python312.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll",
                 "LICENSE.txt"):
        yield base / name, name
    for p in sorted((base / "DLLs").iterdir()):
        if p.suffix in (".dll", ".pyd") and "test" not in p.stem:
            yield p, p.relative_to(base)
    for p in sorted((base / "Lib").rglob("*.py")):
        if not set(p.relative_to(base).parts).intersection(
                {"site-packages", "idlelib", "ensurepip", "venv", "test", "tests", "turtledemo"}):
            yield p, p.relative_to(base)
    for name in ("tcl8", "tcl8.6", "tk8.6"):
        for p in sorted((base / "tcl" / name).rglob("*")):
            if p.is_file() and "demos" not in p.parts and p.suffix != ".sh":
                yield p, p.relative_to(base)
    lock = dict(line.split("==") for line in (ROOT / "requirements-win.lock").read_text().splitlines())
    for name in PACKAGES:
        package = importlib.metadata.distribution(name)
        if package.version != lock[name]:
            raise ValueError(f"Unexpected {name} version. Run setup.ps1 -RuntimeOnly first")
        for rel in package.files:
            if ".." in rel.parts or rel.is_absolute() or set(rel.parts) & {"tests", "test"}:
                continue
            if (rel.suffix in (".py", ".pyd", ".dll") or rel.name == "METADATA"
                    or "licenses" in rel.parts or rel.name.lower().startswith(("license", "copying", "notice"))):
                yield rel.locate(), Path("Lib/site-packages") / rel


def transport_notices():
    """Collect the licenses in the local Cargo source cache for the Windows lockfile."""
    packages = tomllib.loads((TOOLS / "win-src/Cargo.lock").read_text())["package"]
    lines = []
    for package in packages:
        if "source" not in package:
            continue
        name = f"{package['name']}-{package['version']}"
        source = next((TOOLS / "cargo/registry/src").glob("*/" + name), None)
        if not source:  # cargo doesn't fetch every target in the lockfile
            continue
        info = tomllib.loads((source / "Cargo.toml").read_text())["package"]
        lines.append(f"{name} ({info.get('license', '')}) {info.get('repository', '')}")
        for p in sorted(source.iterdir()):
            if p.is_file() and p.name.lower().startswith(("license", "copying", "notice", "copyright")):
                lines.append(p.read_text("utf8", errors="replace"))
    if not lines:
        raise RuntimeError("Missing Cargo source cache. Run transport/build.ps1 -Bootstrap")
    return "\n".join(lines)


def add(z, source, target):
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Expected a regular file: {source}")
    z.write(source, str(Path("Skydive") / target))


def build(archive, exe):
    if subprocess.check_output(["git", "-C", FLASH, "rev-parse", "HEAD"], text=True).strip() != REV:
        raise ValueError("Unexpected FlashCUA checkout")
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        add(z, exe, "Skydive.exe")
        for p, rel in python_files():
            add(z, p, Path("runtime") / rel)
        z.writestr("Skydive/runtime/python312._pth", "Lib\nDLLs\nLib/site-packages\napp\n")
        app = Path("runtime/app")
        for package, modules in MODULES.items():
            for module in modules:
                rel = Path(package) / (module + ".py")
                add(z, ROOT / rel, app / rel)
        for name in ("live/wire.py", "live/ril.py", "ril/frame_codec.py"):
            add(z, FLASH / name, app / "upstream/FlashCUA" / name)
        add(z, TOOLS / "win-target/release/livenet.dll",
            app / "upstream/FlashCUA/live/net/target/release/livenet.dll")
        for name in ("third_party/FlashCUA/LICENSE", "third_party/FlashCUA/NOTICE",
                     "third_party/README.md", "transport/windows.patch"):
            add(z, ROOT / name, name)
        z.writestr("Skydive/third_party/Cargo.txt", transport_notices())
        add(z, TOOLS / "zig/ziglang/LICENSE", "third_party/Zig.txt")
        add(z, TOOLS / "zig/ziglang/lib/libc/mingw/COPYING", "third_party/MinGW.txt")
        sysroot = subprocess.check_output(
            [TOOLS / "cargo/bin/rustc.exe", "--print", "sysroot"], text=True,
            env=dict(os.environ, CARGO_HOME=str(TOOLS / "cargo"), RUSTUP_HOME=str(TOOLS / "rustup")))
        add(z, Path(sysroot.strip()) / "share/doc/rust/COPYRIGHT-library.html", "third_party/Rust.html")
        z.writestr("Skydive/.local/ssh.example.json", json.dumps(EXAMPLE, indent=2) + "\n")
        z.writestr("Skydive/使用说明.txt", "\ufeff" + (ROOT / "deploy/PORTABLE.md").read_text("utf8"))


def verify_contents(z):
    names = set()
    forbidden = [path.encode(enc).lower() for p in (ROOT, Path.home())
                 for path in (str(p), p.as_posix()) for enc in ("utf-8", "utf-16-le")]
    for name in z.namelist():
        key = name.lower()
        if (key in names or not name.startswith("Skydive/") or "\\" in name or ".." in Path(name).parts
                or key.startswith("skydive/runs/") or key.endswith((".pem", ".key", ".pfx", ".pyc"))
                or key.startswith("skydive/.local/") and name != "Skydive/.local/ssh.example.json"):
            raise ValueError(f"Unexpected package member: {name}")
        names.add(key)
        data = z.read(name)
        if re.search(rb"(?m)^-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----", data):
            raise ValueError(f"Private key in {name}")
        lowered = data.lower()
        if any(p in lowered for p in forbidden):
            raise ValueError(f"Personal build path in {name}. Rebuild with transport/build.ps1")


def verify(archive, work):
    unpack = work / "移动测试 With Spaces"
    with zipfile.ZipFile(archive) as z:
        verify_contents(z)
        z.extractall(unpack)
    home = unpack / "Skydive"
    # Run with hostile inherited defaults, without any credentials or network.
    env = dict(os.environ, PYTHONHOME="invalid", PYTHONPATH="invalid",
               SKYDIVE_CONFIG="invalid", SKYDIVE_SERVER="invalid", TCL_LIBRARY="invalid")
    for flag, name, expected in (("--self-test", "self-test", 0), ("--check", "check", 1)):
        result = subprocess.run([home / "Skydive.exe", flag], env=env, cwd=work, timeout=35)
        report = json.loads((home / "runs" / (name + ".json")).read_text("utf8"))
        if result.returncode != expected or (expected and report.get("error") != "MissingConfig"):
            raise RuntimeError(f"{flag} failed: {report}")
        print(flag, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out.resolve()
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        parser.error("Use the project's Windows x64 Python 3.12 virtual environment")
    if out.exists():
        parser.error("Output already exists; choose a new filename")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix="portable-") as temp:
        work = Path(temp)
        archive = work / "client.zip"
        build(archive, launcher(work))
        verify(archive, work)
        archive.rename(out)
    with out.open("rb") as stream:
        print(hashlib.file_digest(stream, "sha256").hexdigest(), out.name)


if __name__ == "__main__":
    main()
