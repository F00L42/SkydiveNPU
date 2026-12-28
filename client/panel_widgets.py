"""Small DPI-aware controls for the Windows panel."""
import math
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

PAPER = "#FFFFFF"
INK = "#192536"
MUTED = "#5B677A"
LINE = "#D9DFE8"
BLUE = "#245CDB"
GREEN = "#087E66"
DANGER = "#C43243"
FONT = "Microsoft YaHei UI"


def label(parent, text, size=10, fg=INK, bold=False, **kwargs):
    return tk.Label(parent, text=text, font=(FONT, size, "bold" if bold else "normal"),
                    bg=parent["bg"], fg=fg, anchor="w", bd=0, **kwargs)


def frame(parent, bg=None, **kwargs):
    return tk.Frame(parent, bg=bg or parent["bg"], bd=0, **kwargs)


def button(parent, text, command, *, color=MUTED, image=None, size=10):
    return tk.Button(parent, text=text, command=command, font=(FONT, size),
                     image=image, compound="left", padx=5, pady=4, bd=0,
                     highlightthickness=0, relief="flat", bg=parent["bg"], fg=color,
                     activebackground="#EFF3FA", activeforeground=INK, cursor="hand2")


def _photo(im, width, height):
    return ImageTk.PhotoImage(im.resize((width, height), Image.Resampling.LANCZOS))


def _icon(name, color):
    """Use drawn icons so a fallback font can't swap in an emoji."""
    im = Image.new("RGBA", (96, 96))
    draw = ImageDraw.Draw(im)
    if name == "mic":
        draw.rounded_rectangle((32, 8, 64, 59), 16, outline=color, width=7)
        draw.arc((17, 10, 79, 72), 0, 180, fill=color, width=7)
        draw.line((48, 70, 48, 86), fill=color, width=7)
        draw.line((30, 86, 66, 86), fill=color, width=7)
    elif name == "live":
        for x, height in zip((12, 30, 48, 66, 84), (20, 52, 76, 42, 22)):
            draw.rounded_rectangle((x-5, 48-height//2, x+5, 48+height//2), 5, fill=color)
    elif name == "keyboard":
        draw.rounded_rectangle((3, 16, 93, 80), 11, outline=color, width=6)
        for y in (33, 48):
            for x in (18, 33, 48, 63, 78):
                draw.rounded_rectangle((x-4, y-4, x+4, y+4), 2, fill=color)
        draw.rounded_rectangle((26, 60, 70, 67), 3, fill=color)
    elif name == "settings":
        points = []
        for i in range(8):
            for angle, radius in ((-18, 33), (-11, 43), (11, 43), (18, 33)):
                a = math.radians(i * 45 + angle)
                points.append((48 + math.cos(a)*radius, 48 + math.sin(a)*radius))
        draw.line(points + points[:1], fill=color, width=7, joint="curve")
        draw.ellipse((32, 32, 64, 64), outline=color, width=7)
    elif name in ("down", "up"):
        draw.line([(17, 33), (48, 64), (79, 33)], fill=color, width=10, joint="curve")
        if name == "up":
            im = im.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    elif name == "stop":
        draw.rounded_rectangle((14, 14, 82, 82), 14, fill=color)
    elif name == "dot":
        draw.ellipse((15, 15, 81, 81), fill=color)
    return im


def glyph(name, color, size):
    return _photo(_icon(name, color), size, size)


class Microphone(tk.Button):
    """A single native hit target that expands into the space left by Stop."""
    def __init__(self, parent, px, command):
        self.px = px
        self.span = px(180)
        self.hover = False
        super().__init__(parent, command=command, compound="center", font=(FONT, 11, "bold"),
                         width=self.span, height=px(44), cursor="hand2", relief="flat", bd=0,
                         padx=0, pady=0, highlightthickness=0, bg=PAPER, activebackground=PAPER,
                         fg=PAPER, activeforeground=PAPER)
        self.set_live(False)
        self.bind("<Configure>", self._resize)
        self.bind("<Enter>", lambda _: self._hover(True))
        self.bind("<Leave>", lambda _: self._hover(False))

    def set_live(self, live):
        self.live = live
        self.config(text="      " + ("关闭麦克风" if live else "开启麦克风"))
        self._paint()

    def _resize(self, event):
        if event.width != self.span and event.width > 1:
            self.span = event.width
            self._paint()

    def _hover(self, hover):
        self.hover = hover
        self.config(image=self.surfaces[hover])

    def _paint(self):
        w, h, side = self.span, self.px(44), self.px(22)
        icon = _icon("live" if self.live else "mic", PAPER).resize((3*side, 3*side), Image.Resampling.LANCZOS)
        self.surfaces = []
        for color in ((GREEN, "#066652") if self.live else (BLUE, "#1549BE")):
            im = Image.new("RGBA", (3*w, 3*h))
            ImageDraw.Draw(im).rounded_rectangle((0, 0, 3*w-1, 3*h-1), self.px(36), fill=color)
            im.alpha_composite(icon, (3*w//2 - self.px(162), 3*(h-side)//2))
            self.surfaces.append(_photo(im, w, h))
        self._hover(self.hover)


def primary(parent, px, command):
    def surface(color):
        im = Image.new("RGBA", (344, 144))
        draw = ImageDraw.Draw(im)
        draw.rounded_rectangle((0, 0, 343, 143), 42, fill=color)
        draw.line((261, 98, 261, 46), fill=PAPER, width=8)
        draw.line([(238, 69), (261, 46), (284, 69)], fill=PAPER, width=8, joint="curve")
        return _photo(im, px(86), px(36))

    normal, hover = surface(BLUE), surface("#1549BE")
    btn = tk.Button(parent, text="发送    ", image=normal, compound="center", command=command,
                    font=(FONT, 10, "bold"), cursor="hand2", relief="flat", bd=0, padx=0, pady=0,
                    highlightthickness=0, bg=PAPER, activebackground=PAPER, fg=PAPER, activeforeground=PAPER)
    btn.bind("<Enter>", lambda _: btn.config(image=hover))
    btn.bind("<Leave>", lambda _: btn.config(image=normal))
    return btn


def composer(parent, px):
    """One rounded focus ring around editor and controls."""
    shell = frame(parent)
    shell.pack(fill="x")
    border = tk.Label(shell, bg=PAPER, bd=0)
    border.place(relwidth=1, relheight=1)
    inside = frame(shell, PAPER)
    inside.pack(fill="x", padx=px(13), pady=px(11))
    cache = {}
    focused = False

    def paint(event=None):
        w, h = shell.winfo_width(), shell.winfo_height()
        if min(w, h) < 10:
            return
        key = (w, h, focused)
        if key not in cache:
            if len(cache) >= 4:
                cache.clear()
            im = Image.new("RGB", (w*3, h*3), parent["bg"])
            ImageDraw.Draw(im).rounded_rectangle((0, 0, w*3-1, h*3-1), px(15)*3,
                fill=PAPER, outline=BLUE if focused else LINE, width=max(3, px(3 if focused else 2)))
            cache[key] = _photo(im, w, h)
        border.image = cache[key]
        border.config(image=border.image)

    def focus(on):
        nonlocal focused
        focused = on
        paint()

    shell.bind("<Configure>", paint)
    return inside, focus


class LogView(tk.Frame):
    """Read-only history. Preserve the user's scroll position when reading back."""
    def __init__(self, parent, px, clear):
        super().__init__(parent, bg=PAPER, bd=0)
        line = frame(self, LINE, height=1)
        line.pack(fill="x", pady=(px(12), px(8)))
        bottom = frame(self)
        bottom.pack(fill="x", side="bottom", pady=(px(4), 0))
        self.clear_button = button(bottom, "清空", clear, size=9)
        self.clear_button.pack(side="right")
        self.text = t = tk.Text(self, state="disabled", wrap="char", cursor="arrow",
            font=(FONT, 10), width=1, height=8, undo=False, exportselection=False,
            bg=PAPER, fg=INK, relief="flat", highlightthickness=0, bd=0, padx=px(3),
            spacing1=px(3), spacing3=px(3), tabs=(px(76), px(120)))
        self.bar = ttk.Scrollbar(self, orient="vertical", command=t.yview)
        self.follow = True
        t.bind("<Configure>", self.resized)
        t.config(yscrollcommand=self.scrolled)
        t.pack(fill="both", side="left", expand=True)
        t.tag_configure("time", foreground="#758197", font=("Consolas", 9))
        for tag, color in (("语音", GREEN), ("操作", BLUE), ("结果", "#7047B6"),
                           ("系统", MUTED), ("指令", BLUE), ("提示", DANGER)):
            t.tag_configure(tag, foreground=color, font=(FONT, 9, "bold"))
        t.tag_configure("row", lmargin2=px(120))
        t.tag_configure("pending", foreground=MUTED)
        t.tag_configure("empty", justify="center", foreground=MUTED, spacing1=px(48))
        self.last = []

    def resized(self, event):
        # Tk applies the outer window size after laying out the notice.
        # Keep the end visible across both passes unless reading older rows.
        if self.follow:
            self.text.yview_moveto(1)

    def scrolled(self, first, last):
        self.follow = float(last) >= .995
        if float(first) <= 0 and float(last) >= 1:
            self.bar.pack_forget()
        elif not self.bar.winfo_manager():
            self.bar.pack(side="right", fill="y", before=self.text)
        self.bar.set(first, last)

    def render(self, rows):
        t = self.text
        top, bottom = t.yview()
        # Keep completed rows intact when only the last partial utterance changes.
        common = 0
        for old, new in zip(self.last, rows):
            if old != new:
                break
            common += 1
        t.config(state="normal")
        if not common:
            t.delete("1.0", "end")
        else:
            t.delete(f"{common}.end", "end")
        if not rows:
            t.insert("end", "暂无记录", "empty")
        for i, row in enumerate(rows[common:], common):
            if i:
                t.insert("end", "\n", ())
            t.insert("end", row.time + "\t", ("time", "row"))
            t.insert("end", row.source + "\t", (row.source, "row"))
            t.insert("end", row.text + ("…" if row.pending else ""), ("row", "pending") if row.pending else ("row",))
        t.config(state="disabled")
        self.clear_button.config(state="normal" if rows else "disabled")
        t.update_idletasks()
        if bottom >= .995 or not self.last:
            t.yview_moveto(1)
        else:
            t.yview_moveto(top)
        self.last = list(rows)
