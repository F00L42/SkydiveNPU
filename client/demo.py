"""Local interface tour. No site lookup, transport, capture, microphone or input."""
import threading
import tkinter as tk
from types import SimpleNamespace

from .desktop import enable_dpi
from .overlay import note
from .panel import Panel
from .panel_widgets import BLUE, FONT, GREEN, MUTED, PAPER, frame, label
from .strip import StatusPill


class Demo(Panel):
    title = "离线演示 · 仅模拟操作"
    offline = True
    sample = None

    def __init__(self, root):
        super().__init__(root, SimpleNamespace(server="offline", relay="", hwnd=None, mic=False, task=""))
        # A static, local control surface. No connection controls or real
        # Session, even if the installation has a default service.
        self.settings.configure(image="", text="示例 ▾", font=(FONT, 10), fg=BLUE)
        self.menu.delete(0, "end")
        for key, title in (("answer", "展开长回答"), ("note", "移动长批注"), ("guard", "自动停止提示")):
            self.menu.add_command(label=title, command=lambda k=key: self.scene(k))
        self.session = SimpleNamespace(over=threading.Event(), suspended=threading.Event(), stop_time=0)
        self.collapse.set(True)
        self.pending = []
        self.set_connection("离线演示", BLUE)
        preview = frame(self.body)
        preview.pack(fill="x", before=self.connection.master, pady=(0, self.px(12)))
        self.example = StatusPill(preview, self.px, {
            "pause": self.pause, "mic": self.toggle_mic, "stop": self.stop,
            "keyboard": self.compose, "details": self.inspect,
        }, backdrop=PAPER, max_width=self.content_width)
        self.example.pack()
        label(preview, "仅展示界面，不录音、不共享、不操作电脑", 9, MUTED).pack(pady=(self.px(8), 0))
        root.bind("<Escape>", lambda _: self.pause())
        self.status_text("试试开麦或输入文字", "按 Enter 播放，Esc 暂停。右上角可切换示例。")

    def prepare_gateway(self):
        pass

    def poll(self):
        pass

    def collapse_panel(self, entry="say"):
        pass

    def hud_content(self):
        recording, status, hint = super().hud_content()
        if status in ("共享窗口中", "共享桌面中"):
            status = "离线演示"
        return recording, status, hint

    def start(self, task="", mic=False):
        raise RuntimeError("Offline demo cannot connect")

    def status_text(self, title, message="", color=BLUE):
        if self.sample is not None:
            self.sample.destroy()
            self.sample = None
        super().status_text(title, message, color)
        self.example.show(*self.hud_content(), working=bool(self.halt.winfo_manager()))
        self.example.level(.64)

    def cancel_example(self):
        for job in self.pending:
            self.root.after_cancel(job)
        self.pending.clear()

    def scene(self, key):
        self.pause()
        if self.keyboard_open:
            self.toggle_keyboard()
        if self.log_open:
            self.toggle_log()
        if key == "answer":
            result = ("可以先打开「文件」，在“另存为”中选择目标文件夹，例如 Documents / 会议记录。"
                      "把新文件命名为“本周计划（修订版）”，这样原稿就会保留。\n"
                      "如果还要继续编辑，保留文档原来的格式。如果只想把排版好的版本发给同事，"
                      "可以另存一份 PDF。导出前，建议用打印预览看一下表格是否跨页、标题是否完整。\n"
                      "确认文件夹和名称后再点击「保存」。遇到同名文件时先取消，核对修改时间后再决定要保留哪一份。")
            self.update("result", dict(status="answer", text=result))
        elif key == "guard":
            self.update("guarded", dict(reason="hold_timeout"))
        elif key == "note":
            self.status_text("长批注 · 点击下方可换位置")
            sample = self.sample = tk.Canvas(self.notice, width=1, height=self.px(224),
                                             highlightthickness=0, bd=0, bg="#E4EAF3", cursor="hand2")
            sample.pack(fill="x", pady=(self.px(5), 0))
            sample.bind("<Configure>", lambda _: self.draw_sample(0, 0))
            sample.bind("<Button-1>", lambda event: self.draw_sample(event.x, event.y))
            self.resize()
        else:
            raise ValueError("unknown demo example")

    def draw_sample(self, x, y):
        canvas = self.sample
        if canvas is None:
            return
        canvas.delete("all")
        w, h = canvas.winfo_width(), canvas.winfo_height()
        r = max(1, min(self.px(4), self.px(8) - 3))
        pad = self.px(8)
        x, y = max(pad, min(x, w-pad)), max(pad, min(y, h-pad))
        canvas.create_oval(x-r, y-r, x+r, y+r, fill=BLUE, outline="", tags="target")
        note(canvas, (x, y), (0, 0, w, h),
             "在「另存为」里选择会议记录文件夹，把文件名改为“本周计划（修订版）”。"
             "请先检查 PDF 预览，再点「保存」。", self.px)

    def toggle_keyboard(self):
        if self.sample is not None:
            self.status_text("离线演示", "可从右上角的示例菜单再次查看批注。")
        super().toggle_keyboard()

    def toggle_log(self):
        if self.sample is not None:
            self.status_text("离线演示", "可从右上角的示例菜单再次查看批注。")
        super().toggle_log()

    def play(self, speech):
        self.cancel_example()
        if speech:
            self.update("words", dict(text="请打开"))
        else:
            self.update("sent", {})
        events = [
            (900, "model_queue", dict(position=2)),
            (1700, "model_queue", dict(position=1)),
            (2400, "model_queue", dict(position=0)),
            (3000, "step", dict(n=1, name="key")),
            (3900, "step", dict(n=2, name="type")),
            (4700, "step", dict(n=3, name="key")),
            (5600, "result", dict(status="done", text="演示结束。可展开实时日志查看模拟步骤。")),
        ]
        if speech:
            events.insert(0, (600, "heard", dict(text="请打开记事本", stop_time=0)))
        for delay, event, data in events:
            self.pending.append(self.root.after(delay, self.update, event, data))

    def toggle_mic(self):
        waiting = self.status["text"] == "正在听"
        self.update("mic", dict(enabled=not self.recording))
        self.root.title(self.title)
        if self.recording:
            self.play(True)
        elif waiting:
            self.stop()
        else:
            self.example.show(*self.hud_content(), working=bool(self.halt.winfo_manager()))

    def send(self):
        if self.placeholder or not self.editor.get("1.0", "end-1c").strip():
            self.editor.focus_set()
            return
        self.pending_draft = True
        self.draft_changed = False
        self.editor.edit_modified(False)
        self.play(False)

    def stop(self):
        self.cancel_example()
        self.update("stopped", {})

    def pause(self):
        self.cancel_example()
        if self.recording:
            self.update("mic", dict(enabled=False))
        self.update("suspended", {})
        self.set_connection("离线演示", BLUE)
        self.status_text("已暂停", "再次开麦或输入文字可重播。", GREEN)

    def close(self):
        self.cancel_example()
        self.root.destroy()


def show():
    enable_dpi()
    root = tk.Tk()
    Demo(root)
    root.mainloop()
    return 0
