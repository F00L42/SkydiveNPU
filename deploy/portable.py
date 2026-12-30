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

from .layout import MODULES, client_source_tag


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


def resources(binary, demo, env, *, display=False):
    """Embed the same icon as the title bar and a distinct Explorer description."""
    from client.panel_widgets import app_icon

    rc, ico, res = (binary.with_suffix(ext) for ext in (".rc", ".ico", ".res"))
    desc = "SkydiveNPU 离线演示" if demo else "SkydiveNPU 桌面助手"
    if display:
        from bench.display_probe import display_icon
        desc = "SkydiveNPU 显示自检"
        icon = display_icon()
    else:
        icon = app_icon(demo)
    tag = client_source_tag(lambda rel: (ROOT / rel).read_bytes())
    icon.save(ico, sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
    rc.write_text(f'''1 ICON "{ico.name}"
1 VERSIONINFO
FILEOS 0x40004
FILETYPE 1
BEGIN
  BLOCK "StringFileInfo"
  BEGIN
    BLOCK "080404b0"
    BEGIN
      VALUE "FileDescription", "{desc}"
      VALUE "FileVersion", "{tag}"
      VALUE "ProductName", "SkydiveNPU"
      VALUE "OriginalFilename", "{binary.name}"
    END
  END
  BLOCK "VarFileInfo"
  BEGIN
    VALUE "Translation", 0x0804, 1200
  END
END
''', encoding="utf8")
    subprocess.run([TOOLS / "zig/ziglang/zig.exe", "rc", "/c", "65001", "/l", "804",
                    "/x", rc.name, res.name], cwd=binary.parent, env=env, check=True)
    return res


def launcher(work, *, pilot=False, demo=False, display=False):
    if sum((pilot, demo, display)) > 1:
        raise ValueError("Choose one launcher")
    binary = work / ("Pilot.exe" if pilot else "Skydive-Demo.exe" if demo else "Skydive.exe")
    if display:
        binary = work / "Skydive-Display.exe"
    flags = ["-DSKYDIVE_PILOT", "-Wl,--subsystem,console"] if pilot else ["-Wl,--subsystem,windows"]
    env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(TOOLS / "zig-cache"),
               ZIG_LOCAL_CACHE_DIR=str(work.resolve()))
    if demo:
        flags.append("-DSKYDIVE_DEMO")
    if display:
        flags.append("-DSKYDIVE_DISPLAY")
    if not pilot:
        flags.append(resources(binary, demo, env, display=display))
    subprocess.run([TOOLS / "zig/ziglang/zig.exe", "cc", "-target", "x86_64-windows-gnu",
                    "-Os", "-s", "-municode", *flags,
                    ROOT / "deploy/portable.c", "-o", binary, "-luser32", "-lshell32"],
                   check=True, env=env)
    data = binary.read_bytes()
    nt = struct.unpack_from("<I", data, 60)[0]
    if struct.unpack_from("<H", data, nt + 24 + 68)[0] != (3 if pilot else 2):
        raise ValueError("Unexpected executable subsystem")
    return binary


def python_files(*, stdlib_only=False):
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
    if stdlib_only:
        return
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


def store(z, target, data):
    # ZipInfo defaults to 1980-01-01, the earliest representable DOS date.
    # Do not encode local filesystem attributes or the build clock.
    entry = zipfile.ZipInfo((Path("Skydive") / target).as_posix())
    entry.create_system = 3
    entry.external_attr = (0o100755 if entry.filename.endswith(".exe") else 0o100644) << 16
    z.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=5)


def add(z, source, target):
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Expected a regular file: {source}")
    store(z, target, source.read_bytes())


def build(archive, exe, demo):
    if subprocess.check_output(["git", "-C", FLASH, "rev-parse", "HEAD"], text=True).strip() != REV:
        raise ValueError("Unexpected FlashCUA checkout")
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        add(z, exe, "Skydive.exe")
        add(z, demo, "Skydive-Demo.exe")
        for p, rel in python_files():
            add(z, p, Path("runtime") / rel)
        store(z, "runtime/python312._pth", "Lib\nDLLs\nLib/site-packages\napp\n")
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
        store(z, "third_party/Cargo.txt", transport_notices())
        add(z, TOOLS / "zig/ziglang/LICENSE", "third_party/Zig.txt")
        add(z, TOOLS / "zig/ziglang/lib/libc/mingw/COPYING", "third_party/MinGW.txt")
        sysroot = subprocess.check_output(
            [TOOLS / "cargo/bin/rustc.exe", "--print", "sysroot"], text=True,
            env=dict(os.environ, CARGO_HOME=str(TOOLS / "cargo"), RUSTUP_HOME=str(TOOLS / "rustup")))
        add(z, Path(sysroot.strip()) / "share/doc/rust/COPYRIGHT-library.html", "third_party/Rust.html")
        store(z, ".local/ssh.example.json", json.dumps(EXAMPLE, indent=2) + "\n")
        store(z, "使用说明.txt", "\ufeff" + (ROOT / "deploy/PORTABLE.md").read_text("utf8"))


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
    invalid = subprocess.run([home / "Skydive-Demo.exe", "--self-test"], env=env, cwd=work, timeout=10)
    if invalid.returncode != 1 or (home / "runs").exists():
        raise RuntimeError("The dedicated demo must reject all launch arguments")
    for flag, name, expected in (("--self-test", "self-test", 0), ("--check", "check", 1)):
        result = subprocess.run([home / "Skydive.exe", flag], env=env, cwd=work, timeout=35)
        report = json.loads((home / "runs" / (name + ".json")).read_text("utf8"))
        if result.returncode != expected or (expected and report.get("error") != "MissingConfig"):
            raise RuntimeError(f"{flag} failed: {report}")
        print(flag, report)
    folder = home / "runs" / "20000101-120000-012345abcdef"
    folder.mkdir()
    rows = [dict(kind=kind, session="012345abcdef", text="private-example")
            for kind in ("open", "closed")]
    (folder / "events.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf8")
    subprocess.run([home / "Skydive.exe", "--diagnose", folder.name], env=env, cwd=work,
                   check=True, timeout=35)
    text = (folder / "diagnosis.json").read_text("utf8")
    if "private-example" in text or "012345abcdef" in text or not json.loads(text)["sessions"][0]["closed"]:
        raise RuntimeError("Unexpected portable diagnosis")
    print("--diagnose OK")


def package(out):
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise ValueError("Use the project's Windows x64 Python 3.12 virtual environment")
    if out.exists() or out.is_symlink():
        raise FileExistsError("Output already exists; choose a new filename")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix="portable-") as temp:
        work = Path(temp)
        archive = work / "client.zip"
        build(archive, launcher(work), launcher(work, demo=True))
        verify(archive, work)
        archive.rename(out)
    with out.open("rb") as stream:
        print(hashlib.file_digest(stream, "sha256").hexdigest(), out.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    try:
        package(parser.parse_args().out.absolute())
    except (FileExistsError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
