"""Measure Windows Hands pacing on a synthetic cursor and in-memory event sink.

No SendInput, desktop capture, physical hook or changes to system timer settings.
Use explicit times for button-down, interrupted drag, and button-up. Ensure
every move, click and release exactly matches the requested gesture.
"""
import argparse
import json
from pathlib import Path
import threading
import time
from unittest.mock import patch

from bench.control_cost import ms, stats
from client import desktop, escape
from client.reference import Reader


BOX = (-128, -32, 512, 288)
START, FINISH = (30, 24), (414, 228)
GESTURES = ("click", "double", "triple", "drag")


class Cursor:
    view = desktop.View(BOX, BOX[2:], 8)
    units = 511, 287

    def __init__(self):
        self.xy = BOX[:2]

    def check(self, view):
        if view != self.view:
            raise AssertionError("stale view")

    def target(self, view, point):
        self.check(view)
        left, top, w, h = BOX
        if not (left <= point[0] < left+w and top <= point[1] < top+h):
            raise AssertionError("target escaped synthetic surface")

    def pointer(self):
        return self.xy


class Recorder(desktop.Hands):
    def __init__(self):
        super().__init__(Cursor())
        self.armed_at = ms()
        self.down = threading.Event()
        self.events = []

    def _send(self, event):
        stamp = ms()
        if event.kind != 0:
            raise AssertionError("unexpected keyboard input")
        m = event.body.mouse
        if m.flags == 0xC001:
            left, top, w, h = BOX
            self.desk.xy = left + (m.x*w)//65536, top + (m.y*h)//65536
        self.events.append((m.flags, self.desk.xy, stamp))
        if m.flags == 2:
            self.down.set()


def perform(name, interrupt=None, *, timing=None):
    if name not in GESTURES or interrupt not in (None, "stop", "takeover"):
        raise ValueError("unknown synthetic gesture")
    if interrupt and name != "drag":
        raise ValueError("only interrupt drags")
    args = START+FINISH if name == "drag" else START
    step, = Reader().feed("«"+name+"!"+",".join(map(str, args))+"»")
    h = Recorder()
    if timing is not None:
        h.timing = timing
    stamps = []

    def interrupt_drag():
        if h.down.wait(2):
            time.sleep(.001)
            stamps.append(ms())
            if interrupt == "stop":
                h.cancel.set()
            else:
                escape._mark_input()
                if hasattr(h.cancel, "wake"):
                    h.cancel.wake()

    thread = threading.Thread(target=interrupt_drag, daemon=True) if interrupt else None
    with patch.object(desktop, "user", object(), create=True), \
            patch.object(desktop, "virtual_screen", lambda: BOX), \
            patch.object(escape, "_last_input", float("-inf")):
        if thread:
            thread.start()
        try:
            start = ms()
            h.perform(step, h.desk.view, h.desk.units)
            if interrupt:
                raise AssertionError("missed interruption")
        except (desktop.Interrupted, desktop.Takeover) as error:
            if interrupt != ("stop" if isinstance(error, desktop.Interrupted) else "takeover"):
                raise
        finally:
            end = ms()
            if thread:
                thread.join(3)
    first = h.desk.view.map(*START, h.desk.units)
    last = h.desk.view.map(*FINISH, h.desk.units)
    expected = [(0xC001, first)]
    if name == "drag":
        expected.append((2, first))
        if not interrupt:
            for i in range(1, 13):
                expected.append((0xC001, tuple(round(x+(y-x)*i/12) for x,y in zip(first, last))))
        expected.append((4, first if interrupt else last))
    else:
        clicks = {"click": 1, "double": 2, "triple": 3}[name]
        expected.extend([(2, first), (4, first)] * clicks)
    if h.buttons or h.keys or [(kind, xy) for kind, xy, _ in h.events] != expected:
        raise AssertionError("unexpected gesture, lost release or incorrect position")
    if not interrupt:
        return end-start
    if len(stamps) != 1 or thread.is_alive() or stamps[0] > h.events[-1][2]:
        raise AssertionError("interrupted after release")
    return h.events[-1][2]-stamps[0]


def measure(repeat):
    trial = {key: stats([perform(key) for _ in range(repeat)]) for key in GESTURES}
    for kind in ("stop", "takeover"):
        trial["drag_"+kind] = stats([perform("drag", kind) for _ in range(repeat)])
    return dict(mode="synthetic Windows cursor and in-memory input sink", exact_events=True,
                repeat=repeat, units="ms", results=trial)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=32)
    args = parser.parse_args()
    if args.repeat < 1 or args.out.exists():
        parser.error("provide a fresh output path and a positive repetition count")
    result = measure(args.repeat)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print(json.dumps(result))
