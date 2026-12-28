"""Windows panel smoke. Require a real Edge window, without launching it in the fixture.

The backdrop is a different process. The test restricts possible keystrokes,
never supplies actions to the model, and stops as soon as Edge takes focus.
Use a disposable desktop. A browser tab opened by the model is left intact.
"""
import argparse
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import tkinter as tk
import wave
from unittest.mock import patch

from client import audio
from client.desktop import (DRAW, ENDINGS, Hands, Refused, enable_dpi, pid, user,
                            vk_codes)
from client.escape import Escape
from client.panel import Panel
from .windows.runner import title, windows


def executable(hwnd):
    kernel = C.WinDLL("kernel32")
    kernel.OpenProcess.restype = W.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
    kernel.CloseHandle.argtypes = [W.HANDLE]
    h = kernel.OpenProcess(0x1000, False, pid(hwnd))
    if not h:
        return ""
    try:
        buf, length = C.create_unicode_buffer(1024), W.DWORD(1024)
        if kernel.QueryFullProcessImageNameW(h, 0, buf, C.byref(length)):
            return Path(buf.value).name.lower()
        return ""
    finally:
        kernel.CloseHandle(h)


def is_run(hwnd):
    return (title(hwnd) in ("运行", "Run") and executable(hwnd) == "explorer.exe")


def run_field(hwnd, *, empty=False):
    """Only the newly opened Run dialog is eligible for fixture preparation."""
    if not is_run(hwnd) or user.GetForegroundWindow() != hwnd:
        return False
    user.FindWindowExW.argtypes = [W.HWND, W.HWND, W.LPCWSTR, W.LPCWSTR]
    user.FindWindowExW.restype = W.HWND
    child = hwnd
    for cls in ("ComboBox", "Edit"):
        child = user.FindWindowExW(child, None, cls, None)
        if not child:
            return False
    buf = C.create_unicode_buffer(256)
    user.SendMessageTimeoutW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM,
                                        W.UINT, W.UINT, C.POINTER(C.c_size_t)]
    n = C.c_size_t()
    if empty:
        if not user.SendMessageTimeoutW(child, 12, 0, C.addressof(buf), 2, 250, C.byref(n)):
            return False
        return bool(user.SendMessageTimeoutW(child, 13, len(buf), C.addressof(buf), 2, 250,
                                             C.byref(n)) and n.value == 0)
    ok = user.SendMessageTimeoutW(child, 13, len(buf), C.addressof(buf), 2, 250, C.byref(n))
    return bool(ok and buf.value.strip().lower() in {"msedge", "msedge.exe"})


def allowed(step, view, backdrop):
    if step[0] == "event" and step[1] in DRAW | ENDINGS | {"noop", "pause"}:
        return True
    hwnd = view.foreground
    # Exercise the application's own refusal before applying fixture restrictions.
    if pid(hwnd) == os.getpid():
        return True
    run = is_run(hwnd)
    if step[0] == "text":
        # RIL may deliver the name across several textual deltas.
        return run and bool(step[1]) and step[1].casefold() in "msedge.exe"
    if step[0] != "event" or step[1] != "key":
        return False
    keys = [v for key in (*step[3], *step[2]) for v in vk_codes(key, True)]
    if hwnd == backdrop:
        return keys == [91, 82]
    if run:
        return keys in ([17, 65], [8], [27]) or (keys == [13] and run_field(hwnd))
    return False


class Replay:
    """Supply a synthetic recording to the real AUDIO path after panel.stop()."""
    failed = False

    def __init__(self, emit):
        self.emit = emit

    def start(self):
        pass

    def close(self):
        pass


def backdrop(panel_pid):
    root = tk.Tk()
    root.title("Skydive Desktop")
    root.attributes("-fullscreen", True)
    root.config(bg="#1c3655")
    root.update()
    root.focus_force()
    hwnd = user.GetAncestor(root.winfo_id(), 2)
    print(hwnd, os.getpid(), flush=True)

    # Only at setup, let the panel come forward to receive a test request.
    # Nothing in the fixture activates an application during the task.
    def offer():
        if os.read(sys.stdin.fileno(), 1) == b"1" and user.GetForegroundWindow() == hwnd:
            user.AllowSetForegroundWindow(panel_pid)
    threading.Thread(target=offer, daemon=True).start()
    root.after(105000, root.destroy)
    root.mainloop()


def run(args, hwnd, fixture):
    previous = windows("browser")
    report = dict(entry="audio_after_stop" if args.wav else "text",
                  opened=False, new_window=False, fixture_blocks=0)
    if args.wav:
        with wave.open(str(args.wav)) as w:
            if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
                raise ValueError("use 16 kHz mono PCM16")
            data = bytes(12800) + w.readframes(w.getnframes()) + bytes(32000)
    root = tk.Tk()
    panel = Panel(root, args)
    panel.collapse.set(True)
    if args.log_open:
        panel.log_button.invoke()
    interrupted = threading.Event()
    start = time.monotonic()
    original = Hands.perform

    def perform(self, step, view, units):
        after_submit = report.get("submitted") and not (
            step[0] == "event" and step[1] in DRAW | ENDINGS | {"noop", "pause"})
        if after_submit or not allowed(step, view, hwnd):
            report["fixture_blocks"] += 1
            raise Refused("test boundary")
        result = original(self, step, view, units)
        if step[:2] == ("event", "key"):
            keys = [v for key in (*step[3], *step[2]) for v in vk_codes(key, True)]
            if keys == [91, 82]:
                report["requested_run"] = True
            if keys == [13]:
                report["submitted"] = True
        return result

    def finish(reason):
        if "end" in report:
            return
        report["end"] = reason
        report["elapsed_s"] = round(time.monotonic() - start, 2)
        if args.log_open:
            # Persist counts only, never the displayed transcript or reply.
            rows = panel.log_view.last
            report["log"] = dict(voice=sum(r.source == "语音" and not r.pending for r in rows),
                                 steps=sum(r.source == "操作" for r in rows),
                                 results=sum(r.source == "结果" for r in rows),
                                 current=panel.log_open and rows == panel.activity.rows)
        if panel.session:
            panel.session.close()
        root.after(100, panel.close)

    def feed(pos=0):
        s = panel.session
        if s and s.mic and "end" not in report and pos < len(data):
            if not pos:
                report["self_before_audio"] = pid(user.GetForegroundWindow()) == os.getpid()
                if not report["self_before_audio"]:
                    finish("panel_not_restored")
                    return
            s.mic.emit(data[pos:pos+640].ljust(640, b"\0"), time.perf_counter()*1000)
            root.after(20, feed, pos+640)

    def watch():
        s = panel.session
        if "end" in report:
            return
        if interrupted.is_set():
            finish("escape")
            return
        fg = user.GetForegroundWindow()
        if (not report["opened"] and report.get("submitted") and fg
                and fg in windows("browser") and executable(fg) == "msedge.exe"):
            report.update(opened=bool(s and s.steps and report.get("run_dialog") and report.get("submitted")),
                          new_window=fg not in previous, foreground_s=round(time.monotonic() - start, 2))
            if not args.wait_result:
                finish("foreground_edge")
                return
        if (fg and is_run(fg) and report.get("requested_run") and not report.get("run_dialog")):
            report["run_dialog"] = True
            if args.empty_run:
                report["cleared"] = run_field(fg, empty=True)
                if not report["cleared"]:
                    finish("cannot_prepare_run")
                    return
        if s and s.mic and s.n and panel.recording and "stop" not in report:
            report["stop"] = True
            panel.halt.invoke()
        elif (s and args.wav and report.get("stop") and "replay" not in report
              and root.state() == "normal" and not s.cancel.is_set()):
            report["replay"] = True
            root.after(300, feed)
        if s and s.errors >= 3:
            finish("repeated_reject")
        elif s and (panel.status["text"] in ("完成", "未完成") or
                    panel.status["text"].startswith("已自动停止")):
            if report["opened"]:
                finish("verified_done" if panel.status["text"] == "完成" else "incomplete")
            else:
                finish("no_visible_edge")
        elif not s and time.monotonic() - start > 5:
            finish("no_session")
        elif s and s.errors + s.steps > 14:
            finish("limit")
        elif not s or not s.over.is_set():
            root.after(40, watch)
        else:
            finish("closed")

    def send():
        if interrupted.is_set():
            finish("escape")
            return
        if not panel.standby or not panel.standby.ready.is_set():
            root.after(100, send)
            return
        report["from_fixture"] = user.GetForegroundWindow() == hwnd
        if not report["from_fixture"]:
            finish("initial_window_unavailable")
            return
        fixture.stdin.write(b"1")
        fixture.stdin.flush()
        root.after(200, activate)

    def activate():
        if interrupted.is_set() or user.GetForegroundWindow() != hwnd:
            finish("initial_window_changed")
            return
        root.lift()
        root.focus_force()
        user.SetForegroundWindow(user.GetAncestor(root.winfo_id(), 2))
        root.after(250, invoke)

    def invoke():
        nonlocal start
        if interrupted.is_set():
            finish("escape")
            return
        report["panel_foreground"] = pid(user.GetForegroundWindow()) == os.getpid()
        if not report["panel_foreground"]:
            finish("panel_focus_unavailable")
            return
        start = time.monotonic()
        if args.wav:
            panel.mic.invoke()
        else:
            panel.keyboard_button.invoke()
            panel.remove_hint()
            panel.editor.insert("1.0", args.task_text)
            panel.go.invoke()
        root.after(50, watch)

    def abort():
        interrupted.set()
        panel.stop()

    with Escape(abort), patch.object(Hands, "perform", perform), \
            patch.object(audio, "Microphone", Replay):
        root.after(350, lambda: user.SetForegroundWindow(hwnd))
        root.after(900, send)
        root.after(55000, finish, "timeout")
        root.mainloop()
    path = args.out / "events.jsonl"
    if path.exists():
        events = [json.loads(line) for line in path.read_text("utf8").splitlines()]
        report["steps"] = [e["name"] for e in events if e["kind"] == "step"]
        report["heard"] = sum(e["kind"] == "heard" for e in events)
        report["rejects"] = [e["code"] for e in events if e["kind"] == "reject"]
        report["say"] = sum(e["kind"] == "say" for e in events)
        report["handoffs"] = [{k: e[k] for k in ("entry", "own_foreground", "external_ready", "elapsed_ms")}
                              for e in events if e["kind"] == "handoff"]
    report["passed"] = bool(report["opened"] and not report["fixture_blocks"]
                            and report["end"] == ("verified_done" if args.wait_result else "foreground_edge")
                            and report.get("heard") == int(bool(args.wav))
                            and (not args.empty_run or report.get("cleared") and "type" in report["steps"])
                            and report.get("say") == int(not args.wav))
    if args.log_open and report["passed"]:
        log = report["log"]
        report["passed"] = (log["current"] and log["voice"] == int(bool(args.wav))
                            and log["steps"] >= 2 and (not args.wait_result or log["results"] == 1))
    (args.out / "summary.json").write_text(json.dumps(report, indent=2), "utf8")
    print(json.dumps(report), flush=True)
    return int(not report["passed"])


def main():
    enable_dpi()
    if len(sys.argv) == 3 and sys.argv[1] == "--backdrop":
        return backdrop(int(sys.argv[2]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default="910b3")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--wav", type=Path)
    parser.add_argument("--empty-run", action="store_true", help="empty the test Run edit before typing")
    parser.add_argument("--wait-result", action="store_true", help="also require the panel to report completion")
    parser.add_argument("--log-open", action="store_true", help="check the expanded in-memory activity view")
    parser.add_argument("--task-text", choices=("打开浏览器", "打开 Microsoft Edge"), default="打开浏览器")
    parser.set_defaults(task="", mic=False, hwnd=None, size=(1280, 736),
                        timeout=30, relay="127.0.0.1:9000", activate=False)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    proc = subprocess.Popen([sys.executable, "-m", "bench.focus", "--backdrop", str(os.getpid())],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            env={k: v for k, v in os.environ.items() if k != "LIVE_KEY"})
    hwnd = owner = None
    try:
        hwnd, owner = map(int, proc.stdout.readline().split())
        if pid(hwnd) != owner or title(hwnd) != "Skydive Desktop":
            raise RuntimeError("fixture unavailable")
        return run(args, hwnd, proc)
    finally:
        proc.stdin.close()
        if proc.poll() is None and hwnd and pid(hwnd) == owner:
            user.PostMessageW(hwnd, 0x10, 0, 0)
            proc.wait(timeout=5)
        proc.stdout.close()


if __name__ == "__main__":
    raise SystemExit(main())
