"""Physical Windows pixels, including negative origins. No clipboard or disk capture."""
import ctypes as C
import os
import sys
import threading
from contextlib import contextmanager
from ctypes import wintypes as W
from dataclasses import dataclass

from . import escape
from .capture import CaptureTimeout, CaptureWorker
from .pacing import TIMINGS, Interrupt
from .pixels import Converter
from .reference import MODIFIERS, character, problem, wire


class Refused(Exception):
    """Only the reason code is returned to the caller."""
    reason = "invalid"


class FocusChanged(Refused):
    reason = "focus"


class Blocked(Refused):
    reason = "blocked"


class Takeover(Refused):
    reason = "user"


class Paused(FocusChanged):
    """Do not capture a restricted window while another application has focus."""


class DesktopInactive(Paused):
    """A different Win32 desktop now receives user input. Require explicit resume."""


class Interrupted(Exception):
    """Explicit stop, shutdown or link loss interrupted a step."""


@dataclass(frozen=True)
class View:
    # Physical xywh, transmitted size, foreground HWND, DPI, focus generation.
    box: tuple[int, int, int, int]
    size: tuple[int, int]
    foreground: int
    dpi: int = 96
    generation: int = 0

    @property
    def content(self):
        _, _, w, h = self.box
        W, H = self.size
        scale = min(W / w, H / h)
        cw, ch = max(1, round(w * scale)), max(1, round(h * scale))
        return (W - cw) // 2, (H - ch) // 2, cw, ch

    def map(self, x, y, units):
        """Inclusive action maxima -> physical pixels. Reject, never clamp."""
        u, v = units
        x, y = float(x), float(y)
        if not (0 <= x <= u and 0 <= y <= v):
            raise Refused("coordinates outside units")
        W, H = self.size
        dx, dy, cw, ch = self.content
        px = round(x / u * (W - 1)) - dx
        py = round(y / v * (H - 1)) - dy
        if not (0 <= px < cw and 0 <= py < ch):
            raise Refused("coordinates in padding")
        left, top, w, h = self.box
        return (left + round(px * (w - 1) / max(1, cw - 1)),
                top + round(py * (h - 1) / max(1, ch - 1)))

    def pointer(self, xy):
        """Pointer fields always use 0..999, even for a pixel-based action grid."""
        left, top, w, h = self.box
        x, y = xy[0] - left, xy[1] - top
        if not (0 <= x < w and 0 <= y < h):
            return wire.OFF, wire.OFF
        W, H = self.size
        dx, dy, cw, ch = self.content
        return (round((dx + x * (cw - 1) / max(1, w - 1)) / (W - 1) * 999),
                round((dy + y * (ch - 1) / max(1, h - 1)) / (H - 1) * 999))


class Mouse(C.Structure):
    _fields_ = [("x", W.LONG), ("y", W.LONG), ("data", W.DWORD),
                ("flags", W.DWORD), ("time", W.DWORD), ("extra", C.c_size_t)]


class Key(C.Structure):
    _fields_ = [("vk", W.WORD), ("scan", W.WORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", C.c_size_t)]


class Body(C.Union):
    _fields_ = [("mouse", Mouse), ("key", Key)]


class Input(C.Structure):
    _fields_ = [("kind", W.DWORD), ("body", Body)]


if sys.platform == "win32":
    user = C.WinDLL("user32", use_last_error=True)
    for _name, _result, *_args in (
        ("SetProcessDpiAwarenessContext", W.BOOL, W.HANDLE),
        ("SetThreadDpiAwarenessContext", W.HANDLE, W.HANDLE),
        ("GetForegroundWindow", W.HWND),
        ("GetThreadDesktop", W.HANDLE, W.DWORD),
        ("GetUserObjectInformationW", W.BOOL, W.HANDLE, C.c_int, C.c_void_p, W.DWORD,
         C.POINTER(W.DWORD)),
        ("SetForegroundWindow", W.BOOL, W.HWND),
        ("GetWindowThreadProcessId", W.DWORD, W.HWND, C.POINTER(W.DWORD)),
        ("GetWindow", W.HWND, W.HWND, W.UINT),
        ("GetAncestor", W.HWND, W.HWND, W.UINT),
        ("GetClientRect", W.BOOL, W.HWND, C.POINTER(W.RECT)),
        ("ClientToScreen", W.BOOL, W.HWND, C.POINTER(W.POINT)),
        ("WindowFromPoint", W.HWND, W.POINT),
        ("GetCursorPos", W.BOOL, C.POINTER(W.POINT)),
        ("MonitorFromPoint", W.HANDLE, W.POINT, W.DWORD),
        ("GetDpiForWindow", W.UINT, W.HWND),
        ("IsWindowVisible", W.BOOL, W.HWND),
        ("IsIconic", W.BOOL, W.HWND),
        ("ShowWindow", W.BOOL, W.HWND, C.c_int),
        ("VkKeyScanW", C.c_short, W.WCHAR),
        ("MapVirtualKeyW", W.UINT, W.UINT, W.UINT),
        ("SendInput", W.UINT, W.UINT, C.POINTER(Input), C.c_int),
    ):
        _f = getattr(user, _name)
        _f.argtypes, _f.restype = _args, _result


def enable_dpi():
    if sys.platform != "win32":
        raise RuntimeError("Windows required")
    user.SetProcessDpiAwarenessContext(-4)  # PER_MONITOR_AWARE_V2, before Tk/MSS
    if not user.SetThreadDpiAwarenessContext(-4):
        raise OSError("per-monitor DPI awareness unavailable")


def pid(hwnd):
    value = W.DWORD()
    user.GetWindowThreadProcessId(hwnd, C.byref(value))
    return value.value


def input_desktop():
    """UOI_IO on this thread's borrowed desktop handle. Never open or switch desktops."""
    return receives_input(user.GetThreadDesktop(threading.get_native_id()))


def receives_input(handle):
    active = W.BOOL()
    return bool(handle and user.GetUserObjectInformationW(
        handle, 6, C.byref(active), C.sizeof(active), None) and active.value)


def virtual_screen():
    return tuple(user.GetSystemMetrics(i) for i in (76, 77, 78, 79))


def absolute(x, origin, span):
    # SendInput selects floor(value * span / 65536). Aim at the pixel centre.
    if not (origin <= x < origin + span):
        raise Refused("outside virtual desktop")
    return ((x - origin) * 65536 + 32768) // span


_screen_owner = threading.Lock()


class ScreenSource:
    """Thread-local GDI capture for desktop sessions. No access to user input."""
    def __init__(self):
        import mss
        # Never accumulate stuck GDI owners if a session is reopened after a
        # timeout. Synthetic surfaces and other processes have their own owner.
        if not _screen_owner.acquire(blocking=False):
            raise CaptureTimeout()
        try:
            enable_dpi()
            self.grabber = mss.MSS()
        except BaseException:
            _screen_owner.release()
            raise

    @staticmethod
    def _check(view):
        if not input_desktop():
            raise DesktopInactive()
        if user.GetForegroundWindow() != view.foreground or virtual_screen() != view.box:
            raise Paused("foreground or geometry changed during capture")

    def grab(self, view, cancelled):
        self._check(view)
        x, y, w, h = view.box
        if cancelled():
            return None
        shot = self.grabber.grab((x, y, x + w, y + h))
        self._check(view)
        return shot

    def close(self):
        if self.grabber is not None:
            try:
                self.grabber.close()
            finally:
                self.grabber = None
                _screen_owner.release()


class Desk:
    make_room = None

    @staticmethod
    def input_ready():
        return input_desktop()

    def __init__(self, hwnd=None, size=(1280, 736)):
        enable_dpi()
        if any(i <= 0 or i % 32 for i in size):
            raise ValueError("size must be a positive multiple of 32")
        self.size, self.hwnd = tuple(size), hwnd
        if hwnd is not None:
            self.hwnd = user.GetAncestor(hwnd, 2)  # GA_ROOT
            if not self.hwnd or not pid(self.hwnd):
                raise ValueError("invalid HWND")
            self.owner_pid = pid(self.hwnd)
        self.grabber = None
        self.converter = Converter()
        # The restricted-window experiments also issue inline reads
        # immediately before an input. Keep their capture owner unchanged.
        self.video = CaptureWorker(ScreenSource) if self.hwnd is None else None
        self.previous = None
        self.generation = 0

    def activate(self):
        if self.hwnd and self.input_ready():
            if user.IsIconic(self.hwnd):
                user.ShowWindow(self.hwnd, 9)
            user.SetForegroundWindow(self.hwnd)

    def belongs(self, hwnd):
        if self.hwnd is None:
            return True
        if pid(self.hwnd) != self.owner_pid:
            return False
        hwnd = user.GetAncestor(hwnd, 2)
        while hwnd:
            if hwnd == self.hwnd:
                return True
            hwnd = user.GetWindow(hwnd, 4)  # GW_OWNER, including nested dialogs
        return False

    def current(self):
        if not self.input_ready():
            self.previous = None
            self.generation += 1
            raise DesktopInactive()
        fg = user.GetForegroundWindow()
        process = pid(fg) if fg else 0
        if process in (0, os.getpid()) or not self.belongs(fg):
            if self.previous is not None:
                self.previous = None
                self.generation += 1
            raise Paused("focus outside target")
        box = virtual_screen()
        if self.hwnd:
            r, p = W.RECT(), W.POINT()
            if (not user.IsWindowVisible(fg) or user.IsIconic(fg)
                    or not user.GetClientRect(fg, C.byref(r))
                    or not user.ClientToScreen(fg, C.byref(p))):
                raise Paused("target not visible")
            box = p.x, p.y, r.right, r.bottom
        if min(box[2:]) <= 0:
            raise Paused("empty desktop")
        dpi = user.GetDpiForWindow(fg)
        signature = box, fg, process, dpi
        if signature != self.previous:
            self.previous = signature
            self.generation += 1
        return View(box, self.size, fg, dpi, self.generation)

    def check(self, view):
        if self.current() != view:
            raise FocusChanged("window changed; use the new screen")
        if pid(view.foreground) == os.getpid():
            raise FocusChanged("client has focus")

    def target(self, view, point):
        if view.pointer(point)[0] == wire.OFF:
            raise Refused("outside captured area")
        p = W.POINT(*point)
        hwnd = user.WindowFromPoint(p)
        if hwnd and self.make_room and pid(hwnd) == os.getpid():
            # Only our floating strip can yield. Never click through a panel
            # or another local window, even if its position changes meanwhile.
            if self.make_room(user.GetAncestor(hwnd, 2)):
                self.check(view)
                hwnd = user.WindowFromPoint(p)
        if (not user.MonitorFromPoint(p, 0) or not hwnd or not self.belongs(hwnd)
                or pid(hwnd) == os.getpid()):
            raise Blocked("point outside allowed windows")

    def pointer(self):
        p = W.POINT()
        if not user.GetCursorPos(C.byref(p)):
            raise Paused("pointer unavailable")
        return p.x, p.y

    def capture(self):
        import mss
        view = self.current()
        if self.grabber is None:
            self.grabber = mss.MSS()
        x, y, w, h = view.box
        shot = self.grabber.grab((x, y, x + w, y + h))
        if self.current() != view:
            raise Paused("window moved during capture")
        return self.converter.convert(shot, view), view

    def close(self):
        self.converter.clear()
        if self.video is not None:
            self.video.close()
        if self.grabber is not None:
            self.grabber.close()
            self.grabber = None


VK = {
    "return": 13, "enter": 13, "kp_enter": 13, "tab": 9, "space": 32,
    "backspace": 8, "delete": 46, "forwarddelete": 46, "escape": 27, "esc": 27,
    "left": 37, "up": 38, "right": 39, "down": 40, "home": 36, "end": 35,
    "page_up": 33, "pageup": 33, "page_down": 34, "pagedown": 34, "insert": 45,
    "ctrl": 17, "shift": 16, "alt": 18, "cmd": 91,
    **{f"f{i}": 111 + i for i in range(1, 20)},
}
POINTER = {"click", "double", "triple", "middle", "right", "move", "drag",
           "scroll", "mousedown", "mouseup"}
DRAW = {"mark", "note", "arrow", "point", "clear"}
ENDINGS = {"done", "fail", "answer"}


def points(step, view, units):
    """Validate a whole step before pressing even a modifier."""
    if problem(step):
        # A fixed hint helps the next turn recover. problem(step) itself
        # can contain the original command, which must not enter the logs.
        if step[0] == "bad" or (step[0] == "event" and step[1] not in POINTER | DRAW):
            raise Refused("invalid RIL event; use key!tab for Tab, key!ctrl,a for Ctrl+A, key!enter for Enter")
        raise Refused("invalid RIL arguments")
    if step[0] == "text":
        return []
    _, name, args, _ = step
    if name == "type":
        raise Refused("type requires quoted text")
    if name not in POINTER | DRAW:
        return []
    if name == "scroll":
        n = float(args[0])
        if not n.is_integer() or abs(n) > 10:
            raise Refused("scroll must be an integer between -10 and 10")
        args = args[1:]
    if name == "note":
        args = args[:2]
    return [view.map(x, y, units) for x, y in zip(args[::2], args[1::2])]


def vk_codes(key, shortcut=False):
    k = key.lower()
    k = MODIFIERS.get(k, k)
    if k in VK:
        return [VK[k]]
    # In Ctrl+A/Win+E the capital names a key. Shift must be explicit.
    char = character(k if shortcut and key.isascii() else key)
    code = user.VkKeyScanW(char) if char and ord(char) <= 65535 else -1
    if code < 0:
        raise Refused("unsupported key; use type for text")
    return [vk for mask, vk in ((256, 16), (512, 17), (1024, 18)) if code & mask] + [code & 255]


class Hands:
    """Owned by the session thread. Stop/connection loss can interrupt any hold."""
    def __init__(self, desk, cancel=None):
        self.desk = desk
        self.timing = TIMINGS["balanced"]
        self.cancel = cancel or Interrupt()
        self.keys = []
        self.buttons = []
        self.view = None
        self.armed_at = None
        self.scan_only = os.getenv("SKYDIVE_SCAN_ONLY") == "1"

    @staticmethod
    def _send(*events):
        buf = (Input * len(events))(*events)
        if user.SendInput(len(buf), buf, C.sizeof(Input)) != len(buf):
            raise Blocked("SendInput blocked")

    def _taken_over(self):
        return self.armed_at is not None and escape.last_input() > self.armed_at

    def _hold(self, delay):
        if isinstance(self.cancel, Interrupt):
            self.cancel.hold(delay, self._taken_over)
        else:
            self.cancel.wait(delay)

    def _guard(self, delay=0):
        if delay:
            self._hold(delay)
        if self.cancel.is_set():
            raise Interrupted
        if self._taken_over():
            raise Takeover()
        self.desk.check(self.view)

    def _key(self, vk, down):
        if down == (vk in self.keys):
            return
        if down:
            self._guard()
        ext = vk in {33, 34, 35, 36, 37, 38, 39, 40, 45, 46, 91}
        # Browser KeyboardEvent.code depends on the physical scan code.
        # Keep virtual-key semantics and supply the matching scan on release too.
        scan = user.MapVirtualKeyW(vk, 0)
        flags = ext | (0 if down else 2)
        if self.scan_only and scan:
            flags |= 8  # KEYEVENTF_SCANCODE. Keep VK fallback for unmapped keys.
        self._send(Input(1, Body(key=Key(0 if flags & 8 else vk, scan, flags))))
        (self.keys.append if down else self.keys.remove)(vk)

    def _button(self, flag, down):
        if down == (flag in self.buttons):
            return
        if down:
            self._guard()
            self.desk.target(self.view, self.desk.pointer())
            self._guard()
        self._send(Input(0, Body(mouse=Mouse(0, 0, 0, flag if down else flag * 2))))
        (self.buttons.append if down else self.buttons.remove)(flag)

    def drop(self):
        # Attempt all releases, even if one is denied by Windows (e.g. UAC).
        for fn, held in ((self._button, self.buttons), (self._key, self.keys)):
            for code in reversed(held[:]):
                try:
                    fn(code, False)
                except Refused:
                    pass
        if self.buttons or self.keys:
            raise Refused("input release blocked")

    @contextmanager
    def _holding(self, codes):
        added = []
        try:
            for code in codes:
                if code not in self.keys:
                    self._key(code, True)
                    added.append(code)
            yield
        finally:
            for code in reversed(added):
                self._key(code, False)

    def _type(self, text):
        # Space out short pieces in deliberate mode. Coalesced packets can
        # carry a long paste. Limit to five extra waits over the entire piece.
        stride = max(1, (len(text) + 5) // 6) if self.timing.character else 0
        for i, ch in enumerate(text):
            if stride and i and i % stride == 0:
                self._hold(self.timing.character)
            self._guard()
            if ch in "\n\r\t":
                with self._holding([9 if ch == "\t" else 13]):
                    self._hold(.002)
                continue
            utf16 = ch.encode("utf-16-le", errors="surrogatepass")
            events = []
            for offset in range(0, len(utf16), 2):
                scan = int.from_bytes(utf16[offset:offset + 2], "little")
                events.extend(Input(1, Body(key=Key(0, scan, flags))) for flags in (4, 6))
            self._send(*events)

    def _move(self, target, glide=False):
        left, top, w, h = virtual_screen()
        start = self.desk.pointer()
        count = 12 if glide else 1
        for k in range(1, count + 1):
            self._guard(self.timing.glide if glide else 0)
            xy = tuple(round(s + (t - s) * k / count) for s, t in zip(start, target))
            self.desk.target(self.view, xy)
            data = Mouse(absolute(xy[0], left, w), absolute(xy[1], top, h), 0, 0xC001)
            # target() may have waited for the control strip to move.
            self._guard()
            self._send(Input(0, Body(mouse=data)))
        self._guard(.002)
        if self.desk.pointer() != target:
            raise Blocked("pointer moved unexpectedly")

    def _mouse(self, name, args, coords):
        for xy in coords or [self.desk.pointer()]:
            self.desk.target(self.view, xy)
        if coords:
            self._move(coords[0], bool(self.buttons))
        if name == "move":
            return
        if name == "scroll":
            steps = int(float(args[0]))
            if steps:
                self._guard()
                self._send(Input(0, Body(mouse=Mouse(0, 0, steps * 120, 0x800))))
        elif name in {"mousedown", "mouseup"}:
            self._button(2, name == "mousedown")
        elif name == "drag":
            self._button(2, True)
            try:
                self._guard(.012)
                self._move(coords[1], glide=True)
                self._guard(.01)
            finally:
                self._button(2, False)
        else:
            flag = {"right": 8, "middle": 32}.get(name, 2)
            for i in range({"double": 2, "triple": 3}.get(name, 1)):
                if i:
                    self._guard(self.timing.repeat)
                if coords and self.desk.pointer() != coords[0]:
                    raise Blocked("pointer moved unexpectedly")
                self._button(flag, True)
                try:
                    self._hold(self.timing.click)
                finally:
                    self._button(flag, False)

    def perform(self, step, view, units):
        coords = points(step, view, units)
        self.view = view
        if step[0] == "text":
            self._type(step[1])
            return
        _, name, args, held = step
        if name in ENDINGS:
            self.drop()
            self._guard()
            return
        if name in {"noop", "pause", "clear"}:
            return
        self._guard()
        if name in DRAW:
            return
        mods = [code for k in held for code in vk_codes(k)]
        shortcut = bool(mods) or any(k.lower() in MODIFIERS for k in args)
        if name == "key":
            mods.extend(code for k in args for code in vk_codes(k, shortcut))
        with self._holding(mods):
            if name == "key":
                self._hold(self.timing.key)
            elif name in {"keydown", "keyup"}:
                codes = [code for k in args for code in vk_codes(k, shortcut)]
                if name == "keydown":
                    for code in codes:
                        self._key(code, True)
                else:
                    for code in reversed(codes or self.keys[:]):
                        self._key(code, False)
            elif name in POINTER:
                self._mouse(name, args, coords)
