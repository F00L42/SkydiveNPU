"""Windows-only runner. Coordinates are never supplied to the vision client."""
import ctypes as C
import hashlib
import os
import platform
import secrets
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes as W
from pathlib import Path

from client.desktop import Desk, enable_dpi, pid, user, virtual_screen
from client.escape import Escape
from client.session import Session

from .judge import check, metadata, prepare

ENUM = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
user.EnumWindows.argtypes = [ENUM, W.LPARAM]
user.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
user.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
user.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
user.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user.MoveWindow.argtypes = [W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.BOOL]


def browser_version(path):
    lib = C.WinDLL("version")
    length = lib.GetFileVersionInfoSizeW(str(path), None)
    data = C.create_string_buffer(length)
    fixed = C.POINTER(W.DWORD)()
    n = W.UINT()
    if (not length or not lib.GetFileVersionInfoW(str(path), 0, length, data)
            or not lib.VerQueryValueW(data, "\\", C.byref(fixed), C.byref(n))):
        raise OSError("Cannot read browser version")
    return ".".join(str(part) for i in (2, 3) for part in (fixed[i] >> 16, fixed[i] & 65535))


def environment(browser=None):
    enable_dpi()
    if not browser:
        choices = [Path(os.getenv(var, "")) / suffix for var in ("ProgramFiles(x86)", "ProgramFiles")
                   for suffix in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe")]
        browser = next((p for p in choices if p.is_file()), None)
        if not browser:
            raise FileNotFoundError("Provide --browser with Edge or Chrome")
    path = Path(browser).resolve(strict=True)
    _, _, w, h = virtual_screen()
    return dict(windows=platform.version(), browser=str(path), version=browser_version(path),
                browser_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                desktop=list(virtual_screen()), dpi=user.GetDpiForSystem(), zoom=100,
                browser_outer=[min(1260, w - 90), min(900, h - 100)], frame=[1280, 736])


def title(hwnd):
    s = C.create_unicode_buffer(512)
    user.GetWindowTextW(hwnd, s, len(s))
    return s.value


def windows(app):
    found = set()
    match = {"native":"TkTopLevel", "explorer":"CabinetWClass", "browser":"Chrome_WidgetWin_1"}[app]

    @ENUM
    def callback(hwnd, _):
        if user.IsWindowVisible(hwnd):
            s = C.create_unicode_buffer(96)
            user.GetClassNameW(hwnd, s, len(s))
            if s.value == match:
                found.add(hwnd)
        return True

    user.EnumWindows(callback, 0)
    return found


def rect(hwnd):
    r = W.RECT()
    user.GetWindowRect(hwnd, C.byref(r))
    return [r.left, r.top, r.right - r.left, r.bottom - r.top]


@contextmanager
def fixture(case, path, nonce, number, env):
    prepare(case, path, nonce, number)
    opened = []
    native = None
    try:
        for app in case.app.split("+"):
            previous = windows(app)
            if app == "browser":
                command = [env["browser"], "--app=" + (path / "page.html").as_uri()]
            elif app == "explorer":
                command = [str(Path(os.environ["WINDIR"]) / "explorer.exe"), str(path)]
            else:
                command = [sys.executable, "-m", "bench.windows.native", case.id,
                           nonce, str(path), number]
            # Never forward a rendezvous key to browsers, Explorer or fixture apps.
            proc = subprocess.Popen(command, env={k:v for k,v in os.environ.items() if k != "LIVE_KEY"})
            if app == "native":
                native = proc
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                matches = [h for h in windows(app) - previous if nonce in title(h)]
                if len(matches) == 1:
                    hwnd = matches[0]
                    opened.append((hwnd, pid(hwnd)))
                    break
                time.sleep(.1)
            else:
                raise TimeoutError("new fixture window unavailable")
            if app == "browser":
                w, h = env["browser_outer"]
                user.MoveWindow(hwnd, 34, 28, w, h, True)
            user.SetForegroundWindow(hwnd)
            time.sleep(.35)
        if user.GetForegroundWindow() != opened[-1][0]:
            raise RuntimeError("initial focus unavailable")
        yield [h for h, _ in opened]
    finally:
        # Avoid closing a pre-existing window, a reused handle or a different tab.
        for hwnd, owner in reversed(opened):
            if pid(hwnd) == owner and nonce in title(hwnd):
                user.PostMessageW(hwnd, 0x10, 0, 0)
        if native and native.poll() is None:
            try:
                native.wait(timeout=1)
            except subprocess.TimeoutExpired:
                native.terminate()
                native.wait(timeout=3)


class TrialDesk(Desk):
    """Keep input inside the fresh fixture windows, including owned dialogs."""
    def __init__(self, handles, size):
        super().__init__(size=size)
        self.targets = [Desk(hwnd=h, size=size) for h in handles]

    def belongs(self, hwnd):
        return any(target.belongs(hwnd) for target in self.targets)


def run_case(case, folder, plan, relay, abort, manual=False):
    env = plan["environment"]
    nonce = secrets.token_hex(5)
    number = plan["numbers"].get(case.id, "0000")
    path = folder.resolve() / ("Skydive-" + nonce + (f" 取件号 {number}" if case.id == "K3" else ""))
    result = dict(id=case.id, group=case.group, status="fail", manual=manual,
                  mic=False, switched=False, observed=False, steps=0)
    with fixture(case, path, nonce, number, env) as handles:
        if abort.is_set():
            result["reason"] = "interrupted"
            return result
        result["windows"] = [rect(h) for h in handles]
        if "browser" in case.app:
            meta = metadata(title(handles[0]))
            if not meta or abs(meta["dpr"] * 96 - env["dpi"]) > 1:
                raise RuntimeError("browser zoom mismatch")
            if rect(handles[0])[2:] != env["browser_outer"]:
                raise RuntimeError("browser size mismatch")
            result["browser"] = meta
        main = handles[-1]
        start = time.monotonic()
        visited = False
        if not manual:
            def report(kind, **data):
                if kind == "mic" and data["enabled"]:
                    result["mic"] = True
                if kind in {"mic_error", "asr_error", "server_error", "error"}:
                    result["warning"] = kind
                if kind == "closed":
                    result["terminal"] = data["status"]
            task = case.task + " 只操作本次 Skydive 测试窗口，完成后停止。"
            session = Session(relay, TrialDesk(handles, env["frame"]), task=task,
                              timeout=plan["timeout"], mic=plan["mic"],
                              once=True, notify=report, out=folder / "client")
            worker = threading.Thread(target=session.run, daemon=True)
            worker.start()
        try:
            while True:
                foreground = user.GetForegroundWindow()
                if len(handles) > 1 and foreground == handles[0]:
                    visited = True
                if visited and foreground == main:
                    result["switched"] = True
                if abort.is_set():
                    result["reason"] = "interrupted"
                    break
                if check(case, path, nonce, title(main), result["switched"]):
                    result["observed"] = True
                    break
                if not manual and not worker.is_alive():
                    result["reason"] = result.get("terminal", "client_exit")
                    break
                if time.monotonic() - start > plan["timeout"] + (0 if manual else 35):
                    result["reason"] = "timeout"
                    break
                time.sleep(.025)
        finally:
            if not manual:
                if worker.is_alive():
                    # Finish on the observed result, without inviting extra input.
                    session.stop()
                    worker.join(timeout=1)
                if worker.is_alive():
                    session.close()
                    worker.join(timeout=5)
                if worker.is_alive():
                    abort.set()
                    raise RuntimeError("client still closing")
                result.update(steps=session.steps, errors=session.errors)
        result["elapsed_ms"] = round((time.monotonic() - start) * 1000, 2)
        if manual:
            result["status"] = "manual"
        elif result["observed"] and result["steps"] and not abort.is_set():
            result["status"] = "pass"
        elif not result.get("reason"):
            result["reason"] = "no_confirmed_input"
    return result


def guard(abort):
    return Escape(abort.set)
