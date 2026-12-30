"""Measure the additional Windows worker handoff on the optimized pixel path.

Use actual Session._capture and guard bookkeeping with paired in-memory shots.
Only compare identical payloads and receipts. No GDI, window input or network.
"""
import argparse
import json
from pathlib import Path
import statistics
from time import perf_counter_ns

from mss.screenshot import ScreenShot
import numpy as np

from bench import pixel_cost
from client.capture import CaptureWorker
from client.desktop import View
from client.pixels import Converter
from client.session import Session, wire


class Source:
    def grab(self, view, cancelled):
        return self.snapshot

    def close(self):
        pass


class Desktop:
    hwnd = None

    def __init__(self, threaded):
        self.surface = Source()
        self.video = CaptureWorker(lambda s=self.surface: s) if threaded else None
        self.converter = Converter()
        self.session = Session("", self)
        self.session.link = self.session.hands = self
        self.session.request_fifo = True
        self.view = self.packet = None

    def current(self):
        return self.view

    def pointer(self):
        return self.view.box[2]//2, self.view.box[3]-1

    def capture(self):
        return self.converter.convert(self.surface.snapshot, self.view), self.view

    def waiting(self):
        return False

    def drop(self):
        pass

    def send(self, kind, data):
        if kind != wire.FRAME or self.packet is not None:
            raise AssertionError("unexpected packet")
        self.packet = data

    def sample(self, n, shot, view):
        self.surface.snapshot, self.view, self.packet = shot, view, None
        self.session.acted = n
        start = perf_counter_ns()
        sent = self.session._capture()
        elapsed = perf_counter_ns() - start
        if not sent or self.packet is None or self.session.n != n+1:
            raise AssertionError("missing frame")
        index, stamp, base, w, h, acted, x, y, payload = wire.parse_frame(self.packet)
        if ((index, base, (w, h), acted, (x, y)) != (n, n-1 if n else wire.NONE, view.size, n,
                                                    view.pointer(self.pointer()))
                or self.session.frames[n] != (stamp, view)):
            raise AssertionError("frame receipt or timestamp mismatch")
        return elapsed, payload

    def close(self):
        if self.video:
            self.video.close()
            if self.video.thread and self.video.thread.is_alive():
                raise RuntimeError("worker did not exit")


def measure(repeat):
    rows = []
    for group, names in (("1280x736", ["ep0", "ep1", "ep2"]),
                         ("idle-4k", ["idle-4k"]), ("caret-4k", ["caret-4k"])):
        serial, worker, cold_a, cold_b, checked = [], [], [], [], 0
        for i in range(repeat):
            for name in names:
                a, b = Desktop(False), Desktop(True)
                try:
                    for n, image in enumerate(pixel_cost.samples(name)):
                        view = View((0, 0, *image.size), (1280, 736), 1)
                        shot = ScreenShot.from_size(bytearray(image.tobytes("raw", "BGRX")), *image.size)
                        first, second = (a, b) if (n+i)%2 == 0 else (b, a)
                        results = {d: d.sample(n, shot, view) for d in (first, second)}
                        if (results[a][1] != results[b][1]
                                or not np.array_equal(a.session.previous, b.session.previous)
                                or not np.array_equal(a.session.guard.samples[n], b.session.guard.samples[n])):
                            raise AssertionError(f"frame content mismatch {name}/{n}")
                        if not n:
                            cold_a.append(results[a][0])
                            cold_b.append(results[b][0])
                        else:
                            serial.append(results[a][0])
                            worker.append(results[b][0])
                        checked += 1
                finally:
                    a.close()
                    b.close()
        def stats(before, after):
            paired = [r-l for l, r in zip(before, after, strict=True)]
            return dict(n=len(paired), serial=pixel_cost.summarize(before), worker=pixel_cost.summarize(after),
                        median_paired_ms=round(statistics.median(paired)/1e6, 4))
        rows.append(dict(group=group, checked=checked, cold=stats(cold_a, cold_b), steady=stats(serial, worker)))
        print(json.dumps(rows[-1]), flush=True)
    return dict(mode="paired Session._capture synthetic grab, no GDI, network or inference",
                repeat=repeat, units="ms", exact_payload_rgb_guard_receipts=True, rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.repeat < 1 or args.out.exists():
        parser.error("provide positive repetitions and fresh output")
    data = measure(args.repeat)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
