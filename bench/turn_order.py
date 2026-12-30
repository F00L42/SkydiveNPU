"""Reproduce late replies at the FlashCUA turn boundary, without devices.

Run in a fresh Python process. The actual server and client exchange wire
messages in memory. A CPU fixture supplies incremental outputs, a completed
speech event and synthetic frames. No voice capture, ASR or model is involved.
"""
import argparse
import asyncio
from collections import Counter
from contextlib import contextmanager
import itertools
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from bench.offline_compare import BASE, ROOT, sources


EDGES = ("prefill", "partial", "complete", "final", "reported")
DELIVERY = ("normal", "duplicate", "coalesced", "log-first")
ENDINGS = ("done", "answer", "fail")
TRACKS = ("legacy", "team")
VERSIONS = {"old": "both", "old-client": "client", "old-server": "server", "new": None}


def cases():
    return itertools.product(TRACKS, ENDINGS, EDGES, DELIVERY, (1, 2))


@contextmanager
def source_tree(root, baseline):
    if not baseline:
        yield
        return
    prev = root/"previous"
    packages = ("client", "server") if baseline == "both" else (baseline,)
    sources(prev, packages)
    for rel in ("live/session.py", "live/wire.py", "live/ril.py", "live/prompt.txt",
                "ril/frame_codec.py"):
        file = Path("upstream/FlashCUA")/rel
        (prev/file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT/file, prev/file)
    with patch.object(sys, "path", [str(prev), *sys.path]):
        yield


def engine_modules():
    # Same API surface as tests.test_server_model. The modules belong only
    # to the standalone CLI, never the product or its subprocesses.
    samples = ModuleType("vllm.sampling_params")
    samples.RequestOutputKind = SimpleNamespace(DELTA="delta")
    samples.SamplingParams = SimpleNamespace
    return {"vllm.sampling_params": samples, "torch": ModuleType("torch")}


async def trial(model, folder, track, status, edge, delivery, count):
    from client.session import Session
    from server.frames import now, wire, Decoder
    from server.scheduler import Desktop, Scheduler, PROTOCOL
    from tests.test_client import Screen, Link, FakeHands
    from tests.test_server_model import Engine

    class Channel:
        sent = 0
        held = None

        def rtt(self):
            return 7.

        def send(self, kind, data):
            if kind == wire.TOKENS:
                number, _, final, _ = wire.parse_tokens(data)[-1]
                if number == 1:
                    self.sent += 1
                    # First emit a fragment, then a closed RIL program,
                    # then its final bit. Only newer state packets matter.
                    if delivery == "log-first":
                        self.held = data
                    elif delivery != "coalesced" or final:
                        deliver(kind, data)
                        if delivery == "duplicate":
                            deliver(kind, data)
                    interrupt("final" if final else "partial" if self.sent == 1 else "complete")
                    return
            deliver(kind, data)
            if kind == wire.LOG:
                message = json.loads(data)
                if "turn" in message:
                    seen.extend(pair[1] for pair in message["turn"]["heard"])
                    if message["turn"]["n"] == 1:
                        interrupt("reported")
                        if self.held:
                            deliver(wire.TOKENS, self.held)

    def deliver(kind, data):
        client._message((kind, data, now()))

    def interrupt(when):
        if edge != when or stamps:
            return
        for i in range(count):
            end = now() - (count-1-i)
            stamps.append(end)
            (desk or server).heard(dict(sentence=f"correction {i}", last=end-200, end=end))

    def observe(event, **fields):
        if event == "result":
            if fields["text"] == "new":
                observed["new"] += 1
            else:
                observed["late_old" if stamps else "early_old"] += 1
        if event == "step" and fields["name"] == "click":
            observed["click"] += 1
            client.desk.pixels[18:35, 15:35] = 255
        if event in ("heard", "reject", "stopped", "guarded"):
            observed[event] += 1

    def record(kind, **fields):
        if kind in ("model_acquire", "model_release", "terminal_reobserve"):
            observed[kind] += 1

    def pump():
        while client.link.rows:
            kind, data = client.link.rows.pop(0)
            if kind == wire.FRAME:
                server.frame(decoder.parse(now(), data))
            elif kind == wire.SAY:
                server._say(now(), *wire.parse_say(data))
            elif kind == wire.CTRL:
                d = json.loads(data)
                if "say" in d:
                    desk.say(now(), d["stamp"], d["say"], d["min_frame"])
                else:
                    observed["did"] += int("did" in d)
                    observed["stop"] += int("stop" in d)
                    server._control(now(), d)
            else:
                raise ValueError("unexpected client packet")

    class Script(Engine):
        async def generate(self, *args, **kwargs):
            async for piece in super().generate(*args, **kwargs):
                interrupt("prefill")
                yield piece

    stamps, seen = [], []
    observed = Counter()
    client = Session("offline", Screen(), notify=observe)
    client.hands, client.link = FakeHands(), Link()
    server_link = Channel()
    if track == "team":
        deliver(wire.LOG, wire.ctrl(admission=PROTOCOL, epoch=0, session="lab"))
    engine = Script()
    engine.outputs = [[status+'!"o', 'ld"»'], ['click!20,25»'], ['done!"new"»']]
    server = model.Session(engine, server_link, record, model.options(folder))
    desk = Desktop(server, Scheduler(1)) if track == "team" else None
    decoder = Decoder(server_link, record)
    client.units = server.units
    server._control(now(), dict(after_action=True, settle_ms=0))
    client.say("first")
    client._commands()

    for _ in range(4):
        if not client._capture():
            raise RuntimeError("missing synthetic frame")
        pump()
        if not server.active or not engine.outputs:
            break
        if desk:
            t = now()
            if not desk.scheduler.ready(desk, desk._ready(t), t):
                break
            desk.job = asyncio.create_task(desk.scheduler.generate(desk))
            await desk.job
            desk.job = None
        else:
            frame = server.latest
            ready, chosen = server._select_turn(frame, now(), server.fresh(frame))
            if not ready or chosen is not frame:
                break
            await server.turn(chosen)
        pump()
    complete = (not server.active and not client.active and not client.acts
                and client.acted == server.n and server.latest.acted == server.n)
    matched = len(stamps) == count and all(seen.count(t) == 1 for t in stamps)
    settled = not desk or (not desk.scheduler.running and not desk.scheduler.pending
                           and observed["model_acquire"] == observed["model_release"])
    ok = (matched and settled and complete and observed["heard"] == count and observed["new"] == 1
          and observed["click"] == 1 and not any(observed[k] for k in
          ("stopped", "stop", "guarded", "late_old")))
    return dict(track=track, ending=status, edge=edge, delivery=delivery, utterances=count,
                counts=dict(observed), complete=complete, matched=matched, settled=settled, ok=ok)


async def run(model, folder):
    rows = [await trial(model, folder, *case) for case in cases()]
    return dict(total=len(rows), passed=sum(r["ok"] for r in rows),
                late_old=sum(r["counts"].get("late_old", 0) for r in rows),
                clicked_once=sum(r["counts"].get("click") == 1 for r in rows),
                new_once=sum(r["counts"].get("new") == 1 for r in rows),
                matched=sum(r["matched"] for r in rows),
                settled=sum(r["settled"] for r in rows),
                stops=sum(r["counts"].get("stop", 0) for r in rows),
                rows=rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--baseline", nargs="?", const="both", choices=("client", "server", "both"),
                   help="load selected packages at the pinned comparison revision")
    args = p.parse_args()
    if args.out.exists():
        p.error("use a new evidence file")
    with tempfile.TemporaryDirectory() as temp, source_tree(Path(temp), args.baseline), \
            patch.dict(sys.modules, engine_modules()):
        # Pin package search paths before either revision inserts its own
        # upstream wire modules ahead of the other application's packages.
        import client
        import server
        from client import session
        from server import model
        for side, module in (("client", session), ("server", model)):
            is_baseline = Path(module.__file__).resolve().is_relative_to(Path(temp).resolve())
            if is_baseline != (args.baseline in (side, "both")):
                raise RuntimeError(f"unexpected {side} revision")
        result = asyncio.run(run(model, Path(temp)))
    result.update(schema="windows-reply-order-v1",
                  client=BASE if args.baseline in ("client", "both") else "working",
                  server=BASE if args.baseline in ("server", "both") else "working",
                  source="synthetic frames, scripted tokens and speech events, in-memory wire")
    args.out.parent.mkdir(exist_ok=True, parents=True)
    with args.out.open("x", encoding="utf8") as f:
        json.dump(result, f, ensure_ascii=False, allow_nan=False)
        f.write("\n")
    print(json.dumps({k:v for k,v in result.items() if k != "rows"}))
    if not args.baseline and result["passed"] != result["total"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
