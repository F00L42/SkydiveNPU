"""Neutral task windows for the pilot. No grading, desktop capture or input hooks."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading
import time

from .judge import ACTIONS


def form(root, trial):
    """T4 uses the same two real Tk entry controls as the fixed Windows set."""
    import tkinter as tk

    root.title("Windows 操作测试")
    root.configure(bg="#f2f5f9")
    font = ("Microsoft YaHei UI", -20)
    app = tk.Frame(root, bg="#f2f5f9", padx=32, pady=25)
    app.pack(fill="both", expand=True)

    def label(text, big=False):
        w = tk.Label(app, text=text, anchor="w", fg="#17243b", bg=app["bg"],
                     font=("Microsoft YaHei UI", -24, "bold") if big else font)
        w.pack(fill="x", pady=5)
        return w

    label("新建通知草稿", True)
    fields = {}
    for key, name, choices in (
            ("title", "标题", {"成都验收": "ok"}),
            ("body", "正文", {"请于下午三点集合。": "base", "请于下午四点集合。": "new"})):
        label(name)
        value = tk.StringVar(master=root)
        entry = tk.Entry(app, textvariable=value, font=font, width=34, bd=1, relief="solid")
        entry.pack(ipady=8, pady=(0, 8), fill="x")
        fields[key] = (entry, value)

        def changed(*_, k=key, v=value, mapping=choices):
            trial.record(k+"."+mapping.get(v.get(), "other"))
            feedback.configure(text="")

        value.trace_add("write", changed)

    def save():
        trial.record("save")
        feedback.configure(text="已保存")

    button = tk.Button(app, text="保存", command=save, bg="#215be6", fg="white",
                       bd=0, padx=18, pady=9, font=font, width=23)
    button.pack(pady=7)
    feedback = label("")
    fields["title"][0].focus_set()
    return fields, button, feedback


def native_task(trial):
    import ctypes as C
    import tkinter as tk

    # The neutral evaluator runs independently of either client.
    user = C.WinDLL("user32")
    user.SetProcessDpiAwarenessContext(C.c_void_p(-4))
    user.SetThreadDpiAwarenessContext.restype = C.c_void_p
    if not user.SetThreadDpiAwarenessContext(C.c_void_p(-4)):
        raise OSError("per-monitor DPI awareness unavailable")
    root = tk.Tk()
    root.title("Windows 操作测试")
    root.configure(bg="#f2f5f9")
    root.geometry("600x444")
    root.minsize(480, 412)

    def step():
        if trial.tick():
            root.destroy()
        else:
            root.after(50, step)

    def begin():
        start.destroy()
        form(root, trial)
        root.update_idletasks()
        trial.arm()
        step()

    def failed(*_):
        trial.abort()
        root.destroy()

    root.report_callback_exception = failed
    start = tk.Button(root, text="开始本轮并播放语音", command=begin, padx=20, pady=14,
                      font=("Microsoft YaHei UI", -20), bg="#215be6", fg="white", bd=0)
    start.place(relx=.5, rely=.5, anchor="center")
    root.mainloop()


def page(task):
    if task not in {"T2", "K1", "D1"}:
        raise ValueError("unknown browser fixture")
    return Path(__file__).with_name("target.html").read_text("utf-8").replace("__TASK__", task)


class Channel:
    """Ordered, bounded messages from the one disposable same-origin page."""
    def __init__(self, trial):
        self.trial = trial
        self.markup = page(trial.case.task).encode("utf-8")
        self.path = "/" + secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        self.sequence = 0
        self.last = time.monotonic()
        self.finished = threading.Event()

    def accept(self, payload):
        if (not isinstance(payload, list) or len(payload) != 2 or type(payload[0]) is not int
                or not isinstance(payload[1], str)):
            raise ValueError("invalid message")
        sequence, code = payload
        with self.lock:
            if sequence != self.sequence or self.finished.is_set():
                raise ValueError("stale or missing event")
            if code == "begin" and sequence == 0:
                self.trial.arm()
            elif sequence and code in ACTIONS[self.trial.case.task]:
                self.trial.record(code)
            elif sequence and code == "pulse":
                self.trial.tick()
            else:
                raise ValueError("unexpected message")
            self.last = time.monotonic()
            self.sequence += 1
            return self.trial.done


POLICY = ("default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; "
          "script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class Endpoint(BaseHTTPRequestHandler):
    server_version = "Local"
    sys_version = ""

    def setup(self):
        self.request.settimeout(2)
        super().setup()

    def log_message(self, *_):
        pass

    def permitted(self):
        return self.headers.get_all("Host") == [self.server.host] and self.path == self.server.channel.path

    def reply(self, status, data=b"", mime="text/plain"):
        self.send_response(status)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", POLICY)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        c = self.server.channel
        if self.permitted() and not c.sequence:
            self.reply(200, c.markup, "text/html")
        else:
            self.reply(404)

    def do_POST(self):
        if ("Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) != 1
                or not self.headers["Content-Length"].isascii() or
                not self.headers["Content-Length"].isdigit() or len(self.headers["Content-Length"]) > 4):
            self.reply(400)
            return
        # A close with unread data can reset the connection on Windows and
        # discard even our 4xx status. Drain small malformed envelopes without
        # allowing an unbounded read or parsing an untrusted cross-origin body.
        length = int(self.headers["Content-Length"])
        payload = self.rfile.read(min(length, 4096))
        if (not self.permitted() or self.headers.get_all("Origin") != ["http://"+self.server.host]
                or self.headers.get_all("Content-Type") != ["application/json"]):
            self.reply(403)
            return
        c = self.server.channel
        try:
            if not 0 < length <= 128 or len(payload) != length:
                raise ValueError("size")
            done = c.accept(json.loads(payload))
        except (ValueError, TypeError, OSError):
            self.reply(400)
            return
        self.reply(200, b"end" if done else b"ok")
        if done:
            c.finished.set()


class Listener(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, trial):
        self.channel = Channel(trial)
        super().__init__(("127.0.0.1", 0), Endpoint)
        self.host = "127.0.0.1:"+str(self.server_address[1])
        self.url = "http://"+self.host+self.channel.path
        self.timeout = .1

    def handle_error(self, *_):
        # Do not echo request text, headers or paths. A lost browser connection
        # is accounted for by the heartbeat timeout in browser_task.
        pass


def browser_task(executable, trial):
    with Listener(trial) as server, tempfile.TemporaryDirectory(prefix="pilot-", ignore_cleanup_errors=True) as folder:
        process = subprocess.Popen([
            str(executable), "--no-first-run", "--no-default-browser-check", "--inprivate",
            "--disable-background-networking", "--disable-sync", "--disable-component-update",
            f"--user-data-dir={folder}", "--app="+server.url],
            env={k: v for k, v in os.environ.items() if not k.startswith(("LIVE_", "SKYDIVE_", "BLUE_"))})
        channel = server.channel
        while not channel.finished.is_set():
            server.handle_request()
            if process.poll() is not None or time.monotonic()-channel.last > (5 if channel.sequence else 300):
                trial.abort()
                break
        if process.poll() is None:
            print("Close the isolated task window to exit.", flush=True)
            process.wait()
