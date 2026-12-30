"""Compare the old and current Windows pixel path without touching the desktop.

Replay all three 40-frame workloads from the pinned FlashCUA checkout. Load
PNG files outside the timers. Also cover a stationary high-DPI desktop and a
blinking caret. Require exact original wire bodies and independent decoding.
"""
import argparse
import json
import math
from pathlib import Path
import platform
import statistics
from time import perf_counter_ns

from mss.screenshot import ScreenShot
import numpy as np
from PIL import Image, __version__ as pillow_version

from client.desktop import View
from client.guard import InputGuard
from client.pixels import Converter, encode
from client.reference import FLASH, delta_frame, wire
from server.frames import Decoder, now


WORKLOAD = FLASH / "ril/workload"
SIZES = [(1024, 576), (1280, 736), (1920, 1088)]


def original(snapshot, view):
    image = Image.frombuffer("RGB", snapshot.size, snapshot.bgra, "raw", "BGRX", 0, 1)
    left, top, cw, ch = view.content
    if image.size != (cw, ch):
        image = image.resize((cw, ch), Image.Resampling.BILINEAR)
    if image.size != view.size:
        frame = Image.new("RGB", view.size)
        frame.paste(image, (left, top))
        image = frame
    return np.asarray(image)


def original_encode(cur, prev):
    if prev is None:
        return wire.whole(cur.tobytes())
    _, payload, share = delta_frame(cur, prev, "1", "0")
    return payload if share else b""


class NullLink:
    def send(self, *args):
        pass


class Pipeline:
    def __init__(self, optimized):
        self.fast = optimized
        self.convert = Converter().convert if optimized else original
        self.encode = encode if optimized else original_encode
        self.guard = InputGuard()
        self.previous = None

    def run(self, shot, view, n):
        start = perf_counter_ns()
        rgb = self.convert(shot, view)
        captured = perf_counter_ns()
        data = self.encode(rgb, self.previous)
        encoded = perf_counter_ns()
        self.guard.observe(n, rgb, unchanged=self.fast and not data)
        done = perf_counter_ns()
        reused = rgb is self.previous
        self.previous = rgb
        return data, reused, dict(convert=captured-start, encode=encoded-captured,
                                  observe=done-encoded, total=done-start)


def samples(name):
    if name in ("idle-4k", "caret-4k"):
        image = Image.new("RGB", (3840, 2160), (247, 249, 250))
        for i in range(24):
            if name == "caret-4k":
                image.paste((35, 45, 65) if i%2 else (247, 249, 250), (811, 260, 815, 286))
            yield image
        return
    paths = sorted((WORKLOAD / name).glob("screen-*.png"))
    if len(paths) != 40:
        raise RuntimeError(f"expected 40 pinned screenshots in {name}")
    for path in paths:
        with Image.open(path) as im:
            yield im.convert("RGB")


def summarize(ns):
    values = sorted(v / 1e6 for v in ns)
    p95 = values[math.ceil(.95 * len(values)) - 1]
    return {k: round(v, 4) for k, v in dict(mean=statistics.fmean(values),
            p50=statistics.median(values), p95=p95).items()}


def compare(name, size, repeat, totals):
    stats = []
    for attempt in range(repeat):
        paths = [Pipeline(False), Pipeline(True)]
        decoder = Decoder(NullLink(), lambda *a, **kw: None)
        for i, image in enumerate(samples(name)):
            view = View((0, 0, *image.size), size, 1)
            shot = ScreenShot.from_size(bytearray(image.tobytes("raw", "BGRX")), *image.size)
            results = [None, None]
            for index in ((0, 1) if (i+attempt)%2 == 0 else (1, 0)):
                results[index] = paths[index].run(shot, view, i)
            (original_body, _, baseline), (body, reused, current) = results
            if body != original_body:
                raise AssertionError(f"wire body changed in {name} at {i}")
            packet = wire.frame(i, 10. + i, i-1 if i else wire.NONE, *size, i, body, 500, 500)
            decoded = decoder.parse(now(), packet)
            if (not decoded or decoded.raw != paths[0].previous.tobytes() or decoded.acted != i
                    or decoded.pointer != (500, 500)
                    or not np.array_equal(paths[0].guard.samples[i], paths[1].guard.samples[i])):
                raise AssertionError(f"pixel, guard or receipt mismatch in {name} at {i}")
            stats.append(dict(n=i, size=len(body), reused=reused, baseline=baseline, current=current))

    # The stationary and caret experiments isolate consecutive frames, after
    # a verified key frame. Real recordings always include their first frames.
    measured = [s for s in stats if s["n"] or name.startswith("ep")]
    if name.startswith("ep"):
        totals.setdefault(size, []).extend(measured)
    summary = dict(source=name, size=list(size), repeat=repeat, checked=len(stats),
                   timed=len(measured), empty=sum(not s["size"] for s in measured),
                   reused=sum(s["reused"] for s in measured), bytes=sum(s["size"] for s in stats))
    for path in ("baseline", "current"):
        summary[path] = {field: summarize(s[path][field] for s in measured)
                         for field in ("convert", "encode", "observe", "total")}
    return summary


def sparse_check(cases=1250, seed=20261229):
    """Seeded differential checks across non-integer scales and odd origins."""
    from client.pixels import _patch

    rng = np.random.default_rng(seed)
    checked = partial = 0
    for i in range(cases):
        width, height = map(int, rng.integers(1, 9, 2) * 32)
        scale = float(rng.choice([1, 1.0625, 1.125, 1.25, 1.375, 1.5, 1.875, 2, 2.5,
                                  3, 3.5, 4, 5.5, 1.15, 1.98]))
        w, h = round(width * scale), round(height * scale)
        if i % 3 == 1:
            w = max(1, w + int(rng.integers(-9, 10)))
        elif i % 3 == 2:
            h = max(1, h + int(rng.integers(-9, 10)))
        raw = rng.integers(0, 256, (h, w, 4), dtype=np.uint8)
        view = View((-1280, 0, w, h), (width, height), 1)
        base = original(ScreenShot.from_size(bytearray(raw), w, h), view)
        for j in range(8):
            nxt = raw.copy()
            x, y = int(rng.integers(w)), int(rng.integers(h))
            if j == 0:
                x, y = w-1, h-1
            elif j == 1:
                x, y = 0, 0
            a, b = map(int, rng.integers(1, max(2, min(w, h)//4), 2))
            nxt[y:y+a, x:x+b] ^= int(rng.integers(1, 256))
            patch = _patch(bytearray(nxt), bytearray(raw), base, (w, h), view.content)
            checked += 1
            if patch is not None:
                partial += 1
                expected = original(ScreenShot.from_size(bytearray(nxt), w, h), view)
                if not np.array_equal(patch, expected):
                    raise AssertionError(f"partial resize mismatch: seed={seed} case={i} edit={j}")
    return dict(seed=seed, trials=checked, partial_compared=partial, fallback=checked-partial)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--random-check", action="store_true", help="also try 10,000 random edits")
    args = parser.parse_args()
    if args.repeat < 1 or args.out.exists():
        parser.error("use a positive repeat count and a new file")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    totals = {}
    groups = []
    for name, size in ([(f"ep{i}", size) for size in SIZES for i in range(3)]
                       + [("idle-4k", SIZES[1]), ("caret-4k", SIZES[1])]):
        group = compare(name, size, args.repeat, totals)
        print(name, size, group["checked"], group["baseline"]["total"], group["current"]["total"], flush=True)
        groups.append(group)
    report = dict(units="ms", source="FlashCUA 963db43 ril/workload + synthetic 4K", os=platform.system(),
                  python=platform.python_version(), numpy=np.__version__, pillow=pillow_version,
                  includes=["BGRX to RGB", "resize and padding", "KEY1/RTD1", "input guard thumbnail"],
                  excludes=["GDI grab", "disk", "network", "server", "inference"],
                  exact_payload_pixels_guard_and_receipts=True, groups=groups)
    report["recordings"] = {
        f"{w}x{h}": dict(timed=len(stats), **{
            path: summarize(s[path]["total"] for s in stats) for path in ("baseline", "current")
        }) for (w, h), stats in totals.items()
    }
    if args.random_check:
        report["random_check"] = sparse_check()
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
