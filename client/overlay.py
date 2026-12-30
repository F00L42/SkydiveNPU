"""Local-only screen guidance. All coordinates here are physical pixels."""
import ctypes as C
from ctypes import wintypes as W
import time
import tkinter as tk
from tkinter import font
import unicodedata

from .desktop import user, virtual_screen
from .panel_widgets import FONT, PAPER
from .strip import StatusPill


class Monitor(C.Structure):
    _fields_ = [("size", W.DWORD), ("bounds", W.RECT), ("work", W.RECT), ("flags", W.DWORD)]


def work_area(root, x=0, y=0):
    """The work area of the closest monitor, including negative origins."""
    info = Monitor()
    info.size = C.sizeof(info)
    handle = user.MonitorFromPoint(W.POINT(x, y), 2)
    user.GetMonitorInfoW.argtypes = (W.HANDLE, C.POINTER(Monitor))
    if handle and user.GetMonitorInfoW(handle, C.byref(info)):
        r = info.work
        return r.left, r.top, r.right, r.bottom
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def note_bounds(view, monitor):
    x, y, w, h = view.box
    left, top, right, bottom = monitor
    return (max(0, left - x), max(0, top - y), min(w, right - x), min(h, bottom - y))


def _inside(value, lo, hi):
    return max(lo, min(value, hi))


def _rounded(canvas, left, top, right, bottom, radius, **kwargs):
    r = min(radius, (right - left) // 2, (bottom - top) // 2)
    return canvas.create_polygon(
        left+r, top, right-r, top, right, top, right, top+r,
        right, bottom-r, right, bottom, right-r, bottom, left+r, bottom,
        left, bottom, left, bottom-r, left, top+r, left, top,
        smooth=True, splinesteps=16, **kwargs)


_CLOSING = "，。！？、；：…％）】》〉」』”’.,!?:;)]}"
_OPENING = "（【《〈「『“‘([{"
_PAIRS = dict(zip(_OPENING, "）】》〉」』”’)]}"))


def wrap_message(message, width, lines, measure, more="…"):
    """Fit a read-only preview. Only explicit omissions need a disclosure link."""
    result = []
    clipped = False

    def fit(text, budget):
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if measure(text[:mid]) <= budget:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def word(char):
        return char.isalnum() and unicodedata.east_asian_width(char) not in ("W", "F")

    def break_at(para, cut):
        mid = cut
        while mid and (para[mid] in _CLOSING or para[mid-1] in _OPENING
                       or unicodedata.combining(para[mid]) or para[mid] in "\ufe0f\u200d"
                       or para[mid-1] == "\u200d" or word(para[mid-1]) and word(para[mid])):
            mid -= 1
        # Check the *adjusted* break. If only the final 。 overflowed, moving
        # it off the next line may have put the break back inside 「保存」.
        for i in range(mid - 1, max(-1, mid - 12), -1):
            end = _PAIRS.get(para[i])
            if end:
                j = para.find(end, i + 1, i + 12)
                if i and j >= mid and measure(para[i:j+1]) <= width:
                    return i
                break
        # An identifier longer than the line still has to fit.
        return mid if mid and (mid >= cut//2 or not word(para[cut])) else cut

    while message and len(result) < lines:
        para, sep, rest = message.partition("\n")
        if len(result) + 1 == lines and (sep or measure(para) > width):
            cut = fit(para, width - measure(more))
            if 0 < cut < len(para):
                cut = break_at(para, cut)
            result.append(para[:cut].rstrip().rstrip(_OPENING) + more)
            clipped = True
            break
        if measure(para) <= width:
            result.append(para)
            message = rest
            continue
        cut = fit(para, width)
        if not cut:
            return more, True
        cut = break_at(para, cut)
        result.append(para[:cut].rstrip())
        message = para[cut:].lstrip() + sep + rest
    return "\n".join(result).strip(), clipped


def note(canvas, point, bounds, message, px):
    """Fit the actual Tk text box, including fallback glyphs and long URLs.

    Place the note beside the target. Flip at the far edges, then clamp the
    *whole* padded surface to the intersection of the window and monitor.
    """
    left, top, right, bottom = bounds
    gap = px(8)
    pad_x, pad_y = px(14), px(10)
    w = min(px(316), right - left - 2 * (gap + pad_x))
    h = bottom - top - 2 * (gap + pad_y)
    message = message.strip().replace("\r\n", "\n").replace("\r", "\n").expandtabs(2)
    if not message or min(w, h) < 4:
        return
    face = font.Font(root=canvas, family=FONT, size=-px(14))
    line = face.metrics("linespace")
    h = min(h, line * 12)
    item = canvas.create_text(0, 0, font=face, fill=PAPER, anchor="nw",
                              justify="left", tags="note-text")

    def fits(text):
        canvas.itemconfigure(item, text=text)
        x0, y0, x1, y1 = canvas.bbox(item)
        return x1 - x0 <= w and y1 - y0 <= h

    def layout():
        sample = message if len(message) <= 2048 else message[:2047] + "…"
        canvas.itemconfigure(item, width=0)
        wrapped, _ = wrap_message(sample, w-3, max(1, h//line), face.measure)
        if wrapped and fits(wrapped):
            return True
        canvas.itemconfigure(item, width=w-3)
        # Bound work for arbitrarily long notes, even on a tiny dialog. Tk
        # handles line breaks and fallback fonts differently from str slicing.
        if not fits("…"):
            return False
        lo, hi = 0, min(2048, len(message))
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if fits(message[:mid].rstrip() + "…"):
                lo = mid
            else:
                hi = mid - 1
        return fits(message[:lo].rstrip() + "…")

    if not layout():
        canvas.delete(item)
        return
    x, y = point
    x0, y0, x1, y1 = canvas.bbox(item)
    # Clamping a tall, wide note on a small work area can cover the
    # very control being explained. Reflow only if neither axis fits.
    beside = max(x - left, right - x) - 2 * (gap + pad_x)
    stacked = max(y - top, bottom - y) - 2 * (gap + pad_y)
    if x1 - x0 > beside and y1 - y0 > stacked:
        # Try the space with more room for whole lines first. If neither
        # side can fit even an ellipsis, keep the existing fitted note.
        choices = [(w, stacked), (beside, h)]
        choices.sort(key=lambda wh: wh[0] * (wh[1] // line), reverse=True)
        for w, h in choices + [(w, h)]:
            if min(w, h) >= 4 and layout():
                x0, y0, x1, y1 = canvas.bbox(item)
                break
        else:
            canvas.delete(item)
            return
    width, height = x1 - x0 + 2 * pad_x, y1 - y0 + 2 * pad_y
    start = x + gap if x + gap + width <= right - gap else x - gap - width
    above = y - gap - height
    base = y + gap if y + gap + height <= bottom - gap else above
    start = _inside(start, left + gap, right - gap - width)
    base = _inside(base, top + gap, bottom - gap - height)
    canvas.move(item, start + pad_x - x0, base + pad_y - y0)
    bg = _rounded(canvas, start, base, start+width, base+height, px(14),
                  fill="#202124", outline="#53565B", width=px(1), tags="note-surface")
    canvas.tag_lower(bg, item)
    # Keep the named Tk font alive for redraws.
    canvas.note_font = face
    return bg, item


def dismiss_origin(box, bounds, pointer, side):
    """Prefer top left, but never put a new control under the current cursor."""
    x, y, r, b = box
    left, top, right, bottom = bounds
    if min(right-left, bottom-top) < side:
        return None
    u, v = pointer
    half = side // 2
    for a, c in ((x, y), (r, y), (x, b), (r, b)):
        mx = _inside(a - half, left, right - side)
        my = _inside(c - half, top, bottom - side)
        if not (mx-3 <= u <= mx+side+3 and my-3 <= v <= my+side+3):
            return mx, my


def close_icon(win, side, command):
    """The only clickable surface. Never change the drawing's pass-through style."""
    button = tk.Canvas(win, width=side, height=side, bd=0, highlightthickness=0,
                       takefocus=False, bg=StatusPill.key, cursor="hand2")
    button.create_oval(1, 1, side-1, side-1, fill="#202124", outline="#929599")
    a = round(.34 * side)
    for y in (a, side-a):
        button.create_line(a, y, side-a, side-y, fill=PAPER,
                           capstyle="round", width=max(2, side // 12))
    button.pack()
    armed = False

    def pressed(_):
        nonlocal armed
        armed = True

    def released(event):
        nonlocal armed
        activate, armed = armed, False
        if activate and 0 <= event.x < side and 0 <= event.y < side:
            command()

    button.bind("<ButtonPress-1>", pressed)
    button.bind("<ButtonRelease-1>", released)
    return button


class Drawings:
    """One capture-excluded, click-through window for related marks and notes."""
    def __init__(self, root, view, show):
        self.view = view
        self.show = show
        self.dismiss = self.hovering = None
        self.blocked = False
        self.window = win = tk.Toplevel(root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-transparentcolor", StatusPill.key)
        win.configure(bg=StatusPill.key)
        x, y, w, h = view.box
        self.canvas = tk.Canvas(win, bg=StatusPill.key, width=w, height=h, bd=0,
                                highlightthickness=0, takefocus=False)
        self.canvas.pack()
        self.items = {}
        self.visible = show(win)
        if self.visible:
            hwnd = user.GetAncestor(win.winfo_id(), 2)
            self.visible = bool(user.SetWindowPos(W.HWND(hwnd), W.HWND(-1), x, y, w, h, 0x10))

    def hide_close(self):
        if self.dismiss:
            self.dismiss.destroy()
        self.dismiss = self.hovering = None

    def hover(self, px, clear, idle):
        # Only a visible drawing on an idle desktop needs pointer tracking.
        # No global hook, pointer movement, focus call or stored coordinates.
        if self.blocked:
            return
        point = W.POINT()
        if not idle or not user.GetCursorPos(C.byref(point)):
            self.hide_close()
            return
        u, v = self.view.box[:2]
        x, y = point.x-u, point.y-v
        side = px(24)
        if self.dismiss:
            a, b, c, d = self.canvas.bbox(*self.items[self.hovering][0])
            if a-side <= x <= c+side and b-side <= y <= d+side:
                return
            self.hide_close()
        r = px(4)
        hits = self.canvas.find_overlapping(x-r, y-r, x+r, y+r)
        key = next((k for item in reversed(hits) for k, (ids, _) in self.items.items()
                    if item in ids), None)
        if self.hovering != key:
            self.hovering, self.since = key, time.monotonic()
            return
        if key is None or time.monotonic() - self.since < .16:
            return
        bounds = note_bounds(self.view, work_area(self.window, point.x, point.y))
        origin = dismiss_origin(self.canvas.bbox(*self.items[key][0]), bounds, (x, y), side)
        if origin is None:
            return

        def dismiss():
            self.remove(key)
            if not self.items:
                clear()

        win = self.dismiss = tk.Toplevel(self.window)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-transparentcolor", StatusPill.key)
        win.configure(bg=StatusPill.key)
        close_icon(win, side, dismiss)
        left, top, width, height = virtual_screen()
        win.geometry(f"{side}x{side}+{left+width+200}+{top+height+200}")
        if self.show(win, controls=True):
            hwnd = user.GetAncestor(win.winfo_id(), 2)
            if user.SetWindowPos(W.HWND(hwnd), W.HWND(-1), u+origin[0], v+origin[1], side, side, 0x10):
                return
        self.hide_close()
        self.blocked = True  # Settings → Clear remains available.

    def add(self, name, points, message, px, clear):
        canvas = self.canvas
        x, y = points[0]
        stroke = max(2, px(3))
        blue = "#3888FF"
        if name == "note":
            # A replacement note must not obscure an earlier one.
            self.remove("note")
            u, v = self.view.box[:2]
            area = work_area(self.window, x + u, y + v)
            ids = note(canvas, (x, y), note_bounds(self.view, area), message, px)
            if ids:
                self.items["note"] = ids, None
            elif not self.items:
                clear()
            return
        if name == "point":
            r = px(20)
            ids = [canvas.create_oval(x-r, y-r, x+r, y+r, outline=color, width=width)
                   for color, width in ((PAPER, stroke + px(2)), (blue, stroke))]
        elif name == "mark":
            a, b = points[1]
            dx, dy = px(9), px(7)
            ids = [_rounded(canvas, min(x,a)-dx, min(y,b)-dy, max(x,a)+dx, max(y,b)+dy,
                            px(12), outline=color, width=width, fill="")
                   for color, width in ((PAPER, stroke + px(2)), (blue, stroke))]
        else:
            ids = [canvas.create_line(x, y, *points[1], fill=color, width=width, arrow="last",
                                      arrowshape=(px(12)+extra, px(16)+extra, px(6)+extra))
                   for color, width, extra in ((PAPER, stroke+px(2), px(1)), (blue, stroke, 0))]

        key = ids[0]

        def expire():
            self.remove(key)
            if not self.items:
                clear()

        # Keep annotations and short-lived pointers together. Bound the Tk
        # object count even if a peer sends many markings in a single turn.
        if len(self.items) >= 32:
            self.remove(next(i for i in self.items if i != "note"))
        self.items[key] = ids, self.window.after(5000, expire)
        canvas.tag_raise("note-surface")
        canvas.tag_raise("note-text")

    def remove(self, key):
        if key in self.items:
            if key == self.hovering:
                self.hide_close()
            ids, expiry = self.items.pop(key)
            if expiry:
                self.window.after_cancel(expiry)
            for item in ids:
                self.canvas.delete(item)

    def destroy(self):
        for key in list(self.items):
            self.remove(key)
        self.window.destroy()
