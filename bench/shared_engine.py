"""Exercise the server Session and Scheduler together with one synthetic engine.

The engine checks the assembled prompt, then yields a scripted token stream.
No hardware backend, native tokenizer, transport, ASR or Windows desktop.
"""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from .legacy_matrix import require
from .turn_order import engine_modules

SEATS = 8
LIMIT = 4
SHAPE = (1280, 736)
SMALL = (448, 256)


def verify_images(prompt, session, rgb, previous, prior_full):
    pictures = prompt["multi_modal_data"]["image"]
    names = prompt["multi_modal_uuids"]["image"]
    require(len(pictures) == len(names) == (2 if previous else 1), "wrong screenshot count")
    for picture, name in zip(pictures, names, strict=True):
        require(name.startswith(session.name+"-"), "foreign image id")
        w, h = picture.size
        expected = rgb if picture is pictures[-1] else previous
        for point in ((0, 0), (w//2, h//2), (w-1, h-1)):
            require(picture.getpixel(point) == expected, "wrong desktop or frame")
    require(pictures[-1].size == SHAPE and names[-1] == session.latest.ident, "wrong current image")
    if previous:
        require(pictures[0].size == (SHAPE if prior_full else SMALL), "wrong history image size")


def check_text(ids, owner, markers, needed):
    require(set(ids).intersection(markers) == {owner}, "missing or foreign text marker")
    require(all(ids.count(marker) == 1 for marker in needed), "missing or duplicate instruction")


def history_trimmed(seat):
    """A two-shot budget is an upper bound. Only a witnessed collapse can omit the prior image."""
    s = seat.session
    if not seat.history or s.ctx.cut < len(s.ctx.turns):
        return False
    require(s.ctx.cut == len(s.ctx.turns) and seat.pressure == s.n,
            "unexplained loss of the previous frame")
    return True


def buffers(ctx):
    """Count unique raw RGB buffers held by turn objects, including switch copies."""
    originals, small = set(), set()
    for turn in ctx.turns:
        for frame in (turn.frame, turn.small):
            if frame is not None and frame.raw is not None:
                shape = (frame.w, frame.h)
                require(shape in (SHAPE, SMALL), "unrecognized image size")
                (originals if shape == SHAPE else small).add(id(frame.raw))
    return len(originals), len(small)


class Seat:
    """The synthetic peer drives speech endpoints, text and action receipts."""
    def __init__(self, slot, engine, pool, model, options, counts):
        from server.scheduler import Desktop
        self.slot, self.counts = slot, counts
        self.key = chr(0xe300+slot)
        self.private = "hidden-part-"+self.key
        self.session = s = model.Session(engine, self, self.record, dict(options))
        s.name = f"live{slot:032x}"
        self.pressure = None
        choose_cut = s._cut

        def observe_cut():
            if s.ctx.length() > s.full:
                self.pressure = s.n
            return choose_cut()

        s._cut = observe_cut
        self.desk = Desktop(s, pool)
        self.history = self.rgb = None
        self.clock = 100
        self.frame = 0
        self.prior_full = False
        self.final = []
        self.said = []
        self.previous_markers = set()
        self.early = self.late = False

    def record(self, name, **fields):
        if name in ("model_acquire", "model_release", "model_enter", "request", "action"):
            self.counts[name] += 1
        if name == "action":
            self.counts["redo"] += fields["redo"]
        require(self.key not in repr(fields), "private instruction in metrics")

    def rtt(self):
        return 5

    def send(self, kind, data):
        from server.frames import wire
        if kind == wire.TOKENS:
            n, f, final, text = wire.parse_tokens(data)[-1]
            require(self.private not in text and self.key not in text, "private prefix was displayed")
            if self.late and len(text) > 1 and not final:
                self.late = False
                self.instruct("再点一次", "terminal")
            if final:
                self.final.append((n, f, text))
        elif kind == wire.LOG:
            message = json.loads(data)
            if "retired" in message:
                require(message["through_action"] == self.session.n, "wrong retirement boundary")
                self.counts["retired"] += 1
            turn = message.get("turn")
            if turn:
                require(not any(turn.get(k) for k in ("text", "stamp", "thought", "say")),
                        "unsuppressed turn text")
                self.counts["turn_logs"] += 1

    def instruct(self, message, stage):
        from server.frames import now
        code = {"original": 0, "prefill": 1, "queued": 1, "terminal": 2}[stage]
        text = self.key + chr(0xe500+self.index*3+code) + message
        self.said.append(text)
        self.clock += 10
        if (self.slot + self.index + (stage in ("terminal", "queued"))) % 2:
            self.desk.heard(dict(sentence=text, last=self.clock-1, end=self.clock))
            self.counts["voice"] += 1
        else:
            self.desk.say(now(), self.clock, text, self.frame+1)
            self.counts["text"] += 1
        self.counts[stage] += 1

    def picture(self, *, before_receipt=False):
        from server.frames import Picture, now
        self.frame += 1
        w, h = SHAPE
        stamp = self.clock-1 if before_receipt else self.clock+1
        self.clock += 2
        self.rgb = (24+24*self.slot, self.frame % 255, 40+self.index)
        pixel = bytes(self.rgb)
        self.session.frame(Picture(self.frame, stamp, w, h, self.session.n, now(), (1, 1),
                                   pixel*(w*h), self.frame))

    def ready(self, expected):
        from server.frames import now
        d = self.desk
        t = now()
        require(d._ready(t) == expected, "incorrect frame fence")
        d.scheduler.ready(d, expected, t)

    def correct(self):
        d = self.desk
        order = (d.seq, d.entered)
        self.instruct("改到四点", "queued")
        self.ready(False)
        self.picture()
        self.ready(True)
        require(order == (d.seq, d.entered), "queue deadline changed")

    def prepare(self, index, phase, position):
        self.index, self.phase = index, phase
        self.early = phase == 0 and position < LIMIT
        self.late = phase == 0
        if phase == 0:
            self.instruct("移动到三点", "original")
            verb = ("done", "answer", "fail")[(self.slot+index) % 3]
            self.program = f'«{verb}!"first"»'
        elif phase == 1:
            self.program = "«click!57,34»" if (self.slot+index) % 2 else "«key!alt,tab»"
        else:
            self.program = '«done!"next"»'
            self.picture(before_receipt=True)
            self.ready(False)
            self.counts["early_frame_rejected"] += 1
        self.picture()
        self.ready(True)

    def finish(self):
        from server.frames import now
        s = self.session
        require(not (self.early or self.late) and s.active == (self.phase != 2), "wrong task state")
        require(self.final == [(s.n, self.frame, self.program)], "wrong final program")
        self.final.clear()
        spoken = self.said[:2] if self.phase == 0 else self.said
        require(len(spoken) == (2, 1, 0)[self.phase] and s.ctx.turns[-1].say == " ".join(spoken),
                "lost or duplicated correction")
        del self.said[:len(spoken)]
        require(s.said == self.said and not s.stopped, "pending instruction changed")
        self.clock += 10
        s._control(now(), dict(did=s.n, done=self.clock))
        self.prior_full = self.program == "«key!alt,tab»"
        self.history = self.rgb
        self.counts["completed"] += int(self.phase == 2)
        full, thumbnails = buffers(s.ctx)
        self.counts["live_originals"] = max(self.counts["live_originals"], full)
        self.counts["live_small"] = max(self.counts["live_small"], thumbnails)
        self.counts["history_rows"] = max(self.counts["history_rows"], len(s.ctx.turns))

    async def retire(self):
        """Explicit stop between independent tasks. No simulated stop inside a task."""
        s = self.session
        require(not (s.active or self.desk.job or self.said), "unfinished task")
        self.desk.stop()
        await self.desk.retire()
        require(not (s.ctx.turns or s.ctx.words_cache or s.acts or s.done_at or s.errors),
                "retained completed task after explicit stop")
        self.history = self.pressure = None
        self.prior_full = False
        self.previous_markers = {s.engine.tok.encode(chr(0xe500+i))[0] for i in range(3*(self.index+1))}


def shared_engine(counts):
    from tests.test_server_model import Engine

    class Checked(Engine):
        async def process_for_engine_async(self, p, t, *, skip_mm_cache=False):
            require(skip_mm_cache, "cancellable prompt entered shared preprocessing cache")
            result = await super().process_for_engine_async(p, t, skip_mm_cache=skip_mm_cache)
            self.inputs.clear()
            return result

        async def generate(self, p, sp, request_id):
            seat = self.owners[request_id.rsplit("-", 1)[0]]
            s = seat.session
            require(p["skip_mm_cache"] and s.desktop in s.desktop.scheduler.running,
                    "request issued without a model slot")
            trimmed = history_trimmed(seat)
            verify_images(p, s, seat.rgb, None if trimmed else seat.history, seat.prior_full)
            markers = [self.tok.encode(x.key)[0] for x in self.owners.values()]
            needed = [self.tok.encode(text[1])[0] for text in seat.said]
            check_text(p["prompt_token_ids"], self.tok.encode(seat.key)[0], markers, needed)
            require(seat.previous_markers.isdisjoint(p["prompt_token_ids"]),
                    "input from a retired task reached the renderer")
            counts["checked_prompts"] += 1
            if seat.history:
                key = "full" if seat.prior_full else "small"
                counts[key + ("_trimmed" if trimmed else "_history")] += 1
                if trimmed and not counts["first_trim"]:
                    counts["first_trim"] = s.n + 1
            self.active.add(request_id)
            counts["peak"] = max(counts["peak"], len(self.active))
            require(len(self.active) <= LIMIT, "engine over capacity")
            try:
                await self.gate.wait()
                if seat.early:
                    seat.early = False
                    seat.instruct("改到四点", "prefill")
                ril = seat.program[1:-1]
                parts = [] if s.ctx.effort == "off" else [seat.private, "</thi", "nk>«"]
                parts.extend([ril[:3], ril[3:], "»"])
                for text in parts:
                    await asyncio.sleep(0)
                    delta = SimpleNamespace(text=text, token_ids=[3])
                    yield SimpleNamespace(outputs=[delta], finished=False, num_cached_tokens=0)
            finally:
                self.active.remove(request_id)
                self.closed.append(request_id)

    engine = Checked()
    engine.active = set()
    return engine


async def wave(pool, engine, batch, waiting):
    engine.gate = asyncio.Event()
    jobs = []
    for slot in batch:
        d = slot.desk
        d.job = asyncio.create_task(pool.generate(d))
        jobs.append(d.job)
    try:
        async with asyncio.timeout(5):
            while len(engine.active) != LIMIT:
                for job in jobs:
                    if job.done():
                        job.result()
                        raise RuntimeError("request ended before barrier")
                await asyncio.sleep(.001)
            require(len(pool.running) == LIMIT, "scheduler and engine disagree")
            for seat in waiting:
                seat.correct()
            engine.gate.set()
            await asyncio.gather(*jobs)
        require(not pool.running and not engine.active, "unfinished generator")
        for seat in batch:
            seat.desk.job = None
            seat.finish()
    finally:
        for job in jobs:
            if not job.done():
                job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


def validate(c, cycles, stop_every=0):
    require(type(cycles) is int and 1 <= cycles <= 64, "unexpected cycles")
    require(type(stop_every) is int and 0 <= stop_every <= cycles, "invalid retirement interval")
    stops = (cycles-1)//stop_every if stop_every else 0
    n = SEATS*cycles
    expected = dict(original=n, queued=n//2, prefill=n//2, terminal=n, redo=n//2,
                    text=n*3//2, voice=n*3//2, peak=LIMIT, checked_prompts=7*n//2,
                    request=7*n//2, closed=7*n//2, model_enter=3*n, model_acquire=3*n,
                    model_release=3*n, action=3*n, turn_logs=3*n, completed=n,
                    early_frame_rejected=n, retired=stops*SEATS)
    history = {"full_history", "full_trimmed", "small_history", "small_trimmed", "first_trim"}
    require(set(c) == set(expected) | history | {"history_rows", "live_originals", "live_small"} and
            all(type(x) is int for x in c.values()), "invalid measurements")
    for k, v in expected.items():
        require(c[k] == v, f"{k}: expected {v}, got {c[k]}")
    require(1 <= c["history_rows"] <= 3*(stop_every or cycles) and 1 <= c["live_originals"] <= 2
            and 1 <= c["live_small"] <= 3,
            "unexpected context retention")
    trims = c["full_trimmed"] + c["small_trimmed"]
    require(all(c[k] >= 0 for k in history) and
            c["full_history"] + c["full_trimmed"] == n//2 and
            c["small_history"] + c["small_trimmed"] == 3*n-(1+stops)*(SEATS+LIMIT) and
            (2 <= c["first_trim"] <= 3*cycles if trims else c["first_trim"] == 0),
            "incomplete image accounting")


async def run(model, temp, cycles, effort, stop_every=0):
    from server.scheduler import Scheduler
    counts = Counter(full_trimmed=0, small_trimmed=0, first_trim=0, retired=0)
    engine = shared_engine(counts)
    pool = Scheduler(LIMIT)
    options = model.options(temp, desktop=effort == "low")
    require(options["effort"] == effort and options["shots"] == 2, "incorrect model profile")
    seats = [Seat(slot, engine, pool, model, options, counts) for slot in range(SEATS)]
    engine.owners = {p.session.name: p for p in seats}
    for index in range(cycles):
        if stop_every and index and index % stop_every == 0:
            for seat in seats:
                await seat.retire()
        start = index % len(seats)
        order = seats[start:] + seats[:start]
        for phase in range(3):
            for pos, seat in enumerate(order):
                seat.prepare(index, phase, pos)
            require(list(pool.pending) == [p.desk for p in order], "pending order changed")
            await wave(pool, engine, order[:LIMIT], order[LIMIT:] if not phase else [])
            await wave(pool, engine, order[LIMIT:], [])
            require(not (pool.pending or pool.running or pool.failed), "scheduler did not drain")
        for seat in seats:
            require(not seat.said and seat.session.n == 3*(index+1), "wrong action count")
    counts["closed"] = len(set(engine.closed))
    require(counts["closed"] == len(engine.closed), "reused request id")
    validate(counts, cycles, stop_every)
    return dict(counts)


def main():
    from .windows_offline import source_check
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--kit", type=Path, required=True)
    p.add_argument("--cycles", type=int, choices=range(1, 65), default=64, metavar="1..64")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    hashes = source_check(args.kit)
    args.out.mkdir(parents=True, exist_ok=False)
    cases = {}
    with tempfile.TemporaryDirectory(dir=args.out) as temp, patch.dict(sys.modules, engine_modules()):
        from server import model
        for effort in ("off", "low"):
            for interval in (0, 8):
                if interval >= args.cycles:
                    continue
                key = effort + ("_stop8" if interval else "")
                cases[key] = asyncio.run(run(model, Path(temp), args.cycles, effort, interval))
                print(key, cases[key], flush=True)
    require(source_check(args.kit) == hashes, "package sources changed")
    report = dict(schema="server-overlap-v1", packages=hashes, cycles=args.cycles, sessions=SEATS,
                  limit=LIMIT, shape=SHAPE, thumbnail=SMALL, counts=cases,
                  scope="CPU scripted engine, synthetic frames and speech endpoints, no inference")
    with (args.out/"server-overlap-v1.json").open("x", encoding="utf8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    main()
