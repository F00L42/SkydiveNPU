"""Compare local gesture speeds. Only a synthetic cursor and event recorder are used."""
import argparse
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from . import gesture_cost as g
from .control_cost import ms, stats
from client import desktop
from client.pacing import TIMINGS


SAMPLE = "调整🙂文档\n确认\tA"
EVENTS = (*g.GESTURES, "drag_stop", "drag_takeover", "shortcut", "text")


class Keys(desktop.Hands):
    """Collect the batches, including surrogate-pair boundaries and key releases."""
    def __init__(self, timing):
        super().__init__(g.Cursor())
        self.timing = timing
        self.events = []

    def _send(self, *batch):
        if any(event.kind != 1 for event in batch):
            raise AssertionError("unexpected pointer event")
        self.events.append([(e.body.key.vk,e.body.key.scan,e.body.key.flags) for e in batch])


def keyboard(mode, name):
    fake = SimpleNamespace(MapVirtualKeyW=lambda vk, _: vk)
    h = Keys(TIMINGS[mode])
    if name == "shortcut":
        step = ("event","key",["ctrl","enter"],[])
        expected = [[(vk,vk,flag)] for vk,flag in ((17,0),(13,0),(13,2),(17,2))]
    elif name == "text":
        step = ("text",SAMPLE)
        expected = []
        for char in SAMPLE:
            if char in "\n\t":
                vk = 13 if char == "\n" else 9
                expected.extend([[(vk,vk,0)],[(vk,vk,2)]])
            else:
                units = char.encode("utf-16-le")
                scans = [int.from_bytes(units[i:i+2], "little") for i in range(0,len(units),2)]
                expected.append([(0,scan,flag) for scan in scans for flag in (4,6)])
    else:
        raise ValueError("unknown keyboard scenario")
    with patch.object(desktop, "user", fake, create=True):
        start = ms()
        h.perform(step, h.desk.view, h.desk.units)
        elapsed = ms()-start
    if h.events != expected or h.keys or h.buttons:
        raise AssertionError("different keyboard events or missing release")
    return elapsed


def measure(repeat):
    if not 1 <= repeat <= 256:
        raise ValueError("expected 1..256 repetitions")
    raw = {mode:{name:[] for name in EVENTS} for mode in TIMINGS}
    for i in range(repeat):
        for mode in (reversed(TIMINGS) if i%2 else TIMINGS):
            for name in EVENTS:
                if name in ("shortcut", "text"):
                    elapsed = keyboard(mode,name)
                else:
                    key,_,interrupt = name.partition("_")
                    elapsed = g.perform(key,interrupt or None,timing=TIMINGS[mode])
                raw[mode][name].append(elapsed)
    return dict(schema="windows-action-speed-v1", repeat=repeat,
                synthetic=True, exact_events=True, units="ms",
                samples={m:{k:stats(v) for k,v in rows.items()} for m,rows in raw.items()})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--repeat", type=int, default=32)
    args = p.parse_args()
    if args.out.exists():
        p.error("choose a new output file")
    data = measure(args.repeat)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    with args.out.open("x",encoding="utf8", newline="\n") as f:
        json.dump(data,f,indent=2,allow_nan=False)
        f.write("\n")
    print(json.dumps(data))
