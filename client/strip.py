"""The compact, nonactivating Windows control strip. No transcript or reply."""
import math
import tkinter as tk
from tkinter import font

from PIL import Image, ImageDraw, ImageTk

from .panel_widgets import FONT, PAPER, _icon, _photo, glyph


def _key_caps(image, key):
    """Cut both semicircles at final resolution, testing pixel centres."""
    w, h = image.size
    draw = ImageDraw.Draw(image)
    for y in range(h):
        # In doubled coordinates the radius is h and the row centre is 2*y+1.
        half_chord = math.isqrt(h*h - (2*y + 1 - h)**2)
        inset = (h - half_chord) // 2
        if inset:
            draw.line((0, y, inset-1, y), fill=key)
            draw.line((w-inset, y, w-1, y), fill=key)


def shortened(text, width, measure):
    """Leave room for a genuine ellipsis. Measure in the font used to draw."""
    if measure(text) <= width:
        return text
    if measure("…") > width:
        return ""
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(text[:mid] + "…") <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"


def placement(window, area, dock, bottom, width, height, gap):
    """Tk interprets '-N' relative to the far primary edge, not the virtual origin."""
    left, top, right, base = area
    x = {"left": left + gap, "right": right - width - gap}.get(dock, (right+left-width)//2)
    y = base - height - gap if bottom else top + gap
    x = max(left, min(x, right-width))
    y = max(top, min(y, base-height))
    dx = f"+{x}" if x >= 0 else f"-{window.winfo_screenwidth()-x-width}"
    dy = f"+{y}" if y >= 0 else f"-{window.winfo_screenheight()-y-height}"
    return f"{width}x{height}{dx}{dy}"


class StatusPill(tk.Canvas):
    """One canvas, one layout. Body and labels change on the same Tk turn."""
    key = "#010203"
    mint = "#7DEBCA"

    def __init__(self, parent, px, commands=None, place=None, *, drag=None, backdrop=None,
                 max_width=None):
        self.px, self.commands, self.place_strip = px, commands or {}, place
        self.backdrop = backdrop or self.key
        self.max_width = max_width
        self.drag, self.origin, self.dragging = drag, None, False
        super().__init__(parent, bg=self.backdrop, bd=0, highlightthickness=0, takefocus=False)
        self.content = self.meter = self.pressed = self.surface_key = None
        self.hits = {}
        self.rescale(px)
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<B1-Motion>", self.slide)
        self.bind("<Motion>", self.motion)
        self.bind("<Leave>", lambda e: self.config(cursor=""))

    def rescale(self, px):
        """Rebuild local pixel fonts and controls without changing other Tk windows."""
        content, self.content, self.surface_key = self.content, None, None
        self.px = px
        self.body = font.Font(root=self, family=FONT, size=-px(13), weight="bold")
        self.hint = font.Font(root=self, family=FONT, size=-px(12))
        self.esc = font.Font(root=self, family="Segoe UI", size=-px(12), weight="bold")
        self.h = max(px(44), max(f.metrics("linespace") for f in
                     (self.body, self.hint, self.esc)) + px(16))
        # Keep the keyboard and Stop under the pointer across the usual
        # "heard -> queued -> working -> step" transitions.
        self.working_width = max(self.body.measure(label) for label in (
            "等待推理 · 第 127 位", "第 999 步  ·  等待画面更新", "第 999 步  ·  输入文字")) + 1
        self.configure(height=self.h)
        self.wave = [_photo(_icon("live", self.mint, .14 + .86 * n / 10),
                            px(19), px(19)) for n in range(11)]
        self.keyboard = glyph("keyboard", PAPER, px(21))
        self.muted = glyph("muted", "#DADEE6", px(18))
        self.opening = glyph("mic", "#FFDB94", px(18))
        self.stop = glyph("stop", "#1B1C20", px(14))
        if content:
            self.pressed = None
            self.show(*content[:3], working=content[3])

    def action(self, x, y):
        if self.px(4) <= y < self.h - self.px(4):
            for cmd, (left, right) in self.hits.items():
                if left <= x < right:
                    return cmd

    def press(self, event):
        self.pressed = self.action(event.x, event.y)
        self.origin = ((event.x_root, event.y_root) if self.drag and self.pressed not in ("pause", "stop")
                       else None)
        self.dragging = False

    def slide(self, event):
        if self.origin is not None and (self.dragging or max(
                abs(event.x_root - self.origin[0]), abs(event.y_root - self.origin[1])) >= self.px(7)):
            self.dragging = True
            self.config(cursor="fleur")
            self.drag(event.x_root, event.y_root, False)

    def release(self, event):
        pressed, self.pressed = self.pressed, None
        self.origin = None
        if self.dragging:
            self.dragging = False
            self.config(cursor="")
            self.drag(event.x_root, event.y_root, True)
            return
        if pressed and pressed == self.action(event.x, event.y) and pressed in self.commands:
            self.commands[pressed]()

    def motion(self, event):
        cursor = "hand2" if self.action(event.x, event.y) in self.commands else ""
        if cursor != self.cget("cursor"):
            self.configure(cursor=cursor)

    def show(self, recording, status, hint, *, working=False):
        content = recording, status, hint, working
        if self.content == content:
            return
        self.content = content
        self.delete("all")
        self.hits.clear()
        self.meter = None
        self.tick = 0
        px, y = self.px, self.h // 2
        connecting = hint == "取消"
        x = px(14)

        def text(value, face, color, tag, minimum=0):
            nonlocal x
            item = self.create_text(x, y, text=value, fill=color, font=face, anchor="w", tags=tag)
            width = self.bbox(item)[2] - x
            if width < minimum:
                self.move(item, (minimum - width) // 2, 0)
            x += max(width, minimum)

        def divider():
            self.create_line(x, y-px(8), x, y+px(8), fill="#53565B", width=px(1))

        if not connecting:
            if working and not status:
                status = "正在听" if recording else "处理中"
            left = x - px(6)
            if recording is None:
                self.create_image(x, y, image=self.opening, anchor="w")
            elif recording:
                self.meter = self.create_image(x, y, image=self.wave[0], anchor="w")
            else:
                self.create_image(x, y, image=self.muted, anchor="w")
            x += px(25)
            text("开启中" if recording is None else "录音中" if recording else "已静音", self.body,
                 "#FFDB94" if recording is None else self.mint if recording else "#E3E5EB", "audio")
            x += px(11)
            self.hits["mic"] = left, x
            if status:
                divider()
                x += px(11)
        # Reserve all fixed controls in actual pixels, after rounding at
        # this DPI. An embedded strip has less room than a desktop overlay.
        key_width = self.esc.measure("Esc") + px(12)
        buttons = 0 if connecting else px(34) + (px(36) if working else 0)
        hint_item = self.create_text(0, y, text=hint, fill="#EBECF0", font=self.hint,
                                     anchor="w", tags="hint")
        hint_width = self.bbox(hint_item)[2]
        tail = px(4) + px(11) + key_width + px(7) + hint_width
        margin = px(16)
        if status:
            left = x - px(7)
            remaining = (self.max_width or px(496)) - x - px(10) - buttons - tail
            if working:
                # Trim padding before text so the queue position and the
                # Stop hit target stay stable during ordinary transitions.
                margin = max(px(8), min(margin, remaining - self.working_width))
            limit = min(self.working_width if working else px(205) + 1, remaining - margin)
            if self.body.measure(status) >= limit:
                # Preserve the number even in a narrow tour panel.
                status = status.replace("等待推理 · 第 ", "排队 · 第 ").replace("  ·  ", " · ")
            text(shortened(status, limit - 1, self.body.measure), self.body, PAPER, "status",
                 limit if working else 0)
            x += px(10)
            if not connecting:
                self.hits["details"] = left, x
        circle = None
        if not connecting:
            self.create_image(x+px(16), y, image=self.keyboard)
            self.hits["keyboard"] = x, x+px(32)
            x += px(34)
            if working:
                circle = x + px(16)
                self.create_image(circle, y, image=self.stop)
                self.hits["stop"] = x, x+px(32)
                x += px(36)
        x += px(4)
        divider()
        left = x + px(11)
        right = left + key_width
        self.create_text((left + right)//2, y, text="Esc", fill=PAPER, font=self.esc, tags="escape")
        x = right + px(7)
        self.move(hint_item, x, 0)
        w = x + hint_width + margin
        self.hits["pause"] = left - px(5), w - px(5)
        self.configure(width=w)
        surface = (w, left, right, circle)
        if self.surface_key == surface:
            self.tag_lower(self.create_image(0, 0, image=self.bg, anchor="nw", tags="surface"))
            return
        # Windows only hides exact key pixels. Filtering against the near-black
        # key creates a visible, clickable halo. Extend the rim through the
        # filter footprint instead. The embedded demo has a real background.
        rim = "#505258"
        keyed = self.backdrop == self.key
        im = Image.new("RGB", (w*3, self.h*3), rim if keyed else self.backdrop)
        draw = ImageDraw.Draw(im)
        draw.rounded_rectangle((0, 0, w*3-1, self.h*3-1), self.h*3//2,
                               fill="#232428", outline=rim, width=px(3))
        esc_radius = max(px(10), (self.esc.metrics("linespace")+px(4))//2)
        draw.rounded_rectangle((left*3, (y-esc_radius)*3, right*3, (y+esc_radius)*3),
                               px(15), fill="#393B40", outline="#64676F", width=px(3))
        if circle:
            r = px(13)
            draw.ellipse(((circle-r)*3, (y-r)*3, (circle+r)*3, (y+r)*3), fill=PAPER)
        im = im.resize((w, self.h), Image.Resampling.LANCZOS)
        if keyed:
            _key_caps(im, self.key)
        self.bg = ImageTk.PhotoImage(im, master=self)
        self.surface_key = surface
        self.tag_lower(self.create_image(0, 0, image=self.bg, anchor="nw", tags="surface"))
        if self.place_strip:
            self.place_strip(w, self.h)

    def level(self, volume):
        if self.meter:
            tick = round(math.sqrt(max(0, min(1, volume))) * (len(self.wave) - 1))
            if tick != self.tick:
                self.itemconfigure(self.meter, image=self.wave[tick])
                self.tick = tick
