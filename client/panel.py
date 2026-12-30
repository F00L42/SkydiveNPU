"""Tk control panel. UI and transcripts are transient and stay off disk."""
import ctypes as C
import json
import os
import queue
import threading
import time
import tkinter as tk
from ctypes import wintypes as W
from tkinter import font

from PIL import Image, ImageTk

from deploy import sites

from .desktop import Desk, Interrupted, Takeover, pid, user
from .escape import Escape, last_input
from .reference import ROOT
from .session import PACES, TEAM_TEXT_LIMIT, Session
from .pacing import TIMINGS
from .activity import Activity, STEPS
from .overlay import Drawings, work_area, wrap_message
from .strip import StatusPill, placement
from .panel_widgets import (BLUE, COAL, DANGER, FONT, GREEN, INK, LINE, MUTED, PAPER, SILVER,
                            LogView, Microphone, button, composer, control, frame,
                            app_icon, glyph, keyboard_glyph, label, primary)


PREFS = ROOT / "runs" / "panel-settings.json"


def preferences():
    try:
        data = json.loads(PREFS.read_text("utf8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def auto_collapse():
    return preferences().get("collapse") is not False


REJECTIONS = {
    "focus": ("前台已变化", "正在获取新画面。"),
    "stale": ("正在重新观察", "画面已更新，已跳过上一步。"),
    "user": ("手动接管", "已暂停输入。"),
    "blocked": ("输入受限", "请检查窗口范围和权限。"),
    "invalid": ("跳过无效动作", "正在重新定位。"),
    "repeat": ("重复操作", "已跳过重复输入。"),
}
GUARDS = {
    "model_timeout": ("推理排队超时", "请先核对已执行的步骤，再重新下达指令。"),
    "model_slow": ("推理超时", "请先核对已执行的步骤，再重新下达指令。"),
    "hold_timeout": ("已松开按键", "等待时间过长，请确认画面后重新下达指令。"),
    "asr_busy": ("语音服务繁忙", "请稍后重开麦克风，或使用文字。"),
    "too_many": ("指令过多", "请重新下达指令。"),
    "focus": ("失去焦点", "请切回目标窗口后重新下达指令。"),
    "stale": ("画面未更新", "请在画面稳定后重新下达指令。"),
    "user": ("手动接管", "请重新下达指令。"),
    "blocked": ("输入受限", "请检查窗口和桌面权限。"),
    "invalid": ("动作无效", "请换一种说法再试。"),
    "repeat": ("重复操作", "请确认当前画面后重新下达指令。"),
}


def logo(side, demo=False):
    image = app_icon(demo)
    return ImageTk.PhotoImage(image.resize((side, side), Image.Resampling.LANCZOS))


def exempt(window):
    """Do not include the local UI in desktop capture on recent Windows."""
    hwnd = user.GetAncestor(window.winfo_id(), 2)
    user.SetWindowDisplayAffinity.argtypes = [W.HWND, W.DWORD]
    return user.SetWindowDisplayAffinity(hwnd, 0x11)  # WDA_EXCLUDEFROMCAPTURE


def passive(window, *, controls=False):
    """Marks pass clicks through. Strip and dismiss button have their own windows."""
    window.update_idletasks()
    hwnd = user.GetAncestor(window.winfo_id(), 2)
    user.GetWindowLongPtrW.argtypes = [W.HWND, C.c_int]
    user.GetWindowLongPtrW.restype = C.c_ssize_t
    user.SetWindowLongPtrW.argtypes = [W.HWND, C.c_int, C.c_ssize_t]
    user.SetWindowLongPtrW.restype = C.c_ssize_t
    flags = user.GetWindowLongPtrW(hwnd, -20)
    mask = 0x08080080 | (0 if controls else 0x20)  # NOACTIVATE | LAYERED | TOOLWINDOW
    user.SetWindowLongPtrW(hwnd, -20, flags | mask)
    return user.GetWindowLongPtrW(hwnd, -20) & mask == mask and exempt(window)


def external_window(hwnd):
    """Remember an external window by HWND and owner, never its title."""
    owner = pid(hwnd) if hwnd else None
    if (owner and owner != os.getpid() and user.IsWindowVisible(hwnd)
            and not user.IsIconic(hwnd)):
        return hwnd, owner
    return None


def give_focus(source, target):
    """One attempt only. Never redirect a different foreground application."""
    if (source and pid(source) == os.getpid() and target
            and external_window(target[0]) == target
            and user.GetForegroundWindow() == source):
        user.SetForegroundWindow(target[0])
    return external_window(user.GetForegroundWindow())


def show_passive(window, *, controls=False):
    """Some Tk builds activate a Toplevel while mapping its native wrapper."""
    before = external_window(user.GetForegroundWindow())
    prepare = (lambda w: passive(w, controls=True)) if controls else passive
    if not prepare(window):
        return False
    window.deiconify()
    ok = prepare(window)
    wrapper = user.GetAncestor(window.winfo_id(), 2)
    if wrapper and user.GetForegroundWindow() == wrapper:
        # Repair only focus taken by this particular overlay. If Windows
        # refuses, let the caller remove the overlay instead of retrying.
        return bool(give_focus(wrapper, before)) and ok
    return ok


def display_text(value):
    return value.replace("\0", "").encode("utf-8", "replace").decode("utf-8")


class Panel:
    ui_failed = False
    offline = False
    strip_area = strip_check = None
    pending_services = False
    site_dialog = None
    batching = log_dirty = status_dirty = notice_dirty = False
    title = "桌面助手"
    dock = pace = speed = None
    queue_waiting = False
    starting_mic = False

    def __init__(self, root, args):
        self.root, self.args = root, args
        self.server = getattr(args, "server", None)
        self.session = self.thread = self.standby = None
        self.last_foreground = external_window(user.GetForegroundWindow())
        self.halted = self.pending_draft = self.draft_changed = False
        self.closing = self.recording = self.connecting = self.failed = False
        self.autostart = bool(args.task or args.mic)
        if args.mic and not args.task:
            # Withdraw before the first geometry pass. Even a briefly mapped
            # panel would take focus away from the user's current application.
            root.withdraw()
        self.messages = queue.SimpleQueue()
        self.hud = self.drawing = None
        self.strip_bottom = False
        self.activity = Activity()
        self.log_open = False
        self.feedback = ""
        self.transcript = ""
        self.hud_status = "已就绪"
        native_scale = root.winfo_fpixels("1i") / 96
        left, top, right, bottom = work_area(root)
        # Leave room for the native caption, borders and top margin. When
        # the relay fields or the tour are visible, the log can scroll sooner.
        self.available_height = max(260, bottom - top - max(64, round(48 * native_scale)))
        self.scale = min(native_scale, self.available_height / 540,
                         (right - left - 28) / 424)
        self.strip_scale = self.scale
        if self.scale < native_scale:
            root.tk.call("tk", "scaling", self.scale * 96 / 72)
        self.px = px = lambda v: max(1, round(v * self.scale))
        self.width = px(424)
        self.content_width = self.width - 2 * px(15)
        self.icon = logo(px(32), self.offline)
        self.icons = {name: glyph(name, color, px(size)) for name, color, size in (
            ("stop", "#FF9299", 15), ("settings", MUTED, 17),
            ("down", MUTED, 13), ("up", BLUE, 13))}
        self.icons["keyboard"] = keyboard_glyph(px, False)
        self.icons["typing"] = keyboard_glyph(px, True)
        self.dots = {color: glyph("dot", color, px(12)) for color in (MUTED, GREEN, BLUE, DANGER)}
        prefs = preferences()
        self.collapse = tk.BooleanVar(root, value=prefs.get("collapse") is not False)
        dock, pace = prefs.get("dock"), prefs.get("pace")
        self.dock = tk.StringVar(root, dock if dock in ("left", "right") else "center")
        self.pace = tk.StringVar(root, pace if pace in tuple(PACES) else "balanced")
        self.pace_enabled = not args.hwnd and "SKYDIVE_SETTLE_MS" not in os.environ
        speed = prefs.get("action_speed")
        self.speed = tk.StringVar(root, speed if speed in tuple(TIMINGS) else "balanced")
        root.title(self.title)
        root.iconphoto(True, self.icon)
        root.configure(bg=PAPER)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.body = body = frame(root, padx=px(15), pady=px(12))
        body.pack(fill="both", expand=True)
        head = frame(body)
        head.pack(fill="x", pady=(0, px(10)))
        self.dot = label(head, "", image=self.dots[MUTED])
        self.dot.pack(side="left", padx=(px(2), px(5)))
        self.connection = label(head, "未连接", 10, MUTED, True)
        self.connection.pack(side="left")
        self.link_button = button(head, "断开", self.toggle, size=9)
        self.settings = tk.Menubutton(head, image=self.icons["settings"], text="设置",
            bg=PAPER, activebackground="#EFF3FA", relief="flat", bd=0, highlightthickness=0,
            cursor="hand2", takefocus=True, padx=px(5), pady=px(5), direction="below")
        self.settings.pack(side="right", padx=(px(6), px(4)))
        self.menu = tk.Menu(self.settings, tearoff=False, font=(FONT, 10))
        self.settings.configure(menu=self.menu)
        self.menu.add_checkbutton(label="自动收起", variable=self.collapse,
                                  command=self.save_settings)
        self.menu.add_separator()
        self.menu.add_command(label="连接并共享窗口" if args.hwnd else "连接并共享桌面",
                              command=self.toggle)
        self.menu.add_command(label="清除屏幕标注", command=self.clear_drawing)
        locations = tk.Menu(self.menu, tearoff=False, font=(FONT, 10))
        for value, title in (("left", "左上"), ("center", "顶部居中"), ("right", "右上")):
            locations.add_radiobutton(label=title, value=value, variable=self.dock,
                                      command=self.change_dock)
        self.menu.add_cascade(label="悬浮条位置", menu=locations)
        modes = (("deliberate", "谨慎"), ("balanced", "均衡"), ("fast", "快速"))
        if not args.hwnd:
            actions = tk.Menu(self.menu, tearoff=False, font=(FONT, 10))
            for mode, title in modes:
                actions.add_radiobutton(label=title, value=mode, variable=self.speed,
                                        command=self.change_speed)
            self.menu.add_cascade(label="键鼠速度", menu=actions)
        if self.pace_enabled:
            speeds = tk.Menu(self.menu, tearoff=False, font=(FONT, 10))
            for mode, title in modes:
                speeds.add_radiobutton(label=f"{title}  ·  {PACES[mode]} ms", value=mode,
                                       variable=self.pace, command=self.change_pace)
            self.menu.add_cascade(label="操作后等待画面", menu=speeds)
        if self.server:
            self.menu.add_command(label="服务…", command=self.services)
        self.log_button = button(head, "实时日志 ", self.toggle_log, image=self.icons["down"], size=9)
        self.log_button.config(compound="right")
        self.log_button.pack(side="right", padx=px(4))

        self.relay = tk.Entry(body, font=("Consolas", 11), bg=PAPER, fg=INK, bd=0,
                              highlightthickness=1, highlightbackground=LINE, highlightcolor=BLUE)
        self.relay.insert(0, args.relay)
        self.key = None
        if not self.server:
            self.relay.pack(fill="x", ipady=px(5), pady=(0, px(8)))
            if not os.getenv("LIVE_KEY", "").strip():
                entry = frame(body)
                entry.pack(fill="x", pady=(0, px(8)))
                label(entry, "会话密钥", 9, MUTED).pack(side="left")
                self.key = tk.Entry(entry, show="•", font=("Consolas", 11), bg=PAPER, fg=INK,
                                    bd=0, highlightthickness=1, highlightbackground=LINE,
                                    highlightcolor=BLUE)
                self.key.pack(fill="x", padx=(px(8), 0), expand=True, ipady=px(5))

        actions, focus = composer(body, px)
        self.mic = Microphone(actions, px, self.toggle_mic)
        self.mic.pack(side="right", anchor="s")
        self.keyboard_open = False
        self.keyboard_button = control(actions, "输入指令…", self.icons["keyboard"],
                                       self.toggle_keyboard, px, color=SILVER)
        self.keyboard_button.config(anchor="w")
        self.keyboard_button.pack(side="left", fill="x", expand=True)
        self.halt = control(actions, "停止", self.icons["stop"], self.stop, px, color="#FFABAF")
        self.keyboard = frame(actions)
        self.go = primary(self.keyboard, px, self.send)
        self.go.pack(side="right", anchor="s", padx=px(6))
        self.editor = tk.Text(self.keyboard, width=1, height=1, wrap="char", font=(FONT, -px(15)),
                              undo=True, exportselection=False, fg=PAPER, bg=COAL,
                              insertbackground=PAPER, bd=0,
                              relief="flat", highlightthickness=0)
        self.editor.pack(side="left", fill="x", expand=True, pady=px(4))
        self.editor.bind("<<Modified>>", self.fit_draft)
        self.editor.bind("<Configure>", self.fit_draft)
        self.editor.bind("<Return>", self.enter)
        self.editor.bind("<Control-a>", self.select_all)
        for key, ctrl in (("d", self.mic), ("l", self.log_button), ("k", self.keyboard_button)):
            # Handle before Tk's Text bindings (Ctrl+K otherwise deletes text).
            def shortcut(event, button=ctrl):
                if event.widget not in (self.key, self.relay):
                    button.invoke()
                    return "break"
            self.editor.bind(f"<Control-{key}>", shortcut)
            root.bind(f"<Control-{key}>", shortcut)
        self.editor.bind("<FocusIn>", self.remove_hint)
        self.editor.bind("<FocusOut>", self.hint)
        self.editor.bind("<FocusIn>", lambda _: focus(True), add="+")
        self.editor.bind("<FocusOut>", lambda _: focus(False), add="+")
        self.prompt = label(self.editor, "输入指令…", 11, SILVER, padx=0, pady=0)
        self.prompt.bind("<Button-1>", lambda _: self.editor.focus_set())
        self.placeholder = False
        self.hint()

        self.notice = frame(body, bg="#F4F6F8", padx=px(12), pady=px(9))
        self.status = label(self.notice, "", 10, INK, True, justify="left", padx=0, pady=0)
        self.detail = label(self.notice, "", 10, MUTED, justify="left", padx=0, pady=0)
        self.detail_face = font.Font(root=root, font=self.detail["font"])
        self.status.pack(fill="x")
        self.note_width = self.content_width - 2 * px(12) - 4
        self.status.config(wraplength=self.note_width)
        self.detail.config(wraplength=self.note_width)
        self.detail.bind("<Button-1>", self.expand_detail)
        self.log_view = LogView(body, px, self.clear_log)
        self.resize()
        root.geometry(f"+{max(0, (left + right - self.width) // 2)}+{top+px(12)}")
        exempt(root)
        root.after(80, lambda: exempt(root))
        root.after(40, self.poll)
        self.prepare_gateway()
        if self.server is sites.SETUP:
            root.after_idle(self.services)
        elif self.autostart:
            root.after_idle(self.begin)

    def begin(self):
        # show() installs the physical Esc hook before entering the event loop.
        if self.autostart:
            self.start(self.args.task, self.args.mic)
        if not self.session:
            self.restore()

    def save_settings(self):
        data = {"collapse": self.collapse.get()}
        if self.dock is not None and self.dock.get() in ("left", "right"):
            data["dock"] = self.dock.get()
        if self.pace is not None and self.pace.get() in ("deliberate", "fast"):
            data["pace"] = self.pace.get()
        if self.speed is not None and self.speed.get() in ("deliberate", "fast"):
            data["action_speed"] = self.speed.get()
        try:
            PREFS.parent.mkdir(exist_ok=True, parents=True)
            PREFS.write_text(json.dumps(data), encoding="utf8")
        except OSError:
            self.status_text("设置未保存", "本次使用仍然生效。", DANGER)

    def change_pace(self):
        if self.session and not self.session.over.is_set():
            self.session.pace(self.pace.get())
        self.save_settings()

    def change_speed(self):
        if self.session and not self.session.over.is_set():
            self.session.action_speed(self.speed.get())
        self.save_settings()

    def change_dock(self):
        self.strip_bottom = False
        if self.hud:
            self.position_strip(self.pill.winfo_reqwidth(), self.pill.winfo_reqheight())
        self.save_settings()

    def drag_strip(self, x, y, released):
        area = work_area(self.root, x, y)
        left, _, right, _ = area
        third = (right - left) // 3
        dock = "left" if x < left + third else "right" if x > right - third else "center"
        if self.dock.get() != dock or self.strip_bottom or area != self.strip_area:
            self.dock.set(dock)
            self.strip_bottom = False
            self.fit_strip(area, move=True)
        if released:
            self.save_settings()

    def set_connection(self, text, color):
        self.dot.config(image=self.dots[color])
        self.connection.config(text=text, fg=color)

    def live_controls(self, connected):
        if connected:
            self.link_button.pack(side="left", padx=self.px(5))
        else:
            self.link_button.pack_forget()
            self.halt.pack_forget()
        self.menu.entryconfigure(2, label="断开连接" if connected else
                                 "连接并共享窗口" if self.args.hwnd else "连接并共享桌面")

    def fit_draft(self, event=None):
        # Rearm <<Modified>> for paste, undo and IME edits, without losing
        # evidence of a change between submitting the draft and sending SAY.
        if self.editor.edit_modified():
            self.draft_changed = True
            self.editor.edit_modified(False)
        if self.keyboard_open and self.editor.winfo_ismapped():
            lines = self.editor.count("1.0", "1.0 + 4 display lines", "displaylines")
            height = min(4, lines[0] if lines else 1)
            if height != int(self.editor["height"]):
                self.editor.config(height=height)
                self.root.after_idle(self.resize)

    def toggle_keyboard(self):
        self.keyboard_open = not self.keyboard_open
        if self.keyboard_open:
            self.keyboard_button.config(compound="none", image=self.icons["typing"])
            self.keyboard_button.pack_configure(fill="none", expand=False, anchor="s", padx=self.px(5))
            self.mic.config(compound="none")
            self.keyboard.pack(fill="x", expand=True, side="left")
        else:
            self.keyboard_button.focus_set()
            self.keyboard.pack_forget()
            self.keyboard_button.config(compound="left", image=self.icons["keyboard"],
                                        text="输入指令…" if self.placeholder or not self.editor.get(
                                            "1.0", "end-1c").strip() else "继续编辑")
            self.keyboard_button.pack_configure(fill="x", expand=True, anchor="w", padx=0)
            self.mic.config(compound="left")
        self.resize()
        if self.keyboard_open:
            self.editor.focus_set()

    def toggle_log(self):
        self.log_open = not self.log_open
        if self.log_open:
            self.log_view.pack(fill="both", expand=True)
            self.log_view.render(self.activity.rows)
            self.log_view.text.yview_moveto(1)
        else:
            self.log_view.pack_forget()
        self.log_button.config(image=self.icons["up" if self.log_open else "down"],
                               fg=BLUE if self.log_open else MUTED)
        self.show_notice()

    def clear_log(self):
        self.activity.clear()
        self.transcript = ""
        self.log_view.render(self.activity.rows)
        if self.status["text"] in ("完成", "未完成", "回答", "正在听", "已识别"):
            self.status_text("", "")

    def record(self, event, **fields):
        if not self.activity.push(event, **fields):
            return
        if self.log_open and self.batching:
            self.log_dirty = True
        elif self.log_open:
            self.log_view.render(self.activity.rows)

    def line(self, text, source="系统"):
        self.record("line", source=source, text=text)

    def prepare_gateway(self):
        """Warm only the authenticated channel. No QUIC, screen or audio yet."""
        if (self.server and self.server is not sites.SETUP
                and not self.closing and not self.standby and not self.session):
            from deploy.windows import Standby
            self.set_connection("准备中", BLUE)
            self.standby = Standby(self.server, self.post)

    def services(self):
        # Close *before* painting a settings window. Even a pending capture
        # from an old session must never see another service's invitation.
        if self.closing or self.pending_services:
            return
        self.autostart = False
        if self.site_dialog:
            self.site_dialog.window.lift()
            return
        if self.standby:
            self.standby.close()
            self.standby = None
            self.set_connection("未连接", MUTED)
        if self.session:
            self.pending_services = True
            self.session.close()
            self.status_text("正在断开", "正在释放控制并关闭麦克风。")
            return
        from .site_dialog import Services
        self.restore()
        self.site_dialog = Services(self)

    def switch_site(self, target):
        if self.session or self.pending_services:
            raise RuntimeError("an active session cannot be reassigned")
        self.server = self.args.server = target
        self.args.task, self.args.mic = "", False
        self.halted = self.pending_draft = self.draft_changed = False
        self.editor.delete("1.0", "end")
        self.keyboard_button.config(text="输入指令…")
        self.hint()
        self.editor.edit_reset()
        self.clear_log()
        self.status_text("", "")
        self.set_connection("未连接", MUTED)
        self.prepare_gateway()

    def discard_stale_standby(self):
        # Only an unused SSH channel can be discarded. A live or interrupted
        # QUIC session must finish normally and never be replayed.
        if not self.session and self.standby and self.standby.expired():
            self.standby.close()
            self.update("standby", {"source": self.standby, "success": False})

    def resize(self):
        self.root.update_idletasks()
        h = min(self.available_height, self.root.winfo_reqheight())
        if self.root.winfo_height() != h or self.root.winfo_width() != self.width:
            self.root.geometry(f"{self.width}x{h}")
            self.root.after_idle(self.keep_visible)

    def keep_visible(self, window=None):
        """Clamp our panel or service dialog to its current work area without activation."""
        root = self.root if window is None else window
        if root.state() != "normal" or root.overrideredirect() or not root.winfo_ismapped():
            return
        hwnd = user.GetAncestor(root.winfo_id(), 2)
        r = W.RECT()
        user.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
        if not hwnd or not user.GetWindowRect(hwnd, C.byref(r)):
            return
        left, top, right, bottom = work_area(root, (r.left + r.right)//2, r.top)
        x = max(left, min(r.left, right - (r.right - r.left)))
        y = max(top, min(r.top, bottom - (r.bottom - r.top)))
        if (x, y) != (r.left, r.top):
            user.SetWindowPos(W.HWND(hwnd), None, x, y, 0, 0, 0x215)

    def expand_detail(self, _event):
        if not self.log_open and self.detail.cget("cursor") == "hand2":
            self.inspect()

    def hint(self, event=None):
        # A hint is decoration, never editable, undoable or eligible for SAY.
        if not self.editor.get("1.0", "end-1c"):
            self.placeholder = True
            self.prompt.place(x=self.px(2), rely=.5, anchor="w")

    def remove_hint(self, event=None):
        if self.placeholder:
            self.prompt.place_forget()
            self.placeholder = False

    def select_all(self, event):
        self.editor.tag_add("sel", "1.0", "end-1c")
        return "break"

    def enter(self, event):
        if event.state & 1:
            return
        self.send()
        return "break"

    def status_text(self, title, message="", color=INK):
        self.status.configure(text=title, fg=color)
        self.feedback = " ".join(display_text(message).split())
        # The compact strip always shows a short status only. Never
        # mirror the transcript, history, or a model answer onto the desktop.
        if title.startswith("第 "):
            self.hud_status = f"{title}  ·  {self.feedback}"
        elif title == "正在听":
            self.hud_status = ""
        else:
            self.hud_status = title or ("正在连接" if self.connecting else "已就绪")
        if self.batching:
            self.status_dirty = True
            return
        self.show_notice()
        if self.hud:
            self.refresh_strip()

    def show_notice(self):
        self.notice_dirty = False
        # Expanded history already contains the action and model reply.
        title = self.status["text"]
        if not title or (self.log_open and (title.startswith("第 ") or title in
                {"完成", "未完成", "回答", "正在听", "已识别", "执行中"})):
            self.notice.pack_forget()
        else:
            text = self.feedback
            if text:
                more = "…  展开实时日志"
                lines = max(1, self.px(92) // self.detail_face.metrics("linespace"))
                layout, clipped = wrap_message(text[:320], self.note_width, lines,
                                               self.detail_face.measure, more)
                self.detail.config(text=layout, cursor="hand2" if clipped else "")
                # Fallback glyphs can measure differently in a Tk label.
                if (len(text) > 320 and not clipped) or self.detail.winfo_reqheight() > self.px(92):
                    lo, hi = 0, min(320, len(text))
                    while lo < hi:
                        mid = (lo + hi + 1) // 2
                        self.detail.config(text=text[:mid] + more)
                        if self.detail.winfo_reqheight() <= self.px(92):
                            lo = mid
                        else:
                            hi = mid - 1
                    self.detail.config(text=text[:lo] + more, cursor="hand2")
                self.detail.pack(fill="x", pady=(self.px(4), 0))
            else:
                self.detail.config(text="")
                self.detail.pack_forget()
            self.notice.pack(fill="x", pady=(self.px(9), 0),
                             before=self.log_view if self.log_open else None)
        self.resize()

    def hud_content(self):
        if self.connecting:
            return False, self.hud_status, "取消"
        status = self.hud_status
        if status == "已就绪" and self.session and not self.session.suspended.is_set():
            status = "共享窗口中" if self.args.hwnd else "共享桌面中"
        return None if self.starting_mic else self.recording, status, "暂停"

    def wait_for_window(self):
        if self.pending_draft:
            hint = "点击窗口后发送，Esc 取消并保留草稿。"
        elif self.recording:
            hint = "选好窗口后再说出指令。"
        else:
            hint = "点击窗口后继续，Esc 取消。"
        self.status_text("请切到目标窗口", hint)

    def collapse_panel(self, entry="say"):
        """Hand off once for an explicit request. The session waits for a valid frame."""
        if entry not in {"say", "mic", "heard", "connect"}:
            raise ValueError("unknown handoff entry")
        if not self.session or self.closing or self.session.over.is_set() or self.session.cancel.is_set():
            return
        started = time.perf_counter()
        focus = user.GetForegroundWindow()
        mine = bool(focus and pid(focus) == os.getpid())
        speech = entry == "heard"
        requested = entry != "connect" and (not speech or (mine and self.recording))
        draft = requested and speech and not self.placeholder and bool(self.editor.get("1.0", "end-1c").strip())
        transfer = requested and not draft and self.collapse.get()
        desk = self.session.desk
        if transfer and mine:
            if desk.hwnd:
                if (self.args.activate and desk.belongs(desk.hwnd)
                        and user.GetForegroundWindow() == focus):
                    desk.activate()
            else:
                # Try while our panel still has foreground rights, before
                # minimizing it. A user switching away wins the race.
                give_focus(focus, self.last_foreground)
        if transfer and self.root.state() == "normal":
            self.root.withdraw()
            self.indicator()
        elif self.root.state() == "withdrawn" and not self.hud:
            self.indicator()
        actual = external_window(user.GetForegroundWindow())
        ok = bool(actual and (not desk.hwnd or desk.belongs(actual[0])))
        self.session.handoff(entry, mine, ok, round((time.perf_counter() - started) * 1000, 3))
        if ok:
            self.last_foreground = actual
        elif draft:
            self.status_text("请切到目标窗口", "正在编辑的指令已保留。要继续语音操作，请点击目标窗口。")
        elif requested:
            self.wait_for_window()

    def indicator(self):
        if self.hud or not self.session or self.root.state() == "normal":
            return
        hud = self.hud = tk.Toplevel(self.root)
        hud.withdraw()
        hud.overrideredirect(True)
        hud.attributes("-topmost", True)
        hud.attributes("-alpha", .96)
        hud.attributes("-transparentcolor", StatusPill.key)
        hud.configure(bg=StatusPill.key)
        self.strip_area = self.current_area()
        self.strip_scale = self.fit_scale(self.strip_area, self.scale)
        self.pill = StatusPill(hud, self.strip_px, {
            "pause": self.pause, "mic": self.toggle_mic, "stop": self.stop,
            "keyboard": self.compose, "details": self.inspect,
        }, self.position_strip, drag=self.drag_strip)
        self.refresh_strip()
        if not show_passive(hud, controls=True):
            hud.destroy()
            self.hud = None
            # Never leave a live microphone behind an invisible window.
            self.failed = True
            self.session.close()
            self.status_text("悬浮条不可用", "请检查桌面权限。", DANGER)
            self.restore()
        else:
            self.strip_check = time.monotonic() + .25

    def refresh_strip(self):
        self.pill.show(*self.hud_content(), working=bool(self.halt.winfo_manager()))

    def current_area(self):
        if not self.strip_area:
            return work_area(self.root)
        left, top, right, bottom = self.strip_area
        return work_area(self.root, (left+right)//2, (top+bottom)//2)

    def strip_px(self, value):
        return max(1, round(value * self.strip_scale))

    @staticmethod
    def fit_scale(area, scale):
        left, top, right, bottom = area
        return min(scale, (right-left)/520, (bottom-top)/80)

    def fit_strip(self, area, *, dpi=0, move=False):
        scale = self.fit_scale(area, dpi/96 if dpi else self.strip_scale)
        changed = self.strip_area != area
        self.strip_area = area
        if abs(self.strip_scale-scale) > .01:
            self.strip_scale = scale
            self.pill.rescale(self.strip_px)
        elif move or changed:
            self.position_strip(self.pill.winfo_reqwidth(), self.pill.winfo_reqheight())

    def position_strip(self, width, height):
        # Windows can paint the new canvas through the *previous* layered
        # window extent during a resize. Hold the native surface at its
        # per-monitor maximum. Only the visible child and its hit area move.
        dock = self.dock.get()
        gap = self.strip_px(12)
        available = self.strip_area[2] - self.strip_area[0]
        outer = max(width, min(self.strip_px(496), available - 2*gap))
        center = (available-width)//2 - (available-outer)//2
        offset = {"left": 0, "right": outer-width}.get(dock, center)
        self.hud.geometry(placement(self.hud, self.strip_area, dock,
                                    self.strip_bottom, outer, height, gap))
        self.pill.place(x=offset, y=0, width=width, height=height)

    def compose(self):
        if not self.session or self.disconnecting() or self.connecting:
            return
        self.restore()
        if not self.keyboard_open:
            self.toggle_keyboard()
        self.editor.focus_set()

    def inspect(self):
        self.restore()
        if self.activity.rows and not self.log_open:
            self.toggle_log()
        if self.status["text"] in ("完成", "未完成", "回答"):
            for i, row in reversed(list(enumerate(self.activity.rows, 1))):
                if row.source == "结果":
                    self.log_view.reveal(i)
                    break

    def make_room(self, hwnd):
        """Session thread. Do not touch Tk or wait indefinitely on the UI."""
        ready = threading.Event()
        moved = threading.Event()
        current = self.session
        if current and self.hud:
            self.post("obstructed", _session=current, hwnd=hwnd, moved=moved, ready=ready)
            current.cancel.wait_for(ready, .12, lambda: last_input() > current.armed_at)
            if current.cancel.is_set() or current.over.is_set() or current is not self.session:
                raise Interrupted()
            if last_input() > current.armed_at:
                raise Takeover()
            return moved.is_set()
        return False

    def restore(self):
        if self.hud:
            self.hud.destroy()
            self.hud = None
        if self.root.state() in ("iconic", "withdrawn"):
            self.root.deiconify()
        self.flush()

    def start(self, task="", mic=False):
        self.autostart = False
        if self.session is not None or self.closing or self.pending_services or self.site_dialog:
            return
        if self.server is sites.SETUP:
            self.services()
            return
        self.discard_stale_standby()
        if self.key is not None:
            os.environ["LIVE_KEY"] = self.key.get().strip()
        if not self.server and not os.getenv("LIVE_KEY", "").strip():
            self.status_text("缺少会话密钥", "请填写会话密钥。", DANGER)
            return
        try:
            desk = Desk(self.args.hwnd, self.args.size)
            desk.make_room = self.make_room
        except (ValueError, OSError):
            self.status_text("目标窗口不可用", "请选择当前桌面的窗口。", DANGER)
            return
        try:
            session = Session(self.relay.get(), desk, task=task, mic=mic,
                              notify=lambda event, **d: self.session_event(event, _session=session, **d),
                              timeout=self.args.timeout or 0, out=self.args.out)
            if self.pace is not None and self.pace_enabled:
                session.settle_ms = PACES[self.pace.get()]
            if self.speed is not None and not self.args.hwnd and self.speed.get() != "balanced":
                session.action_speed(self.speed.get())
            self.session = session
        except ValueError:
            self.status_text("无法启动会话", "请检查 SKYDIVE_SETTLE_MS 设置。", DANGER)
            return
        self.failed = self.halted = False
        self.connecting = True
        standby, self.standby = self.standby, None
        self.thread = threading.Thread(target=self.work, args=(self.session, standby), daemon=True)
        self.live_controls(True)
        self.link_button.config(text="取消", state="normal")
        self.relay.config(state="disabled")
        if self.key is not None:
            self.key.config(state="disabled")
        self.set_connection("连接中", BLUE)
        self.status_text("", "")
        self.collapse_panel("say" if task else "mic" if mic else "connect")
        self.thread.start()

    def session_event(self, event, **fields):
        # Publish "closed" only after run_session has restored LIVE_KEY.
        if event == "error" and self.connecting and self.session and self.session.over.is_set():
            return
        if event == "heard" and self.session:
            fields.setdefault("stop_time", self.session.stop_time)
        if event != "closed":
            self.post(event, **fields)

    def work(self, session, standby):
        status = "error"
        source = {"_session": session} if hasattr(self, "session") else {}
        try:
            from .__main__ import run_session
            status = run_session(session, self.server, standby)
        except Exception as e:
            from deploy.relay import AccessError
            if isinstance(e, (AccessError, sites.SiteError)):
                self.post("error", code=type(e).__name__, detail=str(e), **source)
            else:
                self.post("error", code=type(e).__name__, **source)
        finally:
            self.post("closed", status=status, **source)

    def toggle(self):
        if self.session:
            self.session.close()
            self.link_button.config(text="断开中", state="disabled")
        else:
            self.start()

    def toggle_mic(self):
        if self.disconnecting():
            return
        if self.session is None:
            self.start(mic=True)
        else:
            enable = not self.recording and not self.starting_mic
            if enable:
                self.collapse_panel("mic")
            self.session.listen(enable)

    def disconnecting(self):
        if self.closing or (self.session and self.session.over.is_set()):
            self.status_text("正在断开", "请等待断开完成，再重新发送指令或开启麦克风。")
            return True
        return False

    def send(self):
        if self.disconnecting():
            return
        if self.placeholder:
            self.editor.focus_set()
            return
        task = self.editor.get("1.0", "end-1c").strip()
        if not task:
            self.editor.focus_set()
            return
        if self.pending_draft:
            self.status_text("等待发送", "请切到目标窗口，或按 Esc 取消上一条待发指令。")
            return
        if len(task) > TEAM_TEXT_LIMIT and (
                getattr(self.session, "request_fifo", False) is True or
                isinstance(self.server, sites.Target) and self.server.site.get("admission") == "request-fifo-v1"):
            self.update("long_draft", {})
            return
        # Keep the draft until the worker has an eligible frame and has sent
        # SAY. If the user edits it meanwhile, keep their new text as well.
        self.pending_draft = True
        self.draft_changed = False
        self.editor.edit_modified(False)
        if self.session is None:
            self.start(task=task)
            if not self.session:
                self.pending_draft = False
                return
        else:
            self.collapse_panel("say")
            self.session.say(task)

    def input_changed(self):
        # Physical input hook thread. Wake the owner, never touch Tk here.
        current = self.session
        if current:
            current.input_changed()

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

    def pause(self):
        """Physical Esc. The hook thread may interrupt startup or an active task."""
        self.autostart = False
        current = self.session
        if current is None:
            self.post("idle_pause")
        elif self.connecting:
            current.close()
            self.post("cancelling", source=current)
        else:
            paused = current.suspended.is_set() and not current.cancel.is_set()
            current.suspend()
            if paused:
                # A second Esc can cancel a queued resume before it reaches
                # the worker. There won't be another suspended notification.
                self.post("cancel_resume", source=current)

    def close(self):
        self.closing = True
        self.autostart = False
        if self.standby:
            self.standby.close()
        if self.session:
            self.session.close()
            self.status_text("正在退出", "正在释放控制并关闭麦克风。")
        else:
            self.root.destroy()

    def ui_error(self, *_):
        """A dead Tk pump must never leave a live, invisible session."""
        self.ui_failed = True
        self.autostart = False
        self.closing = True
        if self.session:
            self.session.close()
        if self.standby:
            self.standby.close()
        self.root.quit()

    def post(self, event, **fields):
        self.messages.put((event, fields))

    def poll(self):
        # Render once per batch, including bursts of partial words and type
        # fragments. Leave time for repaint and manual control between batches.
        until = time.perf_counter() + .008
        self.batching = True
        try:
            while not self.messages.empty() and time.perf_counter() < until:
                event, data = self.messages.get_nowait()
                self.update(event, data)
        finally:
            self.batching = False
        if self.closing and not self.session:
            self.root.destroy()
            return
        self.discard_stale_standby()
        focus = external_window(user.GetForegroundWindow())
        if focus:
            self.last_foreground = focus
        if self.hud and self.root.state() == "normal":
            self.hud.destroy()
            self.hud = None
        if (not self.hud and self.session and self.root.state() == "iconic"
                and not self.closing and not self.session.suspended.is_set()):
            self.indicator()
        self.flush()
        if self.hud and self.recording and self.session:
            self.pill.level(getattr(self.session.mic, "level", 0.0))
        if self.hud and self.strip_check is not None and time.monotonic() >= self.strip_check:
            self.strip_check = time.monotonic() + 1
            hwnd = user.GetAncestor(self.hud.winfo_id(), 2)
            self.fit_strip(self.current_area(), dpi=user.GetDpiForWindow(hwnd) if hwnd else 0)
        if self.drawing:
            idle = (not self.closing and self.session and not self.session.active
                    and not self.session.suspended.is_set() and not self.session.over.is_set())
            self.drawing.hover(self.px, self.clear_drawing, idle)
        self.root.after(32 if self.messages.empty() else 1, self.poll)

    def flush(self):
        """Refresh an expanded log once per batch. Defer hidden notice layout."""
        if self.status_dirty:
            self.status_dirty = False
            self.notice_dirty = True
            if self.hud:
                self.refresh_strip()
        if self.notice_dirty and not self.hud:
            self.show_notice()
        if self.log_dirty:
            if self.log_open:
                self.log_view.render(self.activity.rows)
            self.log_dirty = False

    def update(self, event, d):
        if "_session" in d and d.pop("_session") is not self.session:
            return
        if self.pending_services and event not in ("closed", "release_error", "mic"):
            return
        if event == "obstructed":
            try:
                if (self.hud and not self.closing and not d["ready"].is_set()
                        and self.session and not self.session.cancel.is_set()
                        and last_input() <= self.session.armed_at
                        and user.GetAncestor(self.hud.winfo_id(), 2) == d["hwnd"]):
                    self.strip_bottom = not self.strip_bottom
                    self.position_strip(self.pill.winfo_reqwidth(), self.pill.winfo_reqheight())
                    self.hud.update_idletasks()
                    d["moved"].set()
            finally:
                d["ready"].set()
            return
        if event == "idle_pause":
            # Esc can land between begin() and publishing the new session.
            if self.connecting:
                self.pause()
            elif not self.closing:
                self.restore()
            return
        if event == "cancel_resume":
            if self.session is d["source"] and self.session.suspended.is_set() and not self.closing:
                self.pending_draft = False
                self.restore()
            return
        if (event in ("heard", "words", "drawing", "step", "ready", "resumed", "paused", "model_queue")
                and self.session and self.session.suspended.is_set()):
            # A queued pre-Esc transcript must not hide the newly opened panel.
            return
        if event == "heard" and (not self.session or
                ("stop_time" in d and d["stop_time"] != self.session.stop_time)):
            return
        if event in ("sent", "heard"):
            self.halt.pack(side="right", anchor="s")
        elif event in ("result", "stopped", "guarded"):
            self.halt.pack_forget()
        if event in ("result", "stopped", "guarded", "suspended", "closed"):
            self.queue_waiting = False
        if event in ("words", "heard", "step", "result", "stopped", "closed",
                     "mic", "mic_error", "asr_error", "guarded", "connecting"):
            self.record(event, **d)
        if event == "standby" and not self.session and self.standby is d.get("source"):
            if d["success"]:
                self.set_connection("就绪", GREEN)
            else:
                self.standby = None
                self.set_connection("未连接", MUTED)
                self.status_text("连接暂不可用", "发送指令时会重试。", DANGER)
        elif event == "queued" and self.connecting and self.session and not self.session.over.is_set():
            status = f"排队中 · 第 {d['position']} 位"
            self.set_connection(status, BLUE)
            self.status_text(status, "Esc 取消排队", BLUE)
            self.line(status)
        elif event == "model_queue" and self.session and not self.session.over.is_set():
            pos = d["position"]
            if pos:
                self.status_text(f"等待推理 · 第 {pos} 位", "Esc 暂停并退出排队", BLUE)
                if not self.queue_waiting:
                    self.line("等待推理")
                self.queue_waiting = True
            else:
                # Zero also means waiting for a fresh picture, or withdrawn.
                # Do not announce a model grant or revive a stopped task.
                self.queue_waiting = False
                if not self.halted and self.halt.winfo_manager():
                    self.status_text("处理中", "", BLUE)
        elif event == "long_draft":
            self.pending_draft = False
            self.restore()
            self.status_text("指令过长", f"草稿已保留。请精简到 {TEAM_TEXT_LIMIT} 个字符以内。", DANGER)
        elif event == "resend":
            self.pending_draft = False
            self.status_text("已轮到你", "请确认目标窗口并重新发送指令。", BLUE)
            self.restore()
        elif event == "cancelling" and self.session is d["source"]:
            self.status_text("已取消连接", "")
            self.restore()
        elif event == "suspended":
            self.pending_draft = False
            self.halted = True
            self.transcript = ""
            self.clear_drawing()
            self.record("stopped")
            self.line("已暂停")
            self.set_connection("已暂停", MUTED)
            self.halt.pack_forget()
            if d.get("reason") == "desktop":
                self.line("已停止共享桌面和收音", "提示")
                self.status_text("桌面暂不可用", "请回到操作桌面后重新开麦或发送指令。", BLUE)
            else:
                self.status_text("", "")
            if not self.closing:
                self.restore()
        elif event in ("ready", "resumed"):
            if not self.session or self.session.over.is_set():
                return
            if event == "resumed":
                self.halted = False
                self.live_controls(True)
            opening = self.connecting
            self.connecting = False
            self.link_button.config(text="断开")
            scope = "共享窗口中" if self.args.hwnd else "共享桌面中"
            self.set_connection(scope, GREEN)
            if opening or event == "resumed":
                self.line(scope)
            if not self.halted:
                self.status_text("", "")
        elif event == "sent":
            if (self.pending_draft and not self.draft_changed
                    and not self.editor.edit_modified() and not self.placeholder):
                self.editor.delete("1.0", "end")
                self.editor.edit_reset()
                if self.keyboard_open:
                    self.toggle_keyboard()
            self.pending_draft = self.halted = False
            self.line("已发送", "指令")
            self.status_text("执行中", "", BLUE)
        elif event == "paused" and not self.halted:
            if d.get("reason") == "user":
                self.status_text("等待手动操作结束", "")
            else:
                self.wait_for_window()
        elif event == "step" and d["name"] not in ("done", "fail", "answer"):
            self.status_text(f"第 {d['n']} 步", STEPS.get(d["name"], "操作"), BLUE)
        elif event == "result":
            self.halted = True
            self.status_text(STEPS[d["status"]], d["text"],
                             DANGER if d["status"] == "fail" else GREEN)
        elif event == "reject" and not self.halted:
            title, detail = REJECTIONS.get(d.get("reason"), ("已跳过本次操作", "正在等待新画面。"))
            self.line(title, "提示")
            self.status_text(title, detail, BLUE if d.get("reason") in ("focus", "stale") else DANGER)
        elif event == "guarded":
            self.halted = True
            self.clear_drawing()
            why, detail = GUARDS.get(d.get("reason"), ("操作受限", "请重新下达指令。"))
            if d.get("reason") == "asr_busy" and self.recording:
                detail = "麦克风仍开启。请稍后重说，或改用文字。"
            self.line("已停止 · " + why, "提示")
            self.status_text(f"已自动停止 · {why}", detail, DANGER)
            if not self.hud and self.root.state() == "iconic":
                hwnd = user.GetAncestor(self.root.winfo_id(), 2)
                if hwnd:
                    user.FlashWindow(W.HWND(hwnd), True)
        elif event == "stopped":
            self.halted = True
            self.pending_draft = False
            self.transcript = ""
            self.clear_drawing()
            if not d.get("reason"):
                self.line("已停止")
                self.status_text("已停止", "麦克风仍开启" if self.recording else "", GREEN)
                self.restore()
        elif event == "drawing":
            self.draw(d)
        elif event == "mic_opening":
            self.starting_mic = True
            self.mic.opening()
            self.root.title("正在开启麦克风   " + self.title)
            self.line("正在开启麦克风")
            if self.hud:
                self.refresh_strip()
        elif event == "mic":
            self.starting_mic = False
            self.recording = d["enabled"]
            self.root.title(("● 录音中   " if self.recording else "") + self.title)
            self.mic.set_live(self.recording)
            self.line("麦克风开启" if self.recording else "麦克风关闭")
            if self.recording and not self.collapse.get() and pid(user.GetForegroundWindow()) == os.getpid():
                self.wait_for_window()
            if not self.recording:
                self.transcript = ""
                if self.status["text"] == "正在听":
                    self.status_text("", "")
            if self.hud:
                self.refresh_strip()
        elif event in {"words", "heard"}:
            if event == "heard":
                self.halted = False
                self.transcript = ""
                self.status_text("已识别", d["text"], GREEN)
                self.collapse_panel("heard")
            else:
                self.transcript = (self.transcript + display_text(d["text"]))[-40:]
                self.status_text("正在听", self.transcript, GREEN)
        elif event in {"asr_error", "mic_error"}:
            msg = "语音服务未就绪" if event == "asr_error" else "麦克风不可用"
            self.line(msg, "提示")
            self.status_text(msg, "可继续用文字操作。", DANGER)
            self.restore()
        elif event in {"error", "stuck", "server_error", "release_error"}:
            self.failed = True
            msg = {
                "ConnectionError":"请检查网络和会话密钥。",
                "CaptureTimeout":"获取画面超时，已停止。请检查显示器或远程桌面状态后重新连接。",
                "NotReady":"模型正在准备，请稍后重试。",
                "UpgradeRequired":"请先将服务和 SSH 网关更新到 v2。",
                "SSHException":"请检查连接配置和网络。",
                "SSHConfigError":"请检查连接配置和凭据路径。",
                "AuthenticationException":"登录失败，请检查连接配置。",
                "HostKeyError":"主机公钥缺失或不符，请核对主机身份。",
                "BadHostKeyException":"主机密钥发生变化，连接已停止。",
                "RuntimeError":"服务暂不可用，请稍后重试。",
                "FileNotFoundError":"找不到传输库，请先完成安装。",
                "TimeoutError":"连接超时，请稍后重试。",
                "ValueError":"请检查地址、密钥和窗口参数。",
                "gaierror":"无法解析服务地址。",
            }.get(d.get("code"), "请检查服务状态和桌面权限。")
            if event == "release_error":
                msg = "按键释放失败，请手动检查修饰键和鼠标。"
            elif d.get("code") in ("AccessError", "SiteError"):
                msg = d["detail"] + " 可在设置中更换服务。"
            self.line(msg, "提示")
            self.status_text("操作异常", msg, DANGER)
            self.restore()
        elif event == "closed":
            online_full = getattr(self.session, "online_full", False) is True
            self.connecting = self.pending_draft = False
            self.clear_drawing()
            self.session = None
            self.transcript = ""
            if self.recording or self.starting_mic:
                self.update("mic", {"enabled": False})
            self.live_controls(False)
            self.relay.config(state="normal")
            if self.key is not None:
                self.key.config(state="normal")
            self.set_connection("未连接", MUTED)
            reason = {"full": "在线人数已满，请稍后重试" if online_full else "排队已满，请稍后重试",
                      "idle": "空闲已让出，点击麦克风重新连接"}.get(d["status"])
            self.line(reason or "已断开")
            if reason:
                self.status_text(reason, "", MUTED)
            elif not self.failed:
                self.status_text("已取消" if d["status"] == "stopped" else "已断开", "")
            self.restore()
            if self.pending_services:
                self.pending_services = False
                self.services()

    def clear_drawing(self):
        if self.drawing:
            self.drawing.destroy()
            self.drawing = None

    def draw(self, d):
        """Local, capture-excluded screen annotations; no desktop input."""
        _, name, args, _ = d["step"]
        if name == "clear":
            self.clear_drawing()
            return
        view = d["view"]
        # The UI queue can run behind the session. A mark for an old
        # window must not suddenly appear over a different application.
        if (not self.session or self.session.cancel.is_set() or self.session.over.is_set()
                or self.session.last_view != view or user.GetForegroundWindow() != view.foreground):
            return
        x, y = view.box[:2]

        def point(i):
            a, b = view.map(args[i], args[i + 1], d["units"])
            return a - x, b - y

        if self.drawing and self.drawing.view != view:
            self.clear_drawing()
        if not self.drawing:
            self.drawing = Drawings(self.root, view, show_passive)
            if not self.drawing.visible:
                self.clear_drawing()
                return
        points = [point(0), point(2)] if name in ("mark", "arrow") else [point(0)]
        self.drawing.add(name, points, display_text(args[2]) if name == "note" else "",
                         self.px, self.clear_drawing)


def show(args):
    root = tk.Tk()
    panel = Panel(root, args)
    root.report_callback_exception = panel.ui_error
    try:
        with Escape(panel.pause, wake=panel.input_changed):
            root.mainloop()
    except OSError:
        # pythonw has no diagnostic console. Never start without the stop hook.
        if panel.standby:
            panel.standby.close()
        root.destroy()
        user.MessageBoxW(None, "无法启用全局 Esc 急停，已取消启动。请检查桌面权限。", Panel.title, 16)
        return 1
    # Normal close destroys the root. A callback exception only stopped the
    # pump. Give the worker time to drop held inputs and close the relay.
    if panel.ui_failed:
        if panel.thread and panel.thread.is_alive():
            panel.thread.join(timeout=5)
        try:
            root.destroy()
        except tk.TclError:
            pass  # The normal close path already destroyed this interpreter.
        user.MessageBoxW(None, "界面异常，已中止操作。请检查按键和鼠标后重新启动。", Panel.title, 16)
        return 1
    return 0
