"""Time Session.play interruptions during a synthetic stall or real pixel work.

Only a synthetic surface, virtual input and in-memory link. In particular the
grabber cannot load any platform capture API. Measure an active frame, not idle.
"""
import argparse
from contextlib import ExitStack
from functools import lru_cache
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

from bench.control_cost import Fixture, ms, stats
from client import session, pixels
from client.desktop import View

STALL_MS = 160
PRESSURE = ("resize", "compress")
EVENTS = ("stop", "pause", "takeover")
CASES = tuple(f"{phase}-{event}" for phase in ("capture", "encode") for event in EVENTS)
WORK = tuple(f"{phase}-{event}" for phase in PRESSURE for event in EVENTS)


@lru_cache(maxsize=1)
def noise():
    size = 3840, 2160
    raw = np.random.default_rng(2904).bytes(4*size[0]*size[1])
    return SimpleNamespace(raw=raw, size=size)


class Surface(Fixture):
    def __init__(self, phase, threaded):
        super().__init__()
        self.phase = phase
        self.ready, self.release = threading.Event(), threading.Event()
        self.snapshot = SimpleNamespace(raw=bytearray(128*96*4), size=self.size)
        if phase in PRESSURE:
            self.snapshot = noise()
            self.view = View((0, 0, *self.snapshot.size), (1280, 736), self.hwnd)
        self.begin, self.end = None, None
        self.at_stop = None
        self.service = None
        if threaded:
            from client.capture import CaptureWorker
            self.session.video = self.service = CaptureWorker(lambda: self)
        self.session.active = True
        self.session.armed_at = ms()

    def stall(self, phase):
        if self.phase == phase and not self.ready.is_set():
            self.begin = ms()
            self.ready.set()
            if not self.release.wait(4):
                raise TimeoutError("fixture did not release the blocked operation")
            self.end = ms()

    def current(self):
        return self.view

    def send(self, kind, data):
        if kind == session.wire.CTRL and "stop" in json.loads(data) and self.at_stop is None:
            self.at_stop = self.frames
        super().send(kind, data)

    def grab(self, view, cancelled):
        self.stall("capture")
        return self.snapshot

    def capture(self):
        self.stall("capture")
        if self.phase in PRESSURE:
            return pixels.Converter().convert(self.snapshot, self.view), self.view
        return self.pixels, self.view

    def close(self):
        pass

    def observe(self, fn):
        def instrument(*args, **kwargs):
            if self.ready.is_set():
                return fn(*args, **kwargs)
            self.begin = ms()
            self.ready.set()
            try:
                return fn(*args, **kwargs)
            finally:
                self.end = ms()
                self.release.set()
        return instrument


def trial(case, threaded):
    phase, event = case.split("-")
    f = Surface(phase, threaded)
    s = f.session
    loop = threading.Thread(target=s.play, daemon=True)
    encoder = pixels.encode

    def encode(frame, prev):
        f.stall("encode")
        return encoder(frame, prev)

    with ExitStack() as stack:
        stack.enter_context(patch.object(session.escape, "_last_input", float("-inf")))
        if phase == "resize":
            stack.enter_context(patch.object(Image.Image, "resize", f.observe(Image.Image.resize)))
        elif phase == "compress":
            stack.enter_context(patch.object(session.wire, "whole", f.observe(session.wire.whole)))
        else:
            stack.enter_context(patch.object(session, "encode", encode))
            stack.enter_context(patch.object(pixels, "encode", encode))
        timer = None
        loop.start()
        try:
            if not f.ready.wait(3):
                raise TimeoutError("could not block frame path")
            if phase not in PRESSURE:
                timer = threading.Timer(STALL_MS/1000, f.release.set)
                timer.start()
            start = ms()
            if event == "pause":
                s.suspend()
            elif event == "stop":
                s.stop()
            else:
                if hasattr(s, "input_changed"):
                    session.escape._mark_input(s.input_changed)
                else:
                    session.escape._mark_input()
            released = f.event("drop", start)
            sent = f.event("stop", start)
            s.close()
            if not f.release.wait(2):
                raise TimeoutError("frame did not finish")
        finally:
            f.release.set()
            if timer:
                timer.join()
            s.close()
            loop.join(2)
            if f.service:
                f.service.close()
        if (loop.is_alive() or f.end is None or f.at_stop is None
                or f.service and f.service.thread.is_alive()):
            raise RuntimeError("unfinished session or frame")
        # Compare the sender timestamp, not the later observation in this
        # thread. Identify any trial where scheduling missed the real work.
        return released, sent, start + sent < f.end, f.end-f.begin, f.at_stop, start < f.end


def summary(trials):
    drop, stop, early, stall, frames, hit = zip(*trials, strict=True)
    return dict(drop_ms=stats(drop), stop_ms=stats(stop), held_ms=stats(stall),
                responded_while_blocked=sum(early), published_before_stop=sum(frames),
                interrupted_during_operation=sum(hit))


def measure(repeat, threaded, *, pressure=False):
    results = {key: summary(trial(key, threaded) for _ in range(repeat))
               for key in (WORK if pressure else CASES)}
    return dict(mode="synthetic active frame, virtual release, memory link", threaded=threaded,
                repeat=repeat, stall_ms=None if pressure else STALL_MS, results=results)


def paired(repeat):
    from bench import frame_delivery

    results = dict(inline={}, worker={})
    for key in CASES + WORK:
        samples = [[], []]
        for i in range(repeat):
            for thread in (bool(i % 2), not i % 2):
                samples[thread].append(trial(key, thread))
        for measurements, dest in zip(samples, results.values(), strict=True):
            dest[key] = summary(measurements)
        print(key, "inline / worker P95",
              *(r[key]["stop_ms"]["p95"] for r in results.values()), flush=True)
    noise.cache_clear()
    return dict(mode="same build with and without capture worker, synthetic data, memory link",
                repeat=repeat, stall_ms=STALL_MS, **results, delivery=frame_delivery.measure(5))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=24)
    parser.add_argument("--threaded", action="store_true")
    parser.add_argument("--pressure", action="store_true",
                        help="use actual Pillow 4K resize and KEY1 zlib work with no artificial stall")
    parser.add_argument("--paired", action="store_true",
                        help="run both paths, both loads, and compare every delivered frame")
    args = parser.parse_args()
    if args.repeat < 1 or args.out.exists():
        parser.error("expected fresh output and positive repeat count")
    if args.paired and (args.threaded or args.pressure):
        parser.error("--paired selects all loads and variants")
    results = paired(args.repeat) if args.paired else measure(args.repeat, args.threaded, pressure=args.pressure)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
        f.write("\n")
    print(json.dumps(results))
