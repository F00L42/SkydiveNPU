"""Exercise interruption barriers across real session threads and the TEAM scheduler.

Uses memory queues in place of networking and one tiny virtual board per client.
The barrier model never loads weights. No input hook, microphone or OS desktop.
"""
import argparse
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
from unittest.mock import patch

import numpy as np

from bench.ingress import stats
from bench.team_soak import server_report
from client.desktop import View
from client.session import Session, wire
from server.connection import connected
from server.replay import Replay
from server.scheduler import Scheduler


def check(value, message):
    if not value:
        raise AssertionError(message)


class Pipe:
    def __init__(self):
        self.rx, self.tx = queue.Queue(), None
        self.closed = False

    def send(self, kind, data):
        if self.closed:
            raise ConnectionError("test pipe closed")
        self.tx.put((kind, bytes(data)))

    def recv(self, timeout):
        try:
            packet = self.rx.get(timeout=timeout / 1000)
        except queue.Empty:
            return None
        if packet is None:
            raise ConnectionError("end of test pipe")
        return packet

    def rtt(self):
        return 0.

    def waiting(self):
        return False

    def close(self):
        if not self.closed:
            self.closed = True
            self.rx.put(None)
            self.tx.put(None)


class Observed(Session):
    def _message(self, packet):
        is_late = self.desk.late_packet is not None and self.desk.late_packet is packet[1]
        super()._message(packet)
        if is_late:
            self.desk.events["late_arrival"] += 1


class Desk:
    size = 128, 96
    hwnd = 1

    def __init__(self, number):
        self.number = number
        self.view = View((0, 0, *self.size), self.size, number)
        self.pixels = np.full((96, 128, 3), number, dtype=np.uint8)
        self.client, self.backend = Pipe(), Pipe()
        self.client.tx, self.backend.tx = self.backend.rx, self.client.rx
        self.endpoint = f"127.0.0.1:{9000+number}"
        self.model = None
        self.typed = ""
        self.events = Counter()
        self.writes = 0
        self.late_packet = None

    def bind(self, path):
        self.session = Observed(self.endpoint, self, out=path, notify=self.notify)
        self.session.hands = self
        self.session.expected_admission = "request-fifo-v1"
        self.thread = threading.Thread(target=self.session.run, name=f"virtual-{self.number}", daemon=True)
        self.thread.start()

    def notify(self, kind, **fields):
        self.events[kind] += 1

    def close(self):
        pass

    def drop(self):
        self.events["drop"] += 1

    def capture(self):
        return self.pixels.copy(), self.view

    def pointer(self):
        return 23, 23

    def perform(self, step, view, units):
        if step[0] == "text":
            self.writes += 1
            self.typed += step[1]
            self.pixels[5:15, 5:15] = (self.writes % 255, 192, 46)
        else:
            check(step[:2] == ("event", "done"), "unexpected virtual input")

    def say(self, verb):
        self.session.say(f"{verb} {self.number}")


class Gate(Replay):
    def __init__(self, desk, record, release):
        super().__init__(desk.backend, record, [])
        self.desk, self.release = desk, release
        self.started = self.cleaning = False
        self.late = None
        self.calls = []
        desk.model = self

    def program(self, frame):
        verb, number = self.text.split()
        if verb == "long":
            if self.index < 4:
                return f'«type!"续{self.index}号{number}"»'
        elif not self.index:
            return f'«type!"新{number}"»'
        return '«done!"ok"»'

    async def turn(self, f):
        verb, number = self.text.split()
        check(int(number) == f.raw[0] == self.desk.number, "crossed command and desktop")
        self.calls.append(verb)
        if verb != "hold":
            check(verb in ("long", "new"), "a queued stale command was granted")
            self.delay_ms = 22 if verb == "long" else 7
            return await super().turn(f)

        # Four distinct stages. Delay stream teardown on cancellation so
        # premature reuse of a permit is observable without a timing guess.
        self.started = True
        self.used = f.n
        if self.desk.number > 1:
            self.n += 1
            prefix, final = {
                2: ('«type!"半', False),
                3: ('«typ', False),
                4: ('«type!"已"»', True),
            }[self.desk.number]
            self.link.send(wire.TOKENS, wire.tokens([(self.n, f.n, final, prefix.encode())]))
            # A valid but stale completion, delivered even after the next
            # instruction was accepted. Its old action number must retire.
            stale = '«type!"已"»' if final else '«type!"半旧"»'
            self.late = wire.tokens([(self.n, f.n, True, stale.encode())])
        try:
            await asyncio.Event().wait()
        finally:
            self.cleaning = True
            await self.release.wait()


async def until(desks, test, stage, seconds=10):
    try:
        async with asyncio.timeout(seconds):
            while not test():
                if any(d.events["error"] or d.events["closed"] for d in desks):
                    raise AssertionError(f"session closed during {stage}")
                await asyncio.sleep(.002)
    except TimeoutError:
        raise AssertionError(f"timed out during {stage}") from None


def expected(desk, verb):
    n = desk.number
    if verb == "long":
        return "".join(f"续{i}号{n}" for i in range(4))
    return f"新{n}"


def press(desk):
    desk.before = desk.typed
    if desk.number % 4 in (1, 2):
        desk.session.suspend()
    else:
        desk.session.stop()


def retired(desk):
    return desk.session.epoch >= 1 and desk.session.retiring_until is None


async def exercise(desks, pool, release, expire):
    await until(desks, lambda: all(d.events["ready"] and d.model.latest is not None for d in desks), "ready")
    # Idle links consume no permits. One selected desktop uses two turns.
    one = desks[-1]
    one.say("new")
    await until(desks, lambda: one.events["result"], "one active")
    check(one.typed == expected(one, "new") and sum(len(d.model.calls) for d in desks) == 2, "idle work")
    prefix = {d: d.typed for d in desks}
    holders, waiting = desks[:4], desks[4:]
    for d in holders:
        d.say("hold")
    await until(desks, lambda: len(pool.running) == 4 and all(d.model.started for d in holders)
                and holders[1].typed.endswith("半") and holders[3].typed.endswith("已")
                and holders[2].session.acts, "first token and partial input")
    for d in waiting:
        d.say("obsolete")
    await until(desks, lambda: len(pool.pending) == len(waiting), "waiters")
    order = {d: (d.model.desktop.seq, d.model.desktop.entered) for d in waiting}
    if expire:
        # Use the production 5-second wait. No inherited action may survive.
        await until(desks, lambda: all(retired(d) for d in waiting), "expiry", 9)
        check(all(not d.model.started and d.typed == prefix[d] for d in waiting), "expired command executed")
        cancelled, edited = waiting, []
    else:
        cancelled, edited = waiting[::2], waiting[1::2]
        for d in edited:
            d.say("new")
        await until(desks, lambda: all(d.model.text.startswith("new ") for d in edited), "queued edit")
        check(all(order[d] == (d.model.desktop.seq, d.model.desktop.entered) for d in edited),
              "correction changed the original queue deadline")
        for d in cancelled:
            press(d)
        await until(desks, lambda: all(retired(d) for d in cancelled), "withdrawal")
        check(all(d.typed == prefix[d] for d in cancelled), "waiting side effect")

    for d in holders:
        press(d)
    await until(desks, lambda: all(d.model.cleaning for d in holders), "delayed cleanup")
    for d in holders + cancelled:
        d.say("new")
    await until(desks, lambda: all(d.session.pending for d in holders), "early resume")
    await asyncio.sleep(.05)
    check(len(pool.running) == 4 and all(d.model.desktop in pool.running for d in holders),
          "slot released before stream cleanup")
    check(all(d.typed == d.before for d in holders), "effect during cancellation")
    before = {d: d.typed for d in desks}
    nresults = {d: d.events["result"] for d in desks}
    release.set()
    await until(desks, lambda: all(retired(d) and d.model.text.startswith("new ") for d in holders),
                "resume after retirement")
    for d in holders:
        if d.model.late:
            # A fresh immutable object marks this one delivery, even when
            # the bytes are identical to the original complete action.
            d.late_packet = memoryview(d.model.late).tobytes()
            d.client.rx.put((wire.TOKENS, d.late_packet))
    await until(desks, lambda: all(d.events["result"] == nresults[d] + 1 for d in desks), "resumed results")
    await asyncio.sleep(.5)
    check(all(d.events["late_arrival"] == 1 for d in holders[1:]), "missing late packet")
    check(all(d.typed == before[d] + expected(d, "new") for d in desks), "stale, missing or duplicate text")
    check(all(d.events["drop"] for d in holders + cancelled), "missing input release")

    # Same connections now mix four-step and single-step work.
    before = {d: d.typed for d in desks}
    verbs = {d: "long" if d.number % 2 else "new" for d in desks}
    for d in desks:
        d.say(verbs[d])
    await until(desks, lambda: all(d.events["result"] == nresults[d] + 2 for d in desks), "mixed jobs")
    await until(desks, lambda: not pool.running and not pool.pending, "empty queue")
    check(all(d.typed == before[d] + expected(d, verbs[d]) for d in desks), "crossed long and short jobs")
    return dict(holders=len(holders), withdrawn=0 if expire else len(cancelled),
                corrections=len(edited), expired=len(cancelled) if expire else 0,
                late_packets=3, resumed=len(desks), mixed=len(desks))




def client_timings(folder):
    stages = {kind: [] for kind in ("stop_to_release_ms", "stop_to_ctrl_ms", "stop_to_retired_ms")}
    for path in folder.glob("slot-*/events.jsonl"):
        pending = None
        with path.open(encoding="utf8") as rows:
            for line in rows:
                row = json.loads(line)
                kind = row["kind"]
                if kind == "stop":
                    check(pending is None, "overlapping cancellations")
                    pending = row["requested"]
                    stages["stop_to_release_ms"].append(row["released"] - pending)
                    if "sent" in row:
                        check(pending <= row["released"] <= row["sent"], "invalid release or send time")
                        stages["stop_to_ctrl_ms"].append(row["sent"] - pending)
                if kind == "retired":
                    check(pending is not None, "spurious retirement")
                    stages["stop_to_retired_ms"].append(row["t"] - pending)
                    pending = None
        check(pending is None, "unconfirmed retirement")
    check(len(stages["stop_to_ctrl_ms"]) == len(stages["stop_to_retired_ms"]), "missing stop timestamp")
    return {k: stats(v) for k, v in stages.items()}


async def trial(folder, clients, expire):
    desks = [Desk(i + 1) for i in range(clients)]
    pool = Scheduler(4, 5000)
    release = asyncio.Event()
    pipes = {d.endpoint: d.client for d in desks}

    class MemoryNet:
        def __init__(self, _lib):
            pass

        def connect(self, endpoint):
            return pipes[endpoint]

    def factory(link, record):
        return Gate(next(d for d in desks if d.backend == link), record, release)

    with ExitStack() as stack:
        workers = stack.enter_context(ThreadPoolExecutor(max_workers=clients, thread_name_prefix="barrier-rx"))
        stack.enter_context(patch.object(wire, "Net", MemoryNet))
        stack.enter_context(patch.dict(os.environ, LIVE_KEY="in-memory-only", SKYDIVE_SETTLE_MS="0"))
        jobs = [asyncio.create_task(connected(d.backend, folder, factory, scheduler=pool, workers=workers))
                for d in desks]
        try:
            for d in desks:
                d.bind(folder / f"slot-{d.number}")
            results = await exercise(desks, pool, release, expire)
        finally:
            release.set()
            for d in desks:
                if hasattr(d, "session"):
                    d.session.close()
            await asyncio.gather(*(asyncio.to_thread(d.thread.join, 5) for d in desks if hasattr(d, "thread")))
            for d in desks:
                d.client.close()
            await asyncio.wait_for(asyncio.gather(*jobs), timeout=5)
            check(all(not d.thread.is_alive() for d in desks if hasattr(d, "thread")), "client did not exit")
    audit = server_report(folder / "events.jsonl")
    counts = Counter(audit["events"])
    check(audit["all_disconnected"] and not audit["leaked"] and not audit["lifecycle_errors"]
          and not audit["fifo_violations"] and audit["max_active"] == 4,
          "session or queue invariant")
    check(counts["failed"] == counts["receipt_timeout"] == counts["client_error"] == 0, "service errors")
    check(counts["model_cancel"] == results["withdrawn"] and counts["model_timeout"] == results["expired"],
          "unexpected withdrawal reason")
    check(counts["model_acquire"] == counts["model_release"], "permit imbalance")
    timings = client_timings(folder)
    check(timings["stop_to_retired_ms"]["n"] == results["withdrawn"] + results["expired"] + 4,
          "not all stops were acknowledged")
    return dict(clients=clients, scenario="timeout" if expire else "cancel", **results, **timings,
                acquire=counts["model_acquire"], release=counts["model_release"],
                peak=audit["max_active"], leaks=audit["leaked"], fifo_errors=audit["fifo_violations"],
                max_wait_ms=audit["max_model_wait_ms"])


def run(out, widths, repetitions, expire):
    if out.exists() or repetitions < 1 or not widths or any(w not in (8, 16) for w in widths):
        raise ValueError("Choose a new output, 8/16 clients and positive repetition count")
    results = []
    for n in widths:
        for i in range(repetitions + int(expire)):
            with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
                row = asyncio.run(trial(Path(tmp), n, i == repetitions))
            print(json.dumps(row), flush=True)
            results.append(row)
    report = dict(mode="In-memory queues, virtual Windows boards, scripted barrier model. "
                       "No transport, desktop, devices, speech or NPU.",
                  clients=list(widths), repetitions=repetitions, extra_timeout=expire, trials=results)
    with out.open("x", encoding="utf8") as f:
        json.dump(report, f, indent=2)
        f.write("\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--clients", nargs="+", type=int, choices=(8, 16), default=[8, 16])
    p.add_argument("--repeat", type=int, default=6)
    p.add_argument("--timeout-case", action="store_true", help="also hold the queue until its production timeout")
    args = p.parse_args()
    run(args.out, args.clients, args.repeat, args.timeout_case)


if __name__ == "__main__":
    main()
