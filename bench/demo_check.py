"""Smoke-test a trusted Windows base ZIP on a private, non-input desktop.

Only launch the isolated --offline-demo or display check. Never switch the interactive desktop,
capture it, send input or use an existing user's profile. This checks startup
and shutdown, not rendering or device isolation (covered by separate tests).
"""
import argparse
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import uuid
import zipfile

from deploy.provision import validate_client


class Startup(C.Structure):
    _fields_ = [
        ("cb", W.DWORD), ("reserved", W.LPWSTR), ("desktop", W.LPWSTR), ("title", W.LPWSTR),
        ("geometry", W.DWORD * 7), ("flags", W.DWORD), ("show", W.WORD), ("size", W.WORD),
        ("reserved2", C.c_void_p),
        ("stdin", W.HANDLE), ("stdout", W.HANDLE), ("stderr", W.HANDLE),
    ]


class Process(C.Structure):
    _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]


def call(dll, name, returns, *args):
    fn = getattr(dll, name)
    fn.argtypes, fn.restype = args, returns
    return fn


def require(value):
    if not value:
        raise C.WinError(C.get_last_error())
    return value


def smoke(exe):
    if exe.name not in ("Skydive.exe", "Skydive-Demo.exe", "Skydive-Display.exe"):
        raise ValueError("Expected a trusted offline launcher")
    expected = "SkydiveNPU · 显示自检" if exe.name == "Skydive-Display.exe" else "离线演示 · 仅模拟操作"
    args = ["--offline-demo"] if exe.name == "Skydive.exe" else []
    user, system = (C.WinDLL(lib, use_last_error=True) for lib in ("user32", "kernel32"))
    desk = call(user, "CreateDesktopW", W.HANDLE, W.LPCWSTR, W.LPCWSTR, C.c_void_p, W.DWORD,
                W.DWORD, C.c_void_p)
    release = call(user, "CloseDesktop", W.BOOL, W.HANDLE)
    foreground = call(user, "GetForegroundWindow", W.HWND)
    create = call(system, "CreateProcessW", W.BOOL, W.LPCWSTR, W.LPWSTR, C.c_void_p, C.c_void_p,
                  W.BOOL, W.DWORD, C.c_void_p, W.LPCWSTR, C.POINTER(Startup), C.POINTER(Process))
    close = call(system, "CloseHandle", W.BOOL, W.HANDLE)
    wait = call(system, "WaitForSingleObject", W.DWORD, W.HANDLE, W.DWORD)
    exit_code = call(system, "GetExitCodeProcess", W.BOOL, W.HANDLE, C.POINTER(W.DWORD))
    terminate = call(system, "TerminateProcess", W.BOOL, W.HANDLE, W.UINT)
    enum_fn = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    windows = call(user, "EnumDesktopWindows", W.BOOL, W.HANDLE, enum_fn, W.LPARAM)
    owner = call(user, "GetWindowThreadProcessId", W.DWORD, W.HWND, C.POINTER(W.DWORD))
    visible = call(user, "IsWindowVisible", W.BOOL, W.HWND)
    title = call(user, "GetWindowTextW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
    post = call(user, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

    name, process = "SkydiveTest" + uuid.uuid4().hex, Process()
    startup = Startup(cb=C.sizeof(Startup), desktop=name)
    line = C.create_unicode_buffer(subprocess.list2cmdline([str(exe), *args]))
    before = foreground()
    found = set()

    def owned(hwnd):
        pid = W.DWORD()
        return owner(hwnd, C.byref(pid)) and pid.value == process.pid

    @enum_fn
    def inspect(hwnd, unused):
        if owned(hwnd) and visible(hwnd):
            buf = C.create_unicode_buffer(128)
            title(hwnd, buf, len(buf))
            if buf.value == expected:
                found.add(hwnd)
        return True

    with ExitStack() as stack:
        # DESKTOP_READOBJECTS | DESKTOP_CREATEWINDOW. No desktop switch right.
        handle = require(desk(name, None, None, 0, 3, None))
        stack.callback(release, handle)
        # Use the production desktop check and also require that the query
        # succeeds, so an API failure cannot pass as an isolated desktop.
        from client.desktop import receives_input
        info = call(user, "GetUserObjectInformationW", W.BOOL,
                    W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD))
        active = W.BOOL()
        require(info(handle, 6, C.byref(active), C.sizeof(active), None))
        if active.value or receives_input(handle):
            raise RuntimeError("The test desktop must not receive user input")
        start = time.monotonic()
        require(create(str(exe), line, None, None, False, 0, None, str(exe.parent),
                       C.byref(startup), C.byref(process)))
        stack.callback(close, process.process)
        stack.callback(close, process.thread)
        try:
            while time.monotonic() - start < 25 and wait(process.process, 40) == 258:
                windows(handle, inspect, 0)
                if found:
                    break
            elapsed = round((time.monotonic() - start) * 1000)
            if len(found) != 1:
                raise RuntimeError("No unique, visible offline demo in the private test desktop")
            hwnd = found.pop()
            if not owned(hwnd) or not post(hwnd, 0x10, 0, 0):  # WM_CLOSE to this EXE only
                raise RuntimeError("Could not request normal demo shutdown")
            code = W.DWORD()
            if wait(process.process, 8000) or not exit_code(process.process, C.byref(code)) or code.value:
                raise RuntimeError("Demo did not shut down normally")
        finally:
            if wait(process.process, 0) == 258:
                require(terminate(process.process, 1))
                wait(process.process, 5000)
    return dict(startup_ms=elapsed, correct_title=True, exit_code=0, input_desktop=False,
                same_foreground=foreground() == before)


def check(path, directory):
    validate_client(path)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        work = Path(tmp) / "解压目录 with spaces"
        with zipfile.ZipFile(path) as z:
            z.extractall(work)
        home = work / "Skydive"
        profile = Path(tmp) / "test-profile"
        with patch.dict(os.environ, LOCALAPPDATA=str(profile), APPDATA=str(profile)):
            result = smoke(home / "Skydive.exe")
            result["dedicated"] = smoke(home / "Skydive-Demo.exe")
        if (home / "runs").exists() or profile.exists():
            raise RuntimeError("Unexpected persistent state during demo")
    return dict(result, private_desktop=True, no_run_or_profile_created=True,
                client_sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--client", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if sys.platform != "win32":
        p.error("Run on Windows with a trusted source ZIP")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    report = check(args.client, args.out.parent.resolve())
    with args.out.open("x", encoding="utf8") as f:
        json.dump(report, f, indent=2)
        f.write("\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
