"""Manage HTTPS services only while the desktop and microphone are disconnected."""
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from deploy import relay, sites
from .overlay import work_area
from .panel_widgets import BLUE, DANGER, FONT, GREEN, INK, LINE, MUTED, PAPER, button, frame, label


def dialog_origin(root, width, height, px):
    """Start beside the parent on its own work area, including left/upper displays."""
    x, y = root.winfo_rootx(), root.winfo_rooty()
    left, top, right, bottom = work_area(root, x+root.winfo_width()//2, y+root.winfo_height()//2)
    x = max(left, min(x, right-width-px(16)))
    y = max(top, min(y, bottom-height-px(48)))
    # Windows Tk accepts "+-N" as absolute, whereas "-N" is edge-relative.
    return f"+{x}+{y}"


class Services:
    def __init__(self, panel):
        from .panel import exempt

        self.panel = panel
        self.busy = False
        self.results = queue.SimpleQueue()
        self.fields = {}
        self.existing = None
        try:
            self.book = sites.Book()
            error = ""
        except sites.SiteError as exc:
            self.book = sites.Book(empty=True)
            error = str(exc)
        win = self.window = tk.Toplevel(panel.root, bg=PAPER)
        win.withdraw()
        win.title("服务")
        win.transient(panel.root)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self.close)
        px = panel.px
        body = frame(win, padx=px(18), pady=px(14))
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, minsize=px(285), weight=1)
        label(body, "服务", fg=INK, bold=True).grid(row=0, column=0, sticky="w")
        self.picker = ttk.Combobox(body, state="readonly", width=16, font=(FONT, 10))
        self.picker.grid(row=0, column=1, sticky="ew", pady=px(5))
        self.picker.bind("<<ComboboxSelected>>", self.select)
        for n, (key, title) in enumerate((("url", "HTTPS 地址"), ("name", "名称（可选）"),
                                          ("pin", "证书指纹"), ("invite", "邀请码")), 1):
            label(body, title, 9, MUTED).grid(row=n, column=0, sticky="w", padx=(0, px(12)))
            entry = tk.Entry(body, width=16, font=(FONT, 10), bg=PAPER, fg=INK,
                             readonlybackground="#F5F7FB", show="•" if key == "invite" else "",
                             bd=0, highlightthickness=1, highlightbackground=LINE, highlightcolor=BLUE)
            entry.grid(row=n, column=1, sticky="ew", pady=px(6), ipady=px(5))
            self.fields[key] = entry
        prefs = frame(body)
        prefs.grid(row=5, column=0, columnspan=2, sticky="ew", pady=px(5))
        self.default, self.auto = tk.BooleanVar(win), tk.BooleanVar(win)
        self.checks = []
        for var, text in ((self.default, "设为默认服务"), (self.auto, "启动时共享桌面并开启麦克风")):
            check = tk.Checkbutton(prefs, text=text, variable=var, font=(FONT, 9), bg=PAPER, fg=INK,
                                   activebackground=PAPER, highlightthickness=0, bd=0)
            check.pack(side="left", padx=(0, px(9)))
            self.checks.append(check)
        # The queue and device ID can span three lines at some Windows DPIs.
        body.rowconfigure(6, minsize=px(52))
        self.notice = label(body, "", 9, MUTED, wraplength=px(365), justify="left")
        self.notice.grid(row=6, column=0, columnspan=2, sticky="ew", pady=px(4))
        actions = frame(body)
        actions.grid(row=7, column=0, columnspan=2, sticky="ew")
        self.remove_button = button(actions, "删除", self.remove, color=DANGER)
        self.remove_button.pack(side="left")
        self.load_button = button(actions, "导入", self.load)
        self.load_button.pack(side="left")
        self.save_button = button(actions, " 保存并切换 ", self.save, color=PAPER)
        self.save_button.configure(bg=BLUE, activebackground="#174DBA", activeforeground=PAPER)
        self.save_button.pack(side="right")
        self.test_button = button(actions, "测试连接", self.test, color=BLUE)
        self.test_button.pack(side="right", padx=px(6))
        current = panel.server.site["id"] if isinstance(panel.server, sites.Target) else None
        self.refresh(current or self.book.default)
        if error:
            self.notice.configure(text=error, fg=DANGER)
        win.update_idletasks()
        win.geometry(dialog_origin(panel.root, win.winfo_reqwidth(), win.winfo_reqheight(), px))
        self.size = None
        win.bind("<Configure>", self._resized, add="+")
        win.deiconify()
        exempt(win)
        win.grab_set()

    def _resized(self, event):
        # The native caption and borders are known after mapping. A longer
        # queue or validation message can subsequently grow the dialog.
        if event.widget is self.window and (event.width, event.height) != self.size:
            self.size = event.width, event.height
            self.window.after_idle(self.panel.keep_visible, self.window)

    def close(self):
        if not self.busy:
            self.panel.site_dialog = None
            self.window.destroy()
            # Their destructors call Tcl, which must run on the UI thread.
            self.default = self.auto = None

    def refresh(self, alias):
        self.aliases = [*self.book.entries, None]
        self.picker["values"] = [
            item["name"] + ("  ·  默认" if key == self.book.default else "")
            for key, item in self.book.entries.items()] + ["＋ 添加服务"]
        self.picker.current(self.aliases.index(alias) if alias in self.aliases else len(self.aliases) - 1)
        self.select()

    def select(self, event=None):
        self.existing = self.book.entries.get(self.aliases[self.picker.current()])
        self.fill(self.existing or {})

    def fill(self, site, *, imported=False):
        for key, entry in self.fields.items():
            entry.configure(state="normal")
            entry.delete(0, "end")
            if key != "invite" or imported:
                entry.insert(0, site.get(key, ""))
        self.default.set(not self.book.default or site.get("id") == self.book.default or not self.existing)
        self.auto.set(bool(self.existing and sites.Target(self.book.folder, self.existing).autostart))
        self.set_busy(False)
        self.notice.configure(text="已有授权时，邀请码留空。" if self.existing else
                              "自签证书需填写管理员提供的 SHA256 指纹。", fg=MUTED)

    def load(self):
        name = filedialog.askopenfilename(parent=self.window, title="导入服务",
                                          filetypes=[("服务配置", "*.json")])
        if not name:
            return
        try:
            entries, default = sites._read(Path(name))
            if default is None:
                raise sites.SiteError("请导入指定了默认服务的配置文件。")
            self.refresh(None)
            # Import only the form fields. Do not copy the default, local ID,
            # device credential or autostart preference from another machine.
            self.existing = {k: v for k, v in entries[default].items()
                             if k not in ("id", "invite", "autostart")}
            self.fill(entries[default], imported=True)
            self.default.set(True)
            self.auto.set(False)
            self.remove_button.configure(state="disabled")
        except sites.SiteError as exc:
            self.notice.configure(text=str(exc), fg=DANGER)

    def set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.picker.configure(state="disabled" if busy else "readonly")
        for ctrl in (self.save_button, self.load_button, self.test_button, *self.checks):
            ctrl.configure(state=state)
        self.remove_button.configure(state=state if self.aliases[self.picker.current()] else "disabled")
        for key, entry in self.fields.items():
            locked = self.existing and key in ("url", "pin")
            entry.configure(state="readonly" if locked and not busy else state)

    def run(self, fn, done):
        self.set_busy(True)
        self.notice.configure(text="请稍候…", fg=MUTED)

        def worker():
            try:
                self.results.put((fn(), None))
            except (sites.SiteError, relay.AccessError) as exc:
                self.results.put((None, str(exc)))
            except Exception:
                self.results.put((None, "未能完成设置，请检查服务状态和本机配置。"))

        def poll():
            try:
                value, error = self.results.get_nowait()
            except queue.Empty:
                self.window.after(40, poll)
                return
            self.set_busy(False)
            if error:
                self.notice.configure(text=error, fg=DANGER)
            else:
                done(value)

        threading.Thread(target=worker, daemon=True, name="service-settings").start()
        self.window.after(40, poll)

    def discovery(self):
        url, name, pin = (self.fields[key].get() for key in ("url", "name", "pin"))
        existing = self.existing

        def discover():
            return self.book.discover(url, name, pin, existing)
        return discover

    def test(self):
        discover = self.discovery()

        def probe():
            site, info = discover()
            target = sites.Target(self.book.folder, site)
            return target.inspect() if target.credentials.exists() else info

        def show(info):
            text = "可接入" if info["available"] else "在线已满"
            if "online" in info:
                text += f"  ·  在线 {info['online']}/{info['online_limit']}"
                if info.get("load_known"):
                    text += f"  ·  推理 {info['model_active']}/{info['model_seqs']}  ·  排队 {info['model_waiters']}"
                if info.get("device_id"):
                    text += f"\n设备编号 {info['device_id']}"
            else:
                text += f"  ·  最多 {info['online_limit']} 人在线  ·  {info['model_seqs']} 路推理"
            self.notice.configure(text=text, fg=GREEN if info["available"] else DANGER)

        self.run(probe, show)

    def save(self):
        try:
            url = sites.address(self.fields["url"].get().strip())
        except sites.SiteError as exc:
            self.notice.configure(text=str(exc), fg=DANGER)
            return
        name = self.fields["name"].get().strip()
        if not messagebox.askokcancel("保存并切换", f"{name}\n{url}\n\n"
                "恢复后，该服务将接收屏幕和已开启的麦克风音频，并可操作键鼠。"
                "切换将清空当前草稿和日志。仅连接你信任的服务。", parent=self.window):
            return
        discover = self.discovery()
        invitation = self.fields["invite"].get().strip() or None
        default, auto = self.default.get(), self.auto.get()

        def apply():
            site, info = discover()
            if not info["available"]:
                raise relay.AccessError("busy")
            if not sites.Target(self.book.folder, site).check(invitation)["available"]:
                raise relay.AccessError("busy")
            return self.book.remember(dict(site, autostart=auto), default=default)

        def switch(target):
            self.close()
            self.panel.switch_site(target)

        self.run(apply, switch)

    def remove(self):
        alias = self.aliases[self.picker.current()]
        if not alias or not messagebox.askokcancel("删除服务", "删除本机配置并注销本机授权？",
                                                    parent=self.window):
            return

        def done(revoked):
            current = self.panel.server
            if isinstance(current, sites.Target) and current.site["id"] == alias:
                self.panel.switch_site(sites.SETUP)
            self.refresh(self.book.default)
            if not revoked:
                self.notice.configure(text="本机已删除，请联系管理员在服务端撤销设备授权。", fg=DANGER)

        self.run(lambda: self.book.remove(alias), done)
