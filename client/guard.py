"""In-memory checks for Windows input. No image samples or key names are logged."""
from collections import deque
import math
import re
from typing import NamedTuple

import numpy as np

from .desktop import DRAW, ENDINGS, FocusChanged, Refused, Takeover, points
from .reference import MODIFIERS


class Stale(Refused):
    reason = "stale"


class Repeat(Refused):
    reason = "repeat"


class _Observation(NamedTuple):
    signature: tuple | None
    foreground: int
    sample: np.ndarray | None
    frame: int


FEEDBACK = {
    "focus": "Window changed. Observe the foreground again.",
    "stale": "Source frame expired or changed. Wait for a fresh image.",
    "blocked": "Input blocked. Check the target.",
    "invalid": "Invalid RIL. Use key!tab, key!ctrl,a or key!enter.",
    "repeat": "Repeated action without visible progress. Stop.",
    "user": "User took control. Stop.",
}
MAX_AGE_MS = 6000
QUIET_MS = 250
MAX_CYCLE = 4
SCROLL_LIMIT = 8


def single_button(task):
    """Narrow, standalone button requests only. Never infer a cap for a workflow."""
    text = re.sub(r"\s+", "", task)
    match = re.fullmatch(r"(?:请)?(?:单击|点击)(?:一下|一次)?([\w-]{1,32})按钮"
                         r"(?:[，,。]?只(?:点击|点|单击)一次)?[。！!.]?", text)
    return bool(match and not re.search(r"点|击|次|遍|重复|接着|连续|反复|再|然后|并|分别|和|以及|依次|按钮",
                                        match[1]))


def _changed(a, b, near=None, *, stale=False, scroll=False):
    if a is b:
        return False
    if a is None or b is None or a.shape != b.shape:
        return True
    mask = np.any(np.abs(a.astype(np.int16) - b) > 36, axis=2)
    # Ignore tiny animation/clock changes. Around a click a small dialog or
    # disappearing target matters even when almost the entire screen is static.
    # A scrolling list can be a tiny part of a large desktop. Even a small
    # patch of moving text should let the user continue scrolling.
    threshold = .001 if scroll else .012
    if mask.mean() >= (.08 if stale else threshold):
        return True
    if near is None:
        return False
    x, y = (round(t * (s - 1)) for t, s in zip(near, mask.shape[::-1]))
    region = mask[max(0, y-3):y+4, max(0, x-3):x+4]
    return bool(region.size and region.mean() >= (.25 if stale else .12))


class ReplyOrder:
    """Match overlapping requests using the existing ordered LOG.turn metadata.

    A cumulative TOKENS packet can be coalesced, or arrive either side of
    LOG.heard. Only the terminal result needs to wait. The server echoes
    both text stamps and speech endpoints in turn.heard on the client clock.
    No task text, clock conversion, or new message is needed.
    """
    def __init__(self):
        self.latest = 0
        self.floor = 1
        self.next_frame = 0
        self.waiting = None

    def request(self, stamp, active, next_frame):
        self.floor = max(self.floor, self.latest + 1)
        self.waiting = stamp if active else None
        self.next_frame = next_frame

    def observe(self, frame):
        # A picture first captured after the correction cannot be the
        # source of a previously generated result. Standalone replays do
        # not need to synthesize LOG.turn for this unambiguous case.
        if frame >= self.next_frame:
            self.waiting = None

    def turn(self, turn, acted):
        n, heard = turn.get("n"), turn.get("heard")
        if type(n) is not int or not self.latest < n <= acted + 64:
            return
        self.latest = n
        if self.waiting is None or not isinstance(heard, list):
            return
        for pair in heard:
            if (not isinstance(pair, list) or len(pair) != 2
                    or type(pair[1]) not in (int, float) or not math.isfinite(pair[1])):
                return
        if any(pair[1] == self.waiting for pair in heard):
            self.floor = max(self.floor, n)
            self.waiting = None
        else:
            self.floor = max(self.floor, n + 1)


class InputGuard:
    def __init__(self):
        self.samples = {}
        self.recent = deque(maxlen=2 * MAX_CYCLE)
        self.scrolls = deque(maxlen=SCROLL_LIMIT - 1)
        self.reset()

    def reset(self, task=""):
        self.recent.clear()
        self.scrolls.clear()
        self.switch_frame = -1
        self.failure = None
        self.count = 0
        self.single = single_button(task)

    def observe(self, n, pixels, *, unchanged=False):
        if unchanged and n-1 in self.samples:
            self.samples[n] = self.samples[n-1]
        else:
            h, w = pixels.shape[:2]
            self.samples[n] = pixels[::max(1, h//72), ::max(1, w//128), :3].copy()
        self.samples.pop(n - 96, None)

    def reject(self, reason, view):
        self.count = self.count + 1 if self.failure == view else 1
        self.failure = view
        return self.count >= 3 or reason in ("user", "repeat")

    def before(self, step, view, units, source, latest, latest_view, age, human,
               *, continuing_text=False):
        if human:
            raise Takeover()
        name = "type" if step[0] == "text" else step[1]
        if name in ENDINGS:
            # The foreground can stay the same while a new page replaces
            # a loading/error screen. Recheck before reporting completion.
            if (source <= self.switch_frame or age > MAX_AGE_MS
                    or _changed(self.samples.get(source), self.samples.get(latest), stale=True)):
                raise Stale()
            return None
        if name in {"clear", "noop", "pause"}:
            return None
        if view != latest_view:
            raise FocusChanged()
        if (step[0] == "event" and not step[3] and
                (name == "keyup" or (name == "mouseup" and not step[2]))):
            # A pure release can proceed even on an old image. An up event
            # with movement or modifiers still needs a valid source.
            return None
        if source <= self.switch_frame:
            # A switch can still be pending when the OS reports the previous
            # foreground HWND. Require a post-shortcut frame, not a new HWND.
            raise FocusChanged()
        if age > MAX_AGE_MS:
            raise Stale()
        points(step, view, units)
        if name in DRAW:
            near = tuple(float(v)/scale for v, scale in zip(step[2], units))
            if _changed(self.samples.get(source), self.samples.get(latest), near, stale=True):
                raise Stale()
            return None
        signature = near = None
        if name in ("click", "double", "triple", "right", "middle", "drag"):
            signature = (name,)
            if len(step[2]) >= 2:
                near = tuple(float(v) / scale for v, scale in zip(step[2], units))
                signature += near
                if name == "drag":
                    signature += tuple(float(v) / scale for v, scale in zip(step[2][2:], units))
        elif name == "scroll":
            amount = float(step[2][0])
            direction = (amount > 0) - (amount < 0)
            position = tuple(float(v) / scale for v, scale in zip(step[2][1:], units))
            signature = ("scroll", direction, tuple(step[3]), position)
        elif name == "key":
            keys = tuple(MODIFIERS.get(k.lower(), k.lower()) for k in (*step[3], *step[2]))
            if len(keys) > 1 or keys in (("enter",), ("return",), ("tab",)):
                signature = ("key", *keys)
        now = self.samples.get(latest)
        if not continuing_text and _changed(self.samples.get(source), now, near, stale=True):
            raise Stale()
        if name == "move":
            return None
        record = _Observation(signature, view.foreground, now, latest)
        if self.single and name in ("click", "double", "triple"):
            # Two independent programs can repeat the same target after it
            # visibly changes state. Stop before sending the second input.
            if name != "click" or (self.recent and self.recent[-1].foreground == view.foreground
                                   and _same_signature(self.recent[-1].signature, signature)):
                raise Repeat()
        if name == "scroll":
            if (len(self.scrolls) == self.scrolls.maxlen
                    and all(_same_scroll(r, record) for r in self.scrolls)):
                raise Repeat()
            return record
        if signature is not None:
            # Detect a third identical click/chord, or a third pass through
            # a 2- to 4-action cycle. Compare the screen at the same phase,
            # so a loop between two apps can be detected even across switches.
            seq = [*self.recent, record]
            # Count an explicit double/triple as one action. Small selection
            # or caret changes can be lost in the thumbnail, so allow a longer
            # run for these actions but still detect mixed cycles.
            longer_run = signature == ("key", "tab") or name in ("double", "triple")
            if longer_run:
                if len(seq) >= 5 and all(_same(a, record) for a in seq[-5:-1]):
                    raise Repeat()
            for width in range(2 if longer_run else 1, MAX_CYCLE + 1):
                if len(seq) < width * 2 + 1:
                    break
                if (width > 1 and not _switch(signature)
                        and all(_same_signature(r.signature, signature) for r in seq[-width:])):
                    continue  # A changing screen can legitimately need the same click again.
                if all(_same(a, b) for a, b in zip(seq[-width-1:], seq[-2*width-1:-width])):
                    raise Repeat()
        return record

    def success(self, record):
        if record is None:
            return
        self.failure, self.count = None, 0
        signature = record.signature
        if signature is not None and signature[0] == "scroll":
            self.recent.clear()
            self.scrolls.append(record)
            return
        self.scrolls.clear()
        if signature is None:
            self.recent.clear()
        else:
            self.recent.append(record)
            if _switch(signature):
                self.switch_frame = record.frame


def _switch(signature):
    keys = signature[1:]
    return signature[0] == "key" and (
        ("alt" in keys and ("tab" in keys or "f4" in keys))
        or ("cmd" in keys and any(k in keys for k in ("r", "e", "s", "d", "tab"))))


def _same(a, b):
    if a.foreground != b.foreground or not _same_signature(a.signature, b.signature):
        return False
    sig = a.signature
    near = sig[1:3] if sig[0] != "key" and len(sig) >= 3 else None
    return not _changed(a.sample, b.sample, near)


def _same_signature(a, b):
    if a[0] != b[0] or len(a) != len(b):
        return False
    if a[0] == "key" or len(a) == 1:
        return a == b
    return _near(a[1:], b[1:])


def _near(a, b):
    return len(a) == len(b) and all(
        abs(x - y) < (.016 if i % 2 else .01) for i, (x, y) in enumerate(zip(a, b)))


def _same_scroll(a, b):
    pos = b.signature[3]
    return (a.foreground == b.foreground and a.signature[:3] == b.signature[:3]
            and _near(a.signature[3], pos)
            and not _changed(a.sample, b.sample, pos or None, scroll=True))
