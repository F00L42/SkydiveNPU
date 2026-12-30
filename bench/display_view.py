"""Local, read-only display results. No system event hooks or clipboard access."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk

from .display_probe import display_icon


TITLE = "SkydiveNPU · 显示自检"
FONT = "Microsoft YaHei UI"
INK, MUTED, BLUE, TEAL, WARN = "#172B39", "#53697B", "#235FCB", "#08745C", "#AB4800"
WHITE, LINE = "#FFFFFF", "#DFE8EF"


def case_name(case):
    if case == "native":
        return "主屏 · 当前字体与工作区"
    if case.startswith("display-"):
        return f"副屏 {case.split('-')[-1]} · 按工作区模拟"
    return f"参考缩放 {case.split('-')[-1]}%"


def setup(root, work, width, height):
    x, y = work
    # On a short screen let the text area scroll instead of shrinking
    # the entire report to a fraction of a normal 96-DPI font.
    scale = max(.72, min(root.winfo_fpixels("1i")/96, (x-32)/width, max(1, (y-70)/height)))

    def px(value):
        return max(1, round(value*scale))

    root.configure(bg=WHITE)
    root.icon = ImageTk.PhotoImage(display_icon().resize((px(32), px(32))), master=root)
    root.iconphoto(False, root.icon)
    w, h = min(x-26, px(width)), min(y-68, px(height))
    root.geometry(f"{w}x{h}+{max(0, (x-w)//2)}+{max(0, (y-h)//2-16)}")
    return px


def progress(root, work, total):
    px = setup(root, work, 420, 180)
    root.title("正在检查显示设置")
    root.resizable(False, False)
    box = tk.Frame(root, bg=WHITE)
    box.pack(expand=True, fill="x", padx=px(26))

    def line(size, color, weight="normal"):
        w = tk.Label(box, font=(FONT, -px(size), weight), fg=color, bg=WHITE, anchor="w", padx=0, pady=0)
        w.pack(fill="x")
        return w

    line(18, INK, "bold").config(text="正在测量文字和背景")
    bar = ttk.Progressbar(box, maximum=total, mode="determinate")
    bar.pack(fill="x", pady=px(14))
    status = line(13, BLUE)
    line(12, MUTED).config(text="只用固定样例，不取屏、不开麦，不修改显示设置。")
    cancelled = False

    def close(event=None):
        nonlocal cancelled
        cancelled = True
        root.withdraw()

    root.protocol("WM_DELETE_WINDOW", close)
    root.bind("<Escape>", close)
    root.deiconify()

    def update(index, label):
        status.config(text=f"{index} / {total}　{case_name(label)}")
        bar["value"] = index-1
        root.update()
        return not cancelled
    return update


def trouble(data):
    missing = [f"显示器 {i}" for i, screen in enumerate(data["displays"], 1) if not screen["dpi"]]
    messages = []
    if missing:
        messages.append("、".join(missing)+" 的 DPI 未能读取。")
    for key, title in (("notice", "主面板"), ("note", "批注"), ("strip", "悬浮条")):
        rows = data["summary"][key]
        if rows["issues"]:
            first, case = rows["issues"][0]
            messages.append(f"{title}有 {rows['failed']} 项需复核，首项在{case_name(first)}（{case}）。")
    return messages


def detail(case):
    def score(name):
        rows = list(case["groups"][name].values())
        return str(sum(s["ok"] for s in rows))+" / "+str(len(rows))

    def row(name, title, body):
        samples = case["groups"][name]
        issues = [k for k, v in samples.items() if not v["ok"]]
        yield ("bad" if issues else "title", f"{title}　{score(name)}")
        yield "body", body
        if issues:
            yield "bad", "待查样例　"+"、".join(issues)

    panel = case["groups"]["notice"]
    sample = panel["long"]
    w, h = sample["width"], sample["height"]
    count = sum(s["folded"] for s in panel.values())
    yield from row("notice", "提示和回答",
                   f"长回答框宽 {w} / {case['content']} px，正文高 {h} / {case['max_detail']} px。"
                   f"{count} 条可展开。")
    notes = case["groups"]["note"]
    clear = sum(bool(v.get("clear")) for v in notes.values())
    padding = [v["padding"] for v in notes.values() if "padding" in v]
    margin = str(min(padding))+" px" if padding else "缺测"
    yield from row("note", "屏幕批注",
                   f"四角和中央共 {clear} 项避开目标。文字与背景外框最小间距 {margin}。")
    bar = case["groups"]["strip"]
    gap = min(v["gap"] for v in bar.values())
    edge = min(v["edge"] for v in bar.values())
    yield from row("strip", "悬浮条",
                   f"文字与外框最小间距 {edge} px，与键盘按钮区域最小间距 {gap} px。")
    w, h = case["work"]
    yield "title", "排版参数"
    yield "body", (f"工作区 {w} × {h} px，正文行高 {case['linespace']} px。\n"
                   f"面板缩放 {case['effective']*100:.2f}%，悬浮条 {case['strip_scale']*100:.2f}%。")


class Review:
    def __init__(self, root, data, write):
        self.root, self.data, self.write = root, data, write
        display = data["displays"][0]
        px = self.px = setup(root, display["work"], 548, 606)
        root.title(TITLE)
        root.bind("<Escape>", lambda _: root.destroy())
        root.minsize(px(450), px(330))
        header = tk.Frame(root, bg="#143344", padx=px(24), pady=px(16))
        header.pack(fill="x")
        self.labels = []

        def heading(text, color, size, weight="normal"):
            w = tk.Label(header, text=text, bg=header["bg"], fg=color, pady=0, padx=0,
                         anchor="w", font=(FONT, -px(size), weight))
            self.labels.append(w)
            w.pack(fill="x")

        total = sum(v["checked"] for v in data["summary"].values())
        heading("SKYDIVE   /   显示自检", "#91EDD4", 12, "bold")
        heading(f"{total} 项排版检查通过" if data["ok"] else "有项目需要复核", WHITE, 23, "bold")
        w, h = display["screen"]
        dpi = str(display["dpi"])+" DPI" if display["dpi"] else "DPI 缺测"
        heading(f"主屏 {w} × {h}　{dpi}　·　共 {len(data['displays'])} 块屏幕　·　Tk {data['tk']}",
                "#D7E6F3", 12)

        footer = tk.Frame(root, bg="#F3F7FA", padx=px(22), pady=px(13))
        footer.pack(fill="x", side="bottom")
        self.save_button = tk.Button(footer, text="导出 JSON…", relief="flat", bd=0, cursor="hand2",
                                     fg=WHITE, bg=BLUE, activeforeground=WHITE, activebackground="#164CB8",
                                     font=(FONT, -px(13), "bold"), padx=px(14), pady=px(6), command=self.export)
        self.save_button.pack(side="right")
        self.info = tk.Label(footer, text="仅测布局，不取屏。默认不保存。", anchor="w",
                             fg=MUTED, bg=footer["bg"], font=(FONT, -px(12)), padx=0, pady=0)
        self.info.pack(fill="x", expand=True, side="left")
        select = tk.Frame(root, bg=WHITE, padx=px(24), pady=px(14))
        select.pack(fill="x")
        tk.Label(select, text="查看条件", fg=INK, bg=WHITE, font=(FONT, -px(13), "bold"),
                 padx=0, pady=0).pack(side="left", padx=(0, px(12)))
        choices = [case_name(case["label"]) for case in data["cases"]]
        self.choice = ttk.Combobox(select, values=choices, state="readonly", font=(FONT, -px(13)),
                                   width=22, height=9, exportselection=False)
        self.choice.pack(fill="x", expand=True)
        self.choice.bind("<<ComboboxSelected>>", self.refresh)
        tk.Frame(root, bg=LINE, height=1).pack(fill="x", padx=px(24))
        page = tk.Frame(root, bg=WHITE)
        page.pack(fill="both", expand=True, padx=(px(24), px(7)), pady=px(4))
        bar = ttk.Scrollbar(page, orient="vertical")
        bar.pack(side="right", fill="y")
        self.page = t = tk.Text(page, wrap="char", state="disabled", bg=WHITE, fg=INK, height=1, width=1,
                                relief="flat", cursor="arrow", exportselection=False,
                                highlightthickness=0, padx=0, pady=px(5), bd=0, spacing2=px(3),
                                font=(FONT, -px(13)), yscrollcommand=bar.set)
        t.pack(fill="both", expand=True, padx=(0, px(6)))
        bar.config(command=t.yview)
        for key, color in (("title", TEAL), ("bad", WARN)):
            t.tag_configure(key, font=(FONT, -px(14), "bold"), foreground=color,
                            spacing1=px(8), spacing3=px(3))
        t.tag_configure("body", foreground=INK, spacing3=px(3))
        t.tag_configure("muted", foreground=MUTED, spacing1=px(9), spacing2=px(2))
        bad = {case for group in data["summary"].values() for case, key in group["issues"]}
        self.choice.current(next((i for i, c in enumerate(data["cases"]) if c["label"] in bad), 0))
        self.refresh()

    def refresh(self, event=None):
        case = self.data["cases"][self.choice.current()]
        t = self.page
        t.config(state="normal")
        t.delete("1.0", "end")
        for message in trouble(self.data):
            t.insert("end", message+"\n", "bad")
        if not self.data["preferred_font"]:
            t.insert("end", "没有找到 Microsoft YaHei UI。请用演示核对替代字体。\n", "bad")
        for tag, line in detail(case):
            t.insert("end", line+"\n", tag)
        t.insert("end", "只测固定样例的布局。用 Skydive-Demo.exe 核对实际显示。\n"
                 "请另记系统文字大小、字体替换和屏幕相对位置。\n", "muted")
        t.insert("end", f"客户端代码　{self.data['version']['source']}\n", "muted")
        t.config(state="disabled")
        t.yview_moveto(0)

    def export(self):
        name = filedialog.asksaveasfilename(parent=self.root, title="选择新的本地 JSON 文件",
                                            filetypes=[("JSON", "*.json")], confirmoverwrite=False,
                                            initialfile="Skydive-display.json", defaultextension=".json")
        if not name:
            return
        try:
            self.write(Path(name), self.data)
        except FileExistsError:
            messagebox.showwarning(TITLE, "文件已存在。请使用新文件名。", parent=self.root)
        except (OSError, ValueError):
            messagebox.showerror(TITLE, "保存失败。请选择可写目录下的新 JSON 文件。", parent=self.root)
        else:
            self.info.config(text="已保存。转交前请核对显示参数。", fg=TEAL)


def show(data, write):
    root = tk.Tk()
    root.withdraw()
    Review(root, data, write)
    root.deiconify()
    root.mainloop()
