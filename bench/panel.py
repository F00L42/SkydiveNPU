"""Exercise the Windows panel against a disposable, restricted target window."""
import argparse
import ctypes as C
from ctypes import wintypes as W
import json
import os
import subprocess
import sys
import time
import tkinter as tk

from client.desktop import enable_dpi, pid, user
from client.escape import Escape
from client.panel import Panel
from client.reference import ROOT


TASK = "逐个点击红色圆点，直到全部命中。然后在输入框里输入窗口联调成功。"


def demo_owner(hwnd, launched_pid):
    """A venv pythonw.exe redirector can be the parent of the Tk interpreter."""
    owner = pid(hwnd)
    if not hwnd or not owner:
        return False
    if owner == launched_pid:
        return True
    class Process(C.Structure):
        _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD),
                    ("heap", C.c_size_t), ("module", W.DWORD), ("threads", W.DWORD),
                    ("parent", W.DWORD), ("priority", W.LONG), ("flags", W.DWORD),
                    ("exe", W.WCHAR * 260)]
    kernel = C.WinDLL("kernel32")
    kernel.CreateToolhelp32Snapshot.restype = W.HANDLE
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot == W.HANDLE(-1).value:
        return False
    try:
        proc = Process(C.sizeof(Process))
        ok = kernel.Process32FirstW(W.HANDLE(snapshot), C.byref(proc))
        while ok:
            if proc.pid == owner:
                return proc.parent == launched_pid and proc.exe.lower() in {"python.exe", "pythonw.exe"}
            ok = kernel.Process32NextW(W.HANDLE(snapshot), C.byref(proc))
        return False
    finally:
        kernel.CloseHandle(W.HANDLE(snapshot))


def demo_complete(path):
    try:
        rows = (path / "targets.jsonl").read_text("utf-8").splitlines()
        last = json.loads(rows[-1])
        return (isinstance(last, dict) and last.get("kind") == "complete"
                and last.get("typed") is True and last.get("hits") == 3)
    except (OSError, ValueError, IndexError):
        return False


def check_demo(folder):
    """Read only the trial's pass flags and operational counters."""
    if not folder or not demo_complete(folder):
        return {}
    try:
        events = (folder / "events.jsonl").read_text("utf-8").splitlines()
        opened, closed = json.loads(events[0]), json.loads(events[-1])
        target = json.loads((folder / "targets.jsonl").read_text("utf-8").splitlines()[-1])
        if (opened["kind"] != "open" or closed["kind"] != "closed"
                or opened["session"] != closed["session"]):
            return {}
        return dict(restricted=opened["restricted"], errors=closed["errors"],
                    audio_packets=closed["audio_packets"], first_hits=target["first"],
                    hits=target["hits"], typed=target["typed"], frames=closed["frames"])
    except (OSError, IndexError, KeyError, TypeError, ValueError):
        return {}


class TrialPanel(Panel):
    """One restricted task. No shared desktop or microphone, even on startup failure."""

    def __init__(self, root, args):
        self.demo_window = self.demo_out = self.demo_hwnd = None
        self.demo_cancelled = self.demo_passed = self.close_after_demo = False
        super().__init__(root, args)
        self.collapse.set(True)  # Local to the benchmark. Never save over the user's preference.
        self.settings.config(state="disabled")
        self.keyboard_button.config(state="disabled")
        self.go.config(state="disabled")
        self.mic.config(state="disabled")
        self.editor.config(state="disabled")

    def try_demo(self):
        if self.session or self.demo_window or self.closing or self.demo_cancelled:
            return
        self.demo_out = ROOT / "runs" / f"demo-{time.time_ns()}"
        try:
            self.demo_out.mkdir(parents=True, exist_ok=False)
            self.demo_window = subprocess.Popen(
                [sys.executable, "-m", "bench.targets", "--count", "3", "--out", str(self.demo_out),
                 "--demo-site", "窗口"],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                env={k: v for k, v in os.environ.items() if k != "LIVE_KEY"})
        except OSError:
            self.demo_out = None
            self.failed = True
            return
        self.root.after(80, self.demo_ready, self.demo_window, 120)

    def demo_ready(self, proc, remaining):
        if proc is not self.demo_window:
            return
        # An Esc can arrive while Popen is still starting the venv redirector.
        # Give the child time to publish its HWND so we can close the right Tk.
        if remaining > 0 and proc.poll() is None:
            try:
                hwnd = int((self.demo_out / "hwnd").read_text("ascii"))
            except (OSError, ValueError):
                hwnd = None
            if hwnd and 0 < hwnd < 2**64 and demo_owner(hwnd, proc.pid):
                self.demo_hwnd = hwnd
                if not self.demo_cancelled and not self.closing:
                    self.args.hwnd, self.args.activate, self.args.out = hwnd, True, self.demo_out
                    self.start(task=TASK)
                    if self.session:
                        return
            elif hwnd is None or self.demo_cancelled:
                self.root.after(80, self.demo_ready, proc, remaining - 1)
                return
        self.finish_demo()
        if self.close_after_demo:
            super().close()

    def start(self, task="", mic=False):
        # Other panel controls must never open a session before the target exists.
        if (not self.demo_cancelled and self.demo_window and self.demo_hwnd
                and task == TASK and not mic and self.args.hwnd == self.demo_hwnd):
            super().start(task=task)

    def work(self, session, standby):
        # Recheck actual scope and ownership immediately before connecting.
        proc = self.demo_window
        if (self.demo_cancelled or not proc or proc.poll() is not None or
                not self.demo_hwnd or session.desk.hwnd != self.demo_hwnd or
                not demo_owner(self.demo_hwnd, proc.pid)):
            if standby:
                standby.close()
            session.close()
            self.post("closed", status="stopped")
            return
        session.once = True
        super().work(session, standby)

    def stop(self):
        # Called by the low-level keyboard hook. Do not touch Tk here.
        self.demo_cancelled = True
        super().stop()

    def close(self):
        if self.demo_window and not self.demo_hwnd:
            self.demo_cancelled = self.close_after_demo = True
            return
        super().close()

    def poll_demo(self):
        if not self.demo_window:
            return
        if not self.session:
            if self.demo_hwnd:
                self.finish_demo()
        elif not self.demo_cancelled and not self.demo_passed:
            if self.demo_window.poll() is not None:
                self.demo_cancelled = True
                self.session.close()
            elif demo_complete(self.demo_out):
                # Stop once the fixture confirms real clicks and text, even
                # when the model has not produced its final result yet.
                self.demo_passed = True
                self.session.stop()

    def finish_demo(self):
        proc = self.demo_window
        if not proc:
            return False
        passed = self.demo_passed or demo_complete(self.demo_out)
        if proc.poll() is None:
            try:
                hwnd = self.demo_hwnd or int((self.demo_out / "hwnd").read_text("ascii"))
                if 0 < hwnd < 2**64 and demo_owner(hwnd, proc.pid):
                    user.PostMessageW(W.HWND(hwnd), 0x10, 0, 0)
                    proc.wait(timeout=.35)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=.5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        self.demo_window = self.demo_hwnd = self.demo_out = None
        return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default="910b3")
    parser.add_argument("--wait-standby", action="store_true",
                        help="wait for SSH readiness before starting the trial")
    parser.set_defaults(task="", mic=False, hwnd=None, size=(1280, 736),
                        out=None, timeout=65, relay="127.0.0.1:9000", activate=False)
    args = parser.parse_args()
    enable_dpi()
    root = tk.Tk()
    panel = TrialPanel(root, args)
    report = {"passed": False}
    start = time.monotonic()

    def finish(folder):
        panel.poll_demo()
        if panel.session is not None or panel.demo_window is not None:
            root.after(50, finish, folder)
            return
        counters = check_demo(folder)
        report.update(counters)
        report.update(passed=bool(counters and counters["restricted"] and not counters["errors"]
                                  and not counters["audio_packets"] and not panel.failed
                                  and not panel.demo_cancelled),
                      run=folder.name if folder else None,
                      elapsed_s=round(time.monotonic() - start, 2),
                      trial_s=round(time.monotonic() - start - report["before_trial_s"], 2))
        report["status"] = "passed" if report["passed"] else "failed"
        if folder:
            (folder / "panel.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n",
                                               encoding="utf-8")
        root.after(600, panel.close)

    def start_demo():
        if panel.demo_cancelled:
            report.update(status="cancelled")
            panel.close()
            return
        ready = bool(panel.standby and panel.standby.ready.is_set() and panel.standby.error is None)
        if args.wait_standby and not ready:
            if panel.standby is not None and time.monotonic() - start < 25:
                root.after(100, start_demo)
            else:
                report.update(status="standby_failed")
                panel.close()
            return
        report.update(panel=[root.winfo_width(), root.winfo_height()],
                      standby=ready,
                      before_trial_s=round(time.monotonic() - start, 3),
                      display=[root.winfo_screenwidth(), root.winfo_screenheight()])
        panel.try_demo()
        root.after(50, finish, panel.demo_out)

    try:
        with Escape(panel.stop):
            root.after(700, start_demo)
            root.after(95000, panel.close)
            root.mainloop()
    finally:
        if panel.standby:
            panel.standby.close()
        if panel.session:
            panel.session.close()
        panel.finish_demo()
    print(json.dumps(report, ensure_ascii=False))
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
