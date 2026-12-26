"""Tk control panel. UI and transcripts are transient and stay off disk."""
import ctypes as C
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes as W

from PIL import Image, ImageDraw, ImageTk

from .desktop import Desk, pid, user
from .escape import Escape
from .reference import ROOT, wire
from .session import Session


BG = "#F2F5F9"
PAPER = "#FFFFFF"
INK = "#17243B"
MUTED = "#55647B"
LINE = "#DAE1EB"
BLUE = "#215BE6"
GREEN = "#027C6A"
DANGER = "#C4394A"
FONT = "Microsoft YaHei UI"
STEPS = {
    "click":"单击", "double":"双击", "triple":"三击", "right":"右键单击", "middle":"中键单击",
    "key":"快捷键", "keydown":"按下按键", "keyup":"释放按键", "scroll":"滚动", "drag":"拖动",
    "move":"移动指针", "mousedown":"按住鼠标", "mouseup":"释放鼠标", "type":"输入文字",
    "noop":"等待画面更新", "pause":"等待", "answer":"回答", "done":"完成", "fail":"未完成",
    "mark":"标记", "arrow":"箭头", "point":"指示", "note":"注释", "clear":"清除标记",
}


def logo(side):
    image = Image.new("RGBA", (128, 128))
    d = ImageDraw.Draw(image)
    d.rounded_rectangle((0, 0, 127, 127), 34, fill=BLUE)
    d.polygon([(18, 32), (109, 32), (65, 106)], fill="#8FEEDB")
    d.polygon([(18, 32), (77, 56), (65, 106)], fill=PAPER)
    d.polygon([(36, 32), (109, 32), (77, 56)], fill="#BAD4FF")
    return ImageTk.PhotoImage(image.resize((side, side), Image.Resampling.LANCZOS))


def label(parent, text, size=10, fg=INK, bold=False, **kwargs):
    return tk.Label(parent, text=text, font=(FONT, size, "bold" if bold else "normal"),
                    bg=parent["bg"], fg=fg, anchor="w", bd=0, **kwargs)


def button(parent, text, command, bg=BG, fg=INK):
    return tk.Button(parent, text=text, command=command, font=(FONT, 10, "bold"),
                     padx=10, pady=6, bd=0, highlightthickness=0, relief="flat",
                     background=bg, foreground=fg, activebackground="#D9E5FF",
                     activeforeground=INK, cursor="hand2")


def frame(parent, bg=None, **kwargs):
    return tk.Frame(parent, bg=bg or parent["bg"], bd=0, **kwargs)


def exempt(window):
    """Do not include the local UI in desktop capture on recent Windows."""
    hwnd = user.GetAncestor(window.winfo_id(), 2)
    user.SetWindowDisplayAffinity.argtypes = [W.HWND, W.DWORD]
    return user.SetWindowDisplayAffinity(hwnd, 0x11)  # WDA_EXCLUDEFROMCAPTURE


def passive(window):
    """A click-through Windows HUD. Never take focus or intercept input."""
    window.update_idletasks()
    hwnd = user.GetAncestor(window.winfo_id(), 2)
    user.GetWindowLongPtrW.argtypes = [W.HWND, C.c_int]
    user.GetWindowLongPtrW.restype = C.c_ssize_t
    user.SetWindowLongPtrW.argtypes = [W.HWND, C.c_int, C.c_ssize_t]
    user.SetWindowLongPtrW.restype = C.c_ssize_t
    flags = user.GetWindowLongPtrW(hwnd, -20)
    user.SetWindowLongPtrW(hwnd, -20, flags | 0x080800A0)
    return exempt(window)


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


def preview_size(width, size, available):
    w, h = size
    scale = min(width / w, max(1, available) / h)
    return max(1, round(w * scale)), max(1, round(h * scale))


def display_text(value):
    return value.replace("\0", "").encode("utf-8", "replace").decode("utf-8")


class Panel:
    @property
    def zone(self):
        alias = (getattr(self, "server", None) or "").lower()
        if alias == "yellow":
            return "黄区"
        return "蓝区" if alias in {"blue", "910b3"} else "远端"

    @property
    def title(self):
        return "Skydive NPU · 黄区" if self.zone == "黄区" else "Skydive NPU"

    def __init__(self, root, args):
        self.root, self.args = root, args
        self.server = getattr(args, "server", None)
        self.session = self.thread = self.last_foreground = None
        self.closing = self.recording = self.connecting = self.failed = False
        self.autostart = bool(args.task or args.mic)
        self.demo_starting = self.demo_cancelled = self.demo_passed = False
        self.demo_hwnd = None
        self.messages = queue.SimpleQueue()
        self.last_preview = None
        self.latest_text = ""
        self.hud = self.drawing = None
        native_scale = root.winfo_fpixels("1i") / 96
        self.scale = min(native_scale, (root.winfo_screenheight() - 65) / 536,
                         (root.winfo_screenwidth() - 28) / 416)
        if self.scale < native_scale:
            root.tk.call("tk", "scaling", self.scale * 96 / 72)
        self.px = lambda v: round(v * self.scale)
        self.width = self.px(416)
        self.icon = logo(self.px(34))
        root.title(self.title)
        root.iconphoto(True, self.icon)
        root.configure(bg=BG)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        body = frame(root, padx=self.px(18), pady=self.px(15))
        body.pack(fill="both", expand=True)
        head = frame(body)
        head.pack(fill="x", pady=(0, 13))
        tk.Label(head, image=self.icon, bg=BG, bd=0).pack(side="left")
        label(head, "Skydive", 15, bold=True).pack(side="left", padx=(9, 4))
        label(head, "NPU", 9, BLUE, True).pack(side="left", pady=(6, 0))
        self.connection = label(head, "●  未连接", 9, MUTED, True)
        self.connection.pack(side="right")

        net = frame(body)
        net.pack(fill="x", pady=(0, 10))
        self.link_button = button(net, "连接", self.toggle, "#E3EBFE", BLUE)
        self.link_button.pack(side="right", padx=(8, 0))
        self.relay = tk.Entry(net, font=("Consolas", 11), bg=PAPER, fg=INK, borderwidth=0,
                              highlightthickness=1, highlightbackground=LINE, highlightcolor=BLUE)
        self.relay.insert(0, args.relay)
        self.standby = self.demo = self.demo_window = self.demo_out = None
        if self.server:
            label(net, f"{self.zone}  {self.server.upper()}   ·   Qwen4-35B-A3B", 10, INK, True).pack(side="left")
        else:
            self.relay.pack(fill="x", expand=True, ipady=6)
        self.key = None
        if not self.server and not os.getenv("LIVE_KEY", "").strip():
            entry = frame(body)
            entry.pack(fill="x", pady=(0, 10))
            label(entry, "会话密钥", 9, MUTED).pack(side="left")
            self.key = tk.Entry(entry, show="•", font=("Consolas", 11), bg=PAPER, fg=INK,
                                bd=0, highlightthickness=1, highlightbackground=LINE,
                                highlightcolor=BLUE)
            self.key.pack(fill="x", padx=(8, 0), expand=True, ipady=5)
        card = frame(body, PAPER, padx=self.px(13), pady=self.px(12),
                     highlightthickness=1, highlightbackground=LINE)
        card.pack(fill="x")
        row = frame(card)
        row.pack(fill="x")
        label(row, "桌面指令", 10, bold=True).pack(side="left")
        label(row, "Enter 发送    Shift + Enter 换行", 8, MUTED).pack(side="right")
        self.editor = tk.Text(card, width=1, height=4, wrap="char", font=(FONT, 11), undo=True,
                              fg=INK, bg=PAPER, insertbackground=BLUE, bd=0, relief="flat",
                              highlightthickness=0, spacing2=3)
        self.editor.pack(fill="x", pady=(10, 12))
        self.editor.bind("<Return>", self.enter)
        self.editor.bind("<Control-a>", self.select_all)
        self.editor.bind("<FocusIn>", self.remove_hint)
        self.editor.bind("<FocusOut>", self.hint)
        self.placeholder = False
        self.hint()
        actions = frame(card)
        actions.pack(fill="x")
        self.mic = button(actions, "开启麦克风", self.toggle_mic, "#EAF4F2", GREEN)
        self.mic.pack(side="left")
        self.go = button(actions, "发送指令", self.send, BLUE, PAPER)
        self.go.pack(side="right")
        self.halt = button(actions, "停止  Esc", self.stop, "#FEEDF0", DANGER)
        self.halt.pack(side="right", padx=(0, 8))
        if self.server and not args.hwnd:
            example = frame(body, "#E3EBFE", padx=self.px(10), pady=self.px(7))
            example.pack(fill="x", pady=(10, 0))
            self.demo = button(example, "试一试", self.try_demo, PAPER, BLUE)
            self.demo.pack(side="right")
            label(example, "让模型点 3 个红点，再输入中文", 9, BLUE, True).pack(side="left")
        details = frame(body)
        details.pack(fill="x", pady=(13, 5))
        self.status = label(details, "待命", 10, INK, True)
        self.status.pack(side="left")
        self.rtt = label(details, "", 9, MUTED)
        self.rtt.pack(side="right")
        self.detail = label(body, "发送指令后会连接并共享桌面。请仅使用可信内网。", 9, MUTED,
                            wraplength=self.px(368), justify="left", height=2)
        self.detail.pack(fill="x")
        if self.server:
            self.detail.config(text="发送后通过 SSH 加密共享桌面。麦克风默认关闭，按 Esc 停止操作。")
        self.voice = label(body, "", 9, GREEN, wraplength=self.px(368), justify="left")
        footer = frame(body)
        footer.pack(fill="x", pady=(7, 0))
        self.preview = tk.BooleanVar(value=args.preview)
        self.collapse = tk.BooleanVar(value=True)
        self.scope = label(footer, self.scope_text(), 9, MUTED)
        self.scope.pack(side="left")
        for name, var in (("预览", self.preview), ("自动收起", self.collapse)):
            tk.Checkbutton(footer, text=name, variable=var, font=(FONT, 9),
                           bg=BG, fg=MUTED, activebackground=BG, cursor="hand2",
                           command=self.toggle_preview).pack(side="right")
        self.picture = tk.Label(body, bg="#1C2A42", fg="#B8C7DC", font=(FONT, 9),
                                text="连接后显示实时画面", bd=0)
        self.toggle_preview()
        root.update_idletasks()
        self.resize()
        root.geometry(f"+{max(0, root.winfo_screenwidth() - self.width - self.px(38))}+{self.px(20)}")
        root.after(100, lambda: exempt(root))
        root.after(40, self.poll)
        self.prepare_gateway()
        if self.autostart:
            root.after(170, lambda: self.autostart and self.start(args.task, args.mic))

    def prepare_gateway(self):
        """Warm only the authenticated channel. No QUIC, screen or audio yet."""
        if self.server and not self.closing and not self.standby and not self.session:
            from deploy.windows import Standby
            self.connection.config(text="●  准备通道", fg=BLUE)
            self.standby = Standby(self.server, self.post)

    def discard_stale_standby(self):
        # Only an unused SSH channel can be discarded. A live or interrupted
        # QUIC session must finish normally and never be replayed.
        if not self.session and self.standby and self.standby.expired():
            self.standby.close()
            self.update("standby", {"source": self.standby, "success": False})

    def scope_text(self):
        mode = "体验窗口" if self.demo_window else "限定窗口" if self.args.hwnd else "完整桌面"
        return mode + "  ·  " + "×".join(str(i) for i in self.args.size)

    def resize(self):
        self.root.update_idletasks()
        self.root.geometry(f"{self.width}x{self.root.winfo_reqheight()}")

    def hint(self, event=None):
        if not self.editor.get("1.0", "end-1c").strip():
            self.editor.delete("1.0", "end")
            self.placeholder = True
            self.editor.config(fg="#8390A4")
            self.editor.insert("1.0", "例如，打开记事本，输入「你好，世界」")

    def remove_hint(self, event=None):
        if self.placeholder:
            self.editor.delete("1.0", "end")
            self.editor.config(fg=INK)
            self.placeholder = False
            self.editor.edit_reset()

    def select_all(self, event):
        self.editor.tag_add("sel", "1.0", "end-1c")
        return "break"

    def enter(self, event):
        if event.state & 1:
            return
        self.send()
        return "break"

    def toggle_preview(self):
        on = self.preview.get()
        if self.session:
            self.session.preview = on
        if on:
            self.picture.pack(fill="x", pady=(10, 0))
        else:
            self.clear_preview()
            self.picture.pack_forget()
        self.resize()

    def clear_preview(self):
        self.last_preview = self.image = None
        self.picture.configure(image="", text="连接后显示实时画面")

    def draw_preview(self):
        image, pointer = self.last_preview
        self.last_preview = None
        base = self.root.winfo_reqheight() - self.picture.winfo_reqheight()
        available = self.root.winfo_screenheight() - base - self.px(108)
        width, height = preview_size(self.width - self.px(36), self.args.size, available)
        im = Image.fromarray(image).resize((width, height), Image.Resampling.BILINEAR)
        if pointer[0] != wire.OFF:
            x, y = round(pointer[0] / 999 * width), round(pointer[1] / 999 * height)
            ImageDraw.Draw(im).ellipse((x - 4, y - 4, x + 4, y + 4), "#F44455", PAPER, 1)
        self.image = ImageTk.PhotoImage(im)
        self.picture.configure(image=self.image)
        if self.picture.winfo_height() != height:
            self.resize()

    def status_text(self, title, message, color=INK):
        self.status.configure(text=title, fg=color)
        self.detail.configure(text=display_text(message))
        if self.hud:
            self.hud_label.configure(text=self.hud_text())

    def hud_text(self):
        return ("●  录音中" if self.recording else "Skydive") + "    ·    " + self.status["text"] + "    ·    Esc 停止"

    def collapse_panel(self):
        if self.collapse.get() or self.demo_window:
            self.root.iconify()
            self.root.after(180, self.indicator)
        if self.demo_window:
            self.session.desk.activate()
        elif self.args.hwnd and self.args.activate and self.session:
            self.session.desk.activate()
        elif self.last_foreground and not self.args.hwnd:
            user.SetForegroundWindow(self.last_foreground)

    def indicator(self):
        if self.hud or not self.session or self.root.state() == "normal":
            return
        hud = self.hud = tk.Toplevel(self.root)
        hud.withdraw()
        hud.overrideredirect(True)
        hud.attributes("-topmost", True)
        hud.attributes("-alpha", .96)
        hud.configure(bg=INK)
        self.hud_label = label(hud, self.hud_text(), 9, PAPER, True, padx=15, pady=7)
        self.hud_label.pack()
        hud.geometry(f"+{self.px(22)}+{max(10, self.root.winfo_screenheight() - self.px(108))}")
        if passive(hud):
            hud.deiconify()
            passive(hud)
        else:
            hud.destroy()
            self.hud = None

    def restore(self):
        if self.hud:
            self.hud.destroy()
            self.hud = None
        if self.root.state() == "iconic":
            self.root.deiconify()

    def try_demo(self):
        if self.session or self.demo_window or self.demo_starting or self.closing:
            return
        self.autostart = self.demo_cancelled = self.demo_passed = False
        self.demo_starting = True
        self.demo_hwnd = None
        self.demo.config(state="disabled")
        self.demo_out = ROOT / "runs" / f"demo-{time.time_ns()}"
        try:
            self.demo_out.mkdir(parents=True, exist_ok=False)
            self.demo_window = subprocess.Popen(
                [sys.executable, "-m", "bench.targets", "--count", "3", "--out", str(self.demo_out),
                 "--demo-site", self.zone],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                env={k:v for k,v in os.environ.items() if k != "LIVE_KEY"})
        except OSError:
            self.demo.config(state="normal")
            self.status_text("体验窗口启动失败", "请检查程序及运行目录权限后重试。", DANGER)
            return
        finally:
            self.demo_starting = False
        self.scope.config(text=self.scope_text())
        for control in (self.go, self.mic, self.link_button):
            control.config(state="disabled")
        self.status_text("正在打开体验窗口", "只在新窗口里操作。按 Esc 随时中止。", BLUE)
        self.root.after(80, self.demo_ready, self.demo_window, 120)

    def demo_ready(self, proc, remaining):
        if proc is not self.demo_window:
            return
        p = self.demo_out / "hwnd"
        if self.demo_cancelled or self.closing:
            # Wait briefly for the redirector's child HWND so we can close the
            # actual window even if Esc was pressed before Tk finished starting.
            if remaining and proc.poll() is None:
                try:
                    hwnd = int(p.read_text("ascii"))
                except (OSError, ValueError):
                    hwnd = 0
                if not 0 < hwnd < 2**64 or not demo_owner(hwnd, proc.pid):
                    self.root.after(80, self.demo_ready, proc, remaining - 1)
                    return
                self.demo_hwnd = hwnd
            self.finish_demo()
            self.status_text("体验已停止", "没有共享桌面。")
            return
        if remaining <= 0 or proc.poll() is not None:
            self.finish_demo()
            self.status_text("体验窗口启动失败", "请重试。", DANGER)
            return
        try:
            hwnd = int(p.read_text("ascii"))
        except (OSError, ValueError):
            self.root.after(80, self.demo_ready, proc, remaining - 1)
            return
        if not 0 < hwnd < 2**64 or not demo_owner(hwnd, proc.pid):
            self.finish_demo()
            self.status_text("无法核实体验窗口", "已取消体验，未共享桌面。", DANGER)
            return
        self.demo_hwnd = hwnd
        self.start(f"逐个点击红色圆点，直到全部命中。然后在输入框里输入{self.zone}联调成功。",
                   demo_hwnd=hwnd)

    def finish_demo(self):
        if not self.demo_window:
            return False
        proc = self.demo_window
        passed = self.demo_passed or demo_complete(self.demo_out)
        # Terminating only a venv redirector can leave the real Tk child behind.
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
        self.demo_window = None
        self.demo_hwnd = None
        self.demo_out = None
        self.scope.config(text=self.scope_text())
        for control in (self.demo, self.go, self.mic, self.link_button):
            control.config(state="normal")
        return passed

    def start(self, task="", mic=False, demo_hwnd=None):
        self.autostart = False
        if self.session is not None or self.closing:
            return
        if self.demo_window and (not demo_hwnd or demo_hwnd != self.demo_hwnd):
            return
        self.discard_stale_standby()
        if self.key is not None:
            os.environ["LIVE_KEY"] = self.key.get().strip()
        if not self.server and not os.getenv("LIVE_KEY", "").strip():
            self.status_text("缺少会话密钥", "请填写与服务端相同的 LIVE_KEY。", DANGER)
            return
        try:
            desk = Desk(demo_hwnd if demo_hwnd is not None else self.args.hwnd, self.args.size)
            if demo_hwnd and (not self.demo_window or not demo_owner(desk.hwnd, self.demo_window.pid)):
                raise ValueError("demo window changed")
        except (ValueError, OSError):
            self.finish_demo()
            self.status_text("目标窗口不可用", "请确认窗口仍在当前桌面。", DANGER)
            return
        try:
            self.session = Session(self.relay.get(), desk, task=task, mic=mic, notify=self.session_event,
                                   preview=self.preview.get(), timeout=self.args.timeout or (120 if demo_hwnd else 0),
                                   once=bool(demo_hwnd), out=self.demo_out if demo_hwnd else self.args.out)
        except ValueError:
            self.finish_demo()
            self.status_text("无法启动会话", "请将 SKYDIVE_SETTLE_MS 设为 0 至 2000 的整数，或清除此环境变量。", DANGER)
            return
        self.failed = False
        self.connecting = True
        if demo_hwnd and self.demo_cancelled:
            self.session.close()
            self.session = None
            self.connecting = False
            self.finish_demo()
            self.status_text("体验已停止", "没有共享桌面。")
            return
        if self.demo:
            self.demo.config(state="disabled")
        if demo_hwnd:
            self.go.config(state="disabled")
            self.mic.config(state="disabled")
        standby, self.standby = self.standby, None
        self.thread = threading.Thread(target=self.work, args=(self.session, standby), daemon=True)
        self.link_button.config(text="取消连接", state="normal")
        self.relay.config(state="disabled")
        if self.key is not None:
            self.key.config(state="disabled")
        self.connection.config(text="●  连接中", fg=BLUE)
        self.status_text("正在连接", f"正在建立{self.zone}加密通道，首次连接可能需要数十秒。" if self.server
                         else "正在与 FlashCUA 服务协商画面尺寸。", BLUE)
        if task or mic:
            self.collapse_panel()
        self.thread.start()

    def session_event(self, event, **fields):
        # Publish "closed" only after run_session has restored LIVE_KEY.
        if event == "error" and self.connecting and self.session and self.session.over.is_set():
            return
        if event != "closed":
            self.post(event, **fields)

    def work(self, session, standby):
        status = "error"
        try:
            from .__main__ import run_session
            status = run_session(session, self.server, standby)
        except Exception as e:
            self.post("error", code=type(e).__name__)
        finally:
            self.post("closed", status=status)

    def toggle(self):
        if self.session:
            self.session.close()
            self.link_button.config(text="断开中", state="disabled")
        else:
            self.start()

    def toggle_mic(self):
        if self.demo_window or self.disconnecting():
            return
        if self.session is None:
            self.start(mic=True)
        else:
            if not self.recording:
                self.collapse_panel()
            self.session.listen(not self.recording)

    def disconnecting(self):
        if self.closing or (self.session and self.session.over.is_set()):
            self.status_text("正在断开", "请等待断开完成，再重新发送指令或开启麦克风。")
            return True
        return False

    def send(self):
        if self.demo_window or self.disconnecting():
            return
        if self.placeholder:
            self.editor.focus_set()
            return
        task = self.editor.get("1.0", "end-1c").strip()
        if not task:
            self.editor.focus_set()
            return
        if self.session is None:
            self.start(task=task)
            if not self.session:
                return
        else:
            self.collapse_panel()
            self.session.say(task)
        self.editor.delete("1.0", "end")
        self.editor.edit_reset()

    def stop(self):
        # May be called on the global keyboard hook thread. No Tk here.
        self.autostart = False
        current = self.session
        if current:
            if self.connecting:
                current.close()
                self.post("cancelling", source=current)
            else:
                current.stop()
        elif self.demo_window or self.demo_starting:
            self.demo_cancelled = True

    def close(self):
        self.closing = True
        self.autostart = False
        if self.standby:
            self.standby.close()
        if self.session:
            self.session.close()
            self.status_text("正在退出", "正在释放控制并关闭麦克风。")
        elif self.demo_window:
            self.demo_cancelled = True
            self.status_text("正在退出", "正在关闭体验窗口。")
        else:
            self.root.destroy()

    def post(self, event, **fields):
        if event == "preview":
            self.last_preview = fields["image"], fields["pointer"]
        else:
            self.messages.put((event, fields))

    def poll(self):
        while not self.messages.empty():
            event, data = self.messages.get_nowait()
            self.update(event, data)
        if self.closing and not self.session and not self.demo_window:
            self.root.destroy()
            return
        self.discard_stale_standby()
        if self.demo_window and self.session and not self.demo_cancelled and not self.demo_passed:
            if self.demo_window.poll() is not None:
                self.demo_cancelled = True
                self.session.close()
            elif demo_complete(self.demo_out):
                # The target confirmed its actual text and all three hits.
                # Do not wait for a speculative model "done" or the 120 s timeout.
                self.demo_passed = True
                self.session.stop()
        focus = user.GetForegroundWindow()
        if focus and pid(focus) != os.getpid():
            self.last_foreground = focus
        if self.hud and self.root.state() == "normal":
            self.hud.destroy()
            self.hud = None
        if self.last_preview and self.preview.get() and self.root.state() == "normal":
            self.draw_preview()
        self.root.after(50, self.poll)

    def update(self, event, d):
        if event == "standby" and not self.session and self.standby is d.get("source"):
            if d["success"]:
                self.connection.config(text=f"●  {self.zone}待命", fg=GREEN)
                if not self.demo_window and not self.demo_passed:
                    self.status_text("尚未共享桌面", "加密通道已准备好。发送指令后共享桌面，或点击“试一试”只操作体验窗口。")
            else:
                self.standby = None
                self.connection.config(text="●  未连接", fg=MUTED)
                self.status_text(f"{self.zone}暂未就绪", "尚未共享桌面。可点击连接重试。", DANGER)
        elif event == "cancelling" and self.session is d["source"]:
            self.status_text("已取消连接", "正在关闭通道，不会继续执行本次指令。")
            self.restore()
        elif event == "ready":
            if not self.session or self.session.over.is_set():
                return
            self.connecting = False
            self.link_button.config(text="断开")
            self.connection.config(text="●  已连接", fg=GREEN)
            self.status_text("已就绪", "仅共享体验窗口，麦克风关闭。" if self.demo_window
                             else "正在共享画面，输入指令或开启麦克风即可操作。", GREEN)
        elif event == "sent":
            self.status_text("执行中", "已发送指令，按 Esc 可随时停止。", BLUE)
        elif event == "paused":
            self.status_text("已暂停", "请切回指定窗口，恢复后将重新采集画面。")
        elif event == "rtt":
            self.rtt.config(text=f"往返 {d['value']:.1f} ms")
        elif event == "step":
            self.status_text(f"第 {d['n']} 步  ·  {STEPS.get(d['name'], '操作')}",
                             f"从源帧采集到本次操作耗时 {d['elapsed']} ms。", BLUE)
        elif event == "result":
            self.status_text(STEPS[d["status"]], d["text"] or "任务已结束，可继续发送指令。",
                             DANGER if d["status"] == "fail" else GREEN)
            if not self.recording and not self.demo_window:
                self.restore()
        elif event == "reject":
            self.status_text("已拒绝该操作", "坐标、焦点或输入校验未通过，正在等待新画面。", DANGER)
        elif event == "stopped":
            self.clear_drawing()
            if self.demo_window:
                self.status_text("体验完成" if self.demo_passed else "体验已停止",
                                 "正在关闭体验窗口。", GREEN)
            else:
                self.status_text("已停止", "已释放输入。仍在共享画面，可继续下达指令。", GREEN)
                self.restore()
        elif event == "drawing":
            self.draw(d)
        elif event == "mic":
            self.recording = d["enabled"]
            self.root.title(("● 录音中   " if self.recording else "") + self.title)
            self.mic.config(text="●  关闭麦克风" if self.recording else "开启麦克风",
                            bg=GREEN if self.recording else "#EAF4F2",
                            fg=PAPER if self.recording else GREEN)
            if self.recording:
                self.voice.config(text="●  录音中，等待语音指令")
                self.voice.pack(fill="x", after=self.detail, pady=4)
            else:
                self.latest_text = ""
                self.voice.pack_forget()
                self.voice.config(text="")
            self.resize()
            if self.hud:
                self.hud_label.configure(text=self.hud_text())
        elif event in {"words", "heard"}:
            self.latest_text = display_text(d["text"] if event == "heard" else self.latest_text + d["text"])[-60:]
            self.voice.config(text=("已识别    " if event == "heard" else "正在听    ") + self.latest_text[-60:])
            if event == "heard":
                self.latest_text = ""
                self.status_text("已收到语音指令", "正在等待下一步操作。", BLUE)
            self.resize()
        elif event in {"asr_error", "mic_error"}:
            msg = "语音服务未就绪" if event == "asr_error" else "麦克风不可用"
            self.status_text(msg, "可继续使用文字指令。请检查语音服务及麦克风权限。", DANGER)
            self.restore()
        elif event in {"error", "stuck", "server_error", "release_error"}:
            self.failed = True
            msg = {
                "ConnectionError":"检查地址、密钥、TCP 会合及 UDP 网络。",
                "NotReady":f"{self.zone}模型尚未就绪。预热完成后请重新连接。",
                "SSHException":f"无法建立{self.zone} SSH 通道。请检查连接配置与网络。",
                "SSHConfigError":f"请核对本机 SSH 配置中的{self.zone}站点和凭据路径。",
                "AuthenticationException":f"{self.zone}登录失败，请检查本机连接配置。",
                "HostKeyError":f"{self.zone}主机公钥缺失或不符。请向管理员核对后再连接。",
                "BadHostKeyException":f"主机密钥发生变化，已停止连接。请核对{self.zone}主机身份。",
                "RuntimeError":f"暂时无法连接{self.zone}。请确认网络可达后重试。",
                "FileNotFoundError":"找不到 livenet.dll，请先构建传输库。",
                "TimeoutError":"服务未在 30 秒内就绪，请检查模型加载进度。",
                "ValueError":"请填写可信内网地址及端口，并核对窗口参数。",
                "gaierror":"无法解析服务地址，请检查主机名。",
            }.get(d.get("code"), "请检查服务状态和当前 Windows 桌面。")
            if event == "release_error":
                msg = "系统拒绝了按键释放，请手动检查修饰键和鼠标。"
            self.status_text("操作异常", msg, DANGER)
            self.restore()
        elif event == "closed":
            self.connecting = False
            demo = self.demo_window is not None
            passed = self.finish_demo()
            if self.demo:
                self.demo.config(state="normal")
                self.go.config(state="normal")
                self.mic.config(state="normal")
            self.clear_drawing()
            self.clear_preview()
            self.session = None
            self.latest_text = ""
            if self.recording:
                self.update("mic", {"enabled": False})
            self.link_button.config(text="重新连接", state="normal")
            self.relay.config(state="normal")
            if self.key is not None:
                self.key.config(state="normal")
            self.rtt.config(text="")
            self.connection.config(text="●  未连接", fg=MUTED)
            if demo and passed and not self.failed:
                self.status_text("体验完成", "3 个目标已命中，中文输入正确。仅共享了体验窗口，现已断开。", GREEN)
                self.prepare_gateway()
            elif demo and not self.failed:
                self.status_text("体验已结束", "未完成全部目标。可点击“试一试”重试。")
            elif d["status"] == "stopped" and not self.failed:
                self.status_text("已停止", "本次连接已取消。需要继续时请重新发送指令。")
            elif not self.failed:
                self.status_text("已断开", "重新连接后需下达新指令，旧指令不会继续执行。")
            self.restore()
            self.resize()

    def clear_drawing(self):
        if self.drawing:
            self.drawing.destroy()
            self.drawing = None

    def draw(self, d):
        """Local, capture-excluded screen annotations; no desktop input."""
        self.clear_drawing()
        _, name, args, _ = d["step"]
        if name == "clear":
            return
        view = d["view"]
        x, y, w, h = view.box
        def point(i):
            a, b = view.map(args[i], args[i + 1], d["units"])
            return a - x, b - y
        overlay = self.drawing = tk.Toplevel(self.root)
        overlay.withdraw()
        overlay.overrideredirect(True)
        overlay.attributes("-topmost", True)
        overlay.attributes("-transparentcolor", "#010203")
        canvas = tk.Canvas(overlay, bg="#010203", width=w, height=h, highlightthickness=0)
        canvas.pack()
        p, q = point(0)
        if name == "point":
            canvas.create_oval(p-15, q-15, p+15, q+15, outline="#FE3556", width=4)
        elif name == "mark":
            canvas.create_oval(p, q, *point(2), outline="#FE3556", width=4)
        elif name == "arrow":
            canvas.create_line(p, q, *point(2), fill="#FE3556", width=4, arrow="last")
        else:
            item = canvas.create_text(p, q, text=display_text(args[2]), fill=PAPER, font=(FONT, 12, "bold"))
            canvas.tag_lower(canvas.create_rectangle(*canvas.bbox(item), fill=INK))
        if passive(overlay):
            overlay.deiconify()
            hwnd = user.GetAncestor(overlay.winfo_id(), 2)
            user.SetWindowPos(W.HWND(hwnd), W.HWND(-1), x, y, w, h, 0x10)
            passive(overlay)
            if name != "note":
                overlay.after(5000, self.clear_drawing)
        else:
            self.clear_drawing()


def show(args):
    root = tk.Tk()
    panel = Panel(root, args)
    try:
        with Escape(panel.stop):
            root.mainloop()
    except OSError:
        # pythonw has no diagnostic console. Never start without the stop hook.
        if panel.standby:
            panel.standby.close()
        root.destroy()
        user.MessageBoxW(None, "无法启用全局 Esc 急停，已取消启动。请检查桌面权限。", "Skydive NPU", 16)
        return 1
    return 0
