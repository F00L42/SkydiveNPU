"""Small DPI-aware controls for the Windows panel."""
from difflib import SequenceMatcher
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


def app_icon(demo=False):
    """One vector design for the Tk title bar and the portable launchers."""
    image = Image.new("RGBA", (256, 256))
    d = ImageDraw.Draw(image)
    d.rounded_rectangle((0, 0, 255, 255), 68, fill=GREEN if demo else BLUE)
    if demo:
        d.ellipse((39, 39, 217, 217), outline="#8FEEDB", width=14)
        d.polygon([(107, 77), (181, 128), (107, 179)], fill=PAPER)
    else:
        d.polygon([(36, 64), (218, 64), (130, 212)], fill="#8FEEDB")
        d.polygon([(36, 64), (154, 112), (130, 212)], fill=PAPER)
        d.polygon([(72, 64), (218, 64), (154, 112)], fill="#BAD4FF")
    return image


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


def _icon(name, color, level=1):
    """Use drawn icons so a fallback font can't swap in an emoji."""
    im = Image.new("RGBA", (96, 96))
    draw = ImageDraw.Draw(im)
    if name in ("mic", "muted"):
        draw.rounded_rectangle((32, 8, 64, 59), 16, outline=color, width=7)
        draw.arc((17, 10, 79, 72), 0, 180, fill=color, width=7)
        draw.line((48, 70, 48, 86), fill=color, width=7)
        draw.line((30, 86, 66, 86), fill=color, width=7)
        if name == "muted":
            draw.line((9, 8, 87, 86), fill=(0, 0, 0, 0), width=20)
            draw.line((9, 8, 87, 86), fill=color, width=7)
    elif name == "live":
        for x, peak in zip((12, 30, 48, 66, 84), (30, 62, 90, 54, 32)):
            height = round(14 + (peak - 14) * level)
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


COAL = "#232428"
SILVER = "#C1C5CE"
MINT = "#7DEBCA"


def keyboard_glyph(px, active):
    return glyph("down" if active else "keyboard", SILVER, px(17 if active else 21))


def control(parent, title, image, command, px, *, color=PAPER):
    """Let Tk size the label and icon together instead of painting over a bitmap."""
    return tk.Button(parent, command=command, text=title, compound="left", image=image,
                     font=(FONT, -px(14)), cursor="hand2", relief="flat", bd=0,
                     padx=px(6), pady=0, height=px(32), highlightthickness=0, bg=COAL,
                     activebackground=COAL, fg=color, activeforeground=PAPER, takefocus=True)


class Microphone(tk.Button):
    def __init__(self, parent, px, command):
        self.icons = (glyph("mic", PAPER, px(19)), glyph("live", MINT, px(19)))
        super().__init__(parent, command=command, compound="left", font=(FONT, -px(13)),
                         cursor="hand2", relief="flat", bd=0, height=px(32),
                         padx=px(5), pady=0, highlightthickness=0, bg=COAL,
                         activebackground=COAL, activeforeground=PAPER, takefocus=True)
        self.set_live(False)

    def set_live(self, live):
        self.config(text="静音" if live else "开麦", fg=MINT if live else PAPER,
                    image=self.icons[bool(live)])

    def opening(self):
        self.config(text="取消开麦", fg="#FFDB94", image=self.icons[0])


def primary(parent, px, command):
    def surface(color):
        im = Image.new("RGBA", (128, 128))
        draw = ImageDraw.Draw(im)
        draw.ellipse((0, 0, 127, 127), fill=color)
        draw.line((64, 94, 64, 34), fill=COAL, width=9)
        draw.line([(36, 61), (64, 33), (92, 61)], fill=COAL, width=9, joint="curve")
        return _photo(im, px(32), px(32))

    normal, hover = surface(PAPER), surface("#C0DCFF")
    btn = control(parent, "发送", normal, command, px)
    btn.config(compound="none", padx=0)
    btn.bind("<Enter>", lambda _: btn.config(image=hover))
    btn.bind("<Leave>", lambda _: btn.config(image=normal))
    return btn


def composer(parent, px):
    """One rounded focus ring around both the editor and voice controls."""
    shell = frame(parent)
    shell.pack(fill="x")
    border = tk.Label(shell, bg=PAPER, bd=0, padx=0, pady=0)
    border.place(relwidth=1, relheight=1)
    inside = frame(shell, COAL)
    inside.pack(fill="x", padx=px(12), pady=px(9))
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
            ImageDraw.Draw(im).rounded_rectangle((0, 0, w*3-1, h*3-1), px(23)*3,
                fill=COAL, outline="#589DFF" if focused else COAL, width=px(6))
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
    preview = 120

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
        t.tag_configure("more", foreground=BLUE, underline=True)
        t.tag_bind("more", "<Enter>", lambda e: t.config(cursor="hand2"))
        t.tag_bind("more", "<Leave>", lambda e: t.config(cursor="arrow"))
        t.tag_bind("more", "<ButtonRelease-1>", self.expand)
        self.open_row = None
        self.last = []

    def resized(self, event):
        # Tk applies the outer window size after laying out the notice.
        # Keep the end visible across both passes unless reading older rows.
        if self.follow:
            self.text.yview_moveto(1)

    def scrolled(self, first, last):
        self.follow = float(last) >= .999999
        if float(first) <= 0 and float(last) >= 1:
            self.bar.pack_forget()
        elif not self.bar.winfo_manager():
            self.bar.pack(side="right", fill="y", before=self.text)
        self.bar.set(first, last)

    def _replace(self, start, end, new):
        """Replace whole logical lines. A row never contains a newline."""
        t = self.text
        tail = end == len(self.last)
        first = f"{start}.end" if tail and start else f"{start+1}.0"
        t.delete(first, "end" if tail else f"{end+1}.0")
        chunks = []
        for i, row in enumerate(new):
            if i or (tail and start):
                chunks.extend(("\n", ()))
            chunks.extend((row.time + "\t", ("time", "row"),
                           row.source + "\t", (row.source, "row")))
            if row.pending:
                chunks.extend((row.text + "…", ("row", "pending")))
            elif row is self.open_row:
                chunks.extend(("收起", ("row", "more"), "  " + row.text, ("row",)))
            elif len(row.text) > self.preview:
                chunks.extend((row.text[:self.preview].rstrip() + "…  ", ("row",),
                               "展开", ("row", "more")))
            else:
                chunks.extend((row.text, ("row",)))
        if chunks:
            if not tail:
                chunks.extend(("\n", ()))
            t.insert(first, *chunks)

    def expand(self, event):
        t = self.text
        line = int(t.index(f"@{event.x},{event.y}").split(".")[0])
        if 1 <= line <= len(self.last):
            self.reveal(line, toggle=True)
        return "break"

    def reveal(self, line, *, toggle=False):
        """Only the selected long row needs a full Tk wrap pass."""
        t = self.text
        row, previous = self.last[line-1], self.open_row
        if row.pending or len(row.text) <= self.preview:
            t.yview(f"{line}.0")
            return
        self.open_row = None if toggle and row is previous else row
        t.config(state="normal")
        try:
            for i, item in enumerate(self.last):
                if item is previous or item is row:
                    self._replace(i, i+1, [item])
        finally:
            t.config(state="disabled", cursor="arrow")
        t.yview(f"{line}.0")

    def render(self, rows):
        t = self.text
        if self.open_row and not any(row is self.open_row for row in rows):
            self.open_row = None
        follow = not self.last or t.yview()[1] >= .999999
        if not follow:
            t.mark_set("reading", "@0,0")
            line = t.dlineinfo("reading")
        t.config(state="normal")
        try:
            if rows:
                # Row objects are immutable. Identity keeps equal timestamps
                # and repeated actions distinct as the 100-row window slides.
                diff = SequenceMatcher(None, list(map(id, self.last)), list(map(id, rows)))
                for op, a, b, c, d in reversed(diff.get_opcodes()):
                    if op != "equal":
                        self._replace(a, b, rows[c:d])
            else:
                t.delete("1.0", "end")
                t.insert("end", "暂无记录", "empty")
        finally:
            t.config(state="disabled")
        self.clear_button.config(state="normal" if rows else "disabled")
        if follow:
            t.see("end-1c")
        else:
            t.yview("reading")
            if line and line[1] < 0:
                t.yview_scroll(-line[1], "pixels")
            t.mark_unset("reading")
        self.last = list(rows)
