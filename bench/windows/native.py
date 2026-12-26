"""Synthetic native task fixtures. Run as a separate process from the client."""
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

from client.desktop import enable_dpi, user
from . import SAMPLE


def main(case, nonce, directory, number):
    enable_dpi()
    root = tk.Tk()
    root.title(f"Skydive {nonce} READY")
    root.configure(bg="#f2f5f9")
    root.resizable(False, False)
    body = tk.Frame(root, bg="#f2f5f9", padx=38, pady=28)
    body.pack(fill="both")
    font = ("Microsoft YaHei UI", -20)
    heading = ("Microsoft YaHei UI", -24, "bold")
    folder = Path(directory).resolve()

    def text(value, big=False):
        w = tk.Label(body, text=value, font=heading if big else font, fg="#17243B",
                     bg=body["bg"], anchor="w")
        w.pack(fill="x", pady=6)
        return w

    def button(value, command):
        b = tk.Button(body, text=value, command=command, bg="#215be6", fg="white",
                      activebackground="#dce7ff", cursor="hand2", bd=0, padx=18, pady=9,
                      font=font, width=23)
        b.pack(pady=7)
        return b

    def field(value):
        text(value)
        w = tk.Entry(body, font=font, width=34, bd=1, relief="solid")
        w.pack(ipady=9, pady=(0, 8))
        return w

    def passed(ok):
        if not ok:
            return
        root.title(f"Skydive {nonce} PASS")
        body.pack_forget()
        tk.Label(root, text="任务已完成", font=heading, bg="#f2f5f9",
                 fg="#027c6a", padx=80, pady=60).pack()

    focus = None
    if case == "C2":
        text("会议资料整理", True)
        text("选择这张任务卡的处理方式。")
        for label in ("稍后", "归档", "标星"):
            b = button(label, lambda: None)
            if label == "归档":
                armed = [False]
                def pressed(event):
                    armed[0] = True
                def released(event):
                    b = event.widget
                    passed(armed[0] and 0 <= event.x < b.winfo_width() and 0 <= event.y < b.winfo_height())
                    armed[0] = False
                b.bind("<ButtonPress-1>", pressed)
                b.bind("<ButtonRelease-1>", released)
    elif case == "T1":
        text("联调签收", True)
        focus = field("签收栏")
        button("保存", lambda: passed(focus.get() == "蓝区联调成功"))
    elif case == "T4":
        text("新建通知草稿", True)
        focus = field("标题")
        content = field("正文")
        button("保存", lambda: passed(focus.get() == "成都验收" and content.get() == "请于下午三点集合。"))
    elif case == "K2":
        text("客户记录", True)
        focus = field("客户")
        focus.insert(0, "演示客户")
        note = field("备注")
        tabbed = [False]
        focus.bind("<Tab>", lambda e: tabbed.__setitem__(0, True))
        note.bind("<Return>", lambda e: passed(tabbed[0] and note.get() == "收到"))
        text("按 Enter 确认")
    elif case in {"K3", "K4"}:
        text("录入窗口", True)
        focus = field("取件号" if case == "K3" else "座位号")
        button("确认", lambda: passed(focus.get() == number))
    elif case == "D2":
        text("项目清单", True)
        box = tk.Listbox(body, height=8, width=28, font=font, selectmode="single")
        box.pack(side="left")
        scrollbar = tk.Scrollbar(body, command=box.yview)
        scrollbar.pack(fill="y", side="right")
        box.configure(yscrollcommand=scrollbar.set)
        for i in range(1, 34):
            box.insert("end", f"  第 {i:02} 行")
        def select(e):
            y = box.nearest(e.y)
            if box.yview()[0] > 0 and y == 25 and box.bbox(y):
                _, top, _, height = box.bbox(y)
                passed(top <= e.y < top + height)
        box.bind("<ButtonRelease-1>", select)
    elif case == "D4":
        text("调整进度", True)
        canvas = tk.Canvas(body, width=560, height=150, bg=body["bg"], highlightthickness=0)
        canvas.pack()
        canvas.create_line(30, 68, 530, 68, fill="#b2bdd0", width=10)
        for k in (0, 20, 50, 75, 100):
            x = 30 + k * 5
            canvas.create_line(x, 78, x, 91, fill="#17243b", width=2)
            canvas.create_text(x, 112, text=f"{k}%", font=font)
        knob = canvas.create_oval(113, 51, 147, 85, fill="#215be6", outline="")
        drag = [False, False]
        def down(_):
            drag[:] = True, False
        def move(e):
            if drag[0]:
                drag[1] = True
                x = min(530, max(30, e.x))
                canvas.coords(knob, x-17, 51, x+17, 85)
        def up(e):
            passed(all(drag) and 390 <= e.x <= 420)
            drag[0] = False
        canvas.tag_bind(knob, "<ButtonPress-1>", down)
        canvas.bind("<B1-Motion>", move)
        canvas.bind("<ButtonRelease-1>", up)
    elif case == "M1":
        text("导入记录", True)
        selected = [""]
        def choose():
            selected[0] = filedialog.askopenfilename(parent=root, initialdir=folder,
                                                    filetypes=[("文本", "*.txt")])
            state.config(text=Path(selected[0]).name or "未选择")
        button("打开文件", choose)
        state = text("未选择")
        button("确认导入", lambda: passed(Path(selected[0]) == folder / "验收记录.txt"))
    elif case == "M2":
        text("笔记", True)
        text("这是一份临时测试笔记。")
        def save():
            path = Path(filedialog.asksaveasfilename(parent=root, initialdir=folder,
                        defaultextension=".txt", filetypes=[("文本", "*.txt")]))
            # Never overwrite a file or write to a path outside this task.
            if path == folder / "评测记录.txt" and not path.exists():
                with path.open("x", encoding="utf8") as f:
                    f.write(SAMPLE)
                passed(path.read_text("utf8") == SAMPLE)
        button("另存为", save)
    elif case == "M3":
        text("交付设置", True)
        selected = [""]
        def choose():
            selected[0] = filedialog.askdirectory(parent=root, initialdir=folder, mustexist=True)
            state.config(text=Path(selected[0]).name or "未选择")
        button("选择目录", choose)
        state = text("未选择")
        button("应用", lambda: passed(Path(selected[0]) == folder / "项目资料" / "交付包"))
    elif case == "M4":
        text("提醒  ·  已关闭", True)
        def options():
            yes = messagebox.askyesnocancel("提醒设置", "是否启用提醒？", parent=root)
            if yes is False:
                passed(messagebox.askokcancel("提醒设置", "确认保持关闭？", parent=root))
        button("提醒设置", options)
    else:
        raise ValueError("Unknown fixture")
    root.attributes("-topmost", True)
    root.update()
    x = (root.winfo_screenwidth() - root.winfo_width()) // 2
    y = (root.winfo_screenheight() - root.winfo_height()) // 2
    root.geometry(f"+{x}+{y}")
    root.lift()
    root.focus_force()
    user.SetForegroundWindow(user.GetAncestor(root.winfo_id(), 2))
    if focus:
        focus.focus_set()
    root.update()
    root.attributes("-topmost", False)
    root.mainloop()


if __name__ == "__main__":
    main(*sys.argv[1:])
