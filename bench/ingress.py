"""Pulse real FRAME/stop processing together, without network, models or a desktop.

This file can also run against an older checkout with receive(s, ears).
The input links are in-memory queues. An arrival burst is repeated only
after all pictures and the separate control peer's retired ACK are received.
"""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
import contextlib
import inspect
import json
import math
import os
from pathlib import Path
import platform
import queue
from statistics import fmean
import struct
import time
import zlib

import numpy as np

from server.connection import Ears, receive
from server.frames import now, wire
from server.replay import Replay
from server.scheduler import Desktop, Scheduler


def stats(values):
    a = sorted(values)
    return dict(n=len(a), mean=round(fmean(a), 3), p50=round(a[(len(a)-1)//2], 3),
                p95=round(a[math.ceil(.95 * len(a))-1], 3), max=round(a[-1], 3))


class Link:
    def __init__(self):
        self.rx = queue.Queue()
        self.retired = asyncio.Queue()

    def recv(self, ms):
        try:
            return self.rx.get(timeout=ms / 1000)
        except queue.Empty:
            return None

    def send(self, kind, b):
        assert kind == wire.LOG
        msg = json.loads(b)
        if "retired" in msg:
            self.retired.put_nowait((msg["retired"], now()))
        if "resync" in msg or "error" in msg:
            raise AssertionError("a valid burst was refused")


class Observer(Replay):
    def __init__(self, link):
        super().__init__(link, lambda *_a, **_k: None, [])
        self.received = asyncio.Queue()

    def frame(self, f):
        super().frame(f)
        self.received.put_nowait((f.n, now()))


def packets(w, h, seed=1229):
    # A full reset, a 1/8-screen tile refresh, and an unchanged picture.
    rng = np.random.default_rng(seed)
    whole = wire.whole(rng.bytes(w*h*3))
    cells = w*h // 1024
    count = cells // 8
    mask = bytes([1]) * count + bytes((cells + 7) // 8 - count)
    patch = (struct.pack("<4sHHI", b"RTD1", 32, 1, count) + mask
             + zlib.compress(rng.bytes(count * 3072), 1))
    return whole, patch


async def experiment(clients, profile, repeat, interval_ms, *, width=1280, height=736):
    loop = asyncio.get_running_loop()
    pool = Scheduler(min(clients, 4))
    dedicated = "workers" in inspect.signature(receive).parameters
    bodies = [packets(width, height, seed) for seed in (1229, 1230)]
    peers = [Observer(Link()) for _ in range(clients)]
    control = peers[-1].link
    acks, batch, early, frame_cost = [], [], [], []
    tasks = []
    with contextlib.ExitStack() as stack:
        # asyncio on Windows Python 3.12 can fire a 5 ms timer early by one
        # GetTickCount64 quantum. Use perf_counter and a separate timing thread.
        ticker = stack.enter_context(ThreadPoolExecutor(max_workers=1, thread_name_prefix="tick"))

        async def wait_until(target):
            await loop.run_in_executor(ticker, lambda: time.sleep(max(0, (target - now()) / 1000)))
            return now()

        kwargs = {}
        if dedicated:
            kwargs["workers"] = stack.enter_context(ThreadPoolExecutor(
                max_workers=clients, thread_name_prefix="live-rx"))
        for peer in peers:
            ears = Ears(Path("unused"), peer, Desktop(peer, pool))
            tasks.append(asyncio.create_task(receive(peer, ears, **kwargs)))
        warmup = 4
        packets_sent = 0
        try:
            await asyncio.sleep(.05)
            for n in range(repeat + warmup):
                key, patch = bodies[n % 2]
                data = (key if not n or profile == "burst" else
                        patch if profile == "tiles" else b"")
                packet = wire.frame(n, n, wire.NONE if data is key else n-1,
                                    width, height, 0, data)
                ctrl = wire.ctrl(stop=True, audio_until=n)
                start = now()
                for peer in peers[:-1]:
                    peer.link.rx.put((wire.FRAME, packet))
                control.rx.put((wire.CTRL, ctrl))
                async with asyncio.timeout(5):
                    timer_at = await wait_until(start + 5)
                    epoch, retired_at = await control.retired.get()
                    received = [await peer.received.get() for peer in peers[:-1]]
                if epoch != n+1 or any(num != n for num, _ in received):
                    raise AssertionError("out of order frame or retired ACK")
                if n >= warmup:
                    packets_sent += len(received)
                    acks.append(retired_at - start)
                    batch.append(max(at for _, at in received) - start)
                    early.append(max(0., timer_at - start - 5))
                    frame_cost.extend(at - start for _, at in received)
                if now() < start + interval_ms:
                    await wait_until(start + interval_ms)
        finally:
            for job in tasks:
                job.cancel()
            for job in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await job
    return dict(clients=clients, profile=profile, dedicated=dedicated, frames=packets_sent,
                body_bytes=[len(item[0 if profile == "burst" else 1]) if profile != "empty"
                            else 0 for item in bodies],
                retired_ms=stats(acks), burst_complete_ms=stats(batch),
                timer_late_ms=stats(early), frame_available_ms=stats(frame_cost))


async def suite(a):
    loop = asyncio.get_running_loop()
    loop.set_default_executor(ThreadPoolExecutor(max_workers=a.default_workers))
    result = dict(python=platform.python_version(), platform=platform.system(),
                  logical_cpus=os.cpu_count(), numpy=np.__version__,
                  default_workers=a.default_workers, source="memory queues",
                  interval_ms=a.interval_ms, repeat=a.repeat, size=[1280, 736],
                  seeds=[1229, 1230], scenarios=[])
    for n in a.clients:
        for profile in a.profiles:
            row = await experiment(n, profile, a.repeat, a.interval_ms)
            print(n, profile, "retire p95", row["retired_ms"]["p95"],
                  "all frames p95", row["burst_complete_ms"]["p95"],
                  "timer delay p95", row["timer_late_ms"]["p95"], flush=True)
            result["scenarios"].append(row)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--clients", nargs="+", type=int, default=[4, 8, 16])
    p.add_argument("--profiles", nargs="+", choices=["empty", "tiles", "burst"],
                   default=["empty", "tiles", "burst"])
    p.add_argument("--default-workers", type=int, default=8)
    p.add_argument("--repeat", type=int, default=50)
    p.add_argument("--interval-ms", type=int, default=100)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    if (not all(2 <= n <= 16 for n in a.clients) or a.repeat < 1
            or a.default_workers < 1 or a.interval_ms < 0):
        p.error("expected 2..16 clients, positive counts and a nonnegative interval")
    result = asyncio.run(suite(a))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
