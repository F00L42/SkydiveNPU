"""Exercise request FIFO on real FlashCUA session state and scripted engines."""
import argparse
import asyncio
import contextlib
import json
import struct
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from server.connection import connected
from server.frames import now, wire
from server.live import Admission, arguments
from server.replay import Replay
from server.scheduler import Desktop, PROTOCOL, Scheduler
from tests.test_server import Link, pack
from tests.test_server_model import Engine, Link as ModelLink, model, pic


async def until(condition):
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(.001)


@contextlib.asynccontextmanager
async def running(*desks):
    tasks = [asyncio.create_task(d.run()) for d in desks]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task


def replay(pool, events, slot=0):
    def record(kind, **fields):
        events.append(dict(kind=kind, slot=slot, **fields))

    return Desktop(Replay(ModelLink(), record, ["«click!12,16»", "«done!»"]), pool)


def instruct(desk, n=0):
    desk.say(now(), n, "private command", n)
    desk.session.frame(pic(n))


def test_fifo_cli():
    common = ["--run", "test", "--model", "q4"]
    for val in (1, 4, 6, 8, 16):
        args = arguments([*common, "--clients", str(val), "--model-seqs", "1"])
        assert args.clients == val and args.model_seqs == 1 and args.model_wait_ms == 5000
    for extra in (["--clients", "6"], ["--clients", "17", "--model-seqs", "4"],
                  ["--model-seqs", "0"], ["--clients", "2", "--model-seqs", "3"],
                  ["--model-wait-ms", "0"], ["--model-wait-ms", "60001"]):
        with pytest.raises(SystemExit):
            arguments([*common, *extra])


def test_six_desktops_four_permits_and_second_round_joins_tail():
    async def run():
        events, pool = [], Scheduler(4)
        desks = [replay(pool, events, i) for i in range(6)]
        for i, desk in enumerate(desks):
            desk.session.delay_ms = 80
            instruct(desk)
        async with running(*desks):
            await until(lambda: len(pool.running) == 4 and len(pool.pending) == 2)
            assert [d.position for d in desks] == [0, 0, 0, 0, 1, 2]
            # Newer frames replace queued observations. No extra jobs or prompts.
            for d in desks[4:]:
                d.session.frame(pic(3))
            await until(lambda: all(d.session.acts for d in desks[:4]))
            for d in desks[:4]:
                d.session._control(now(), {"did": 1, "done": 1})
                d.session.frame(pic(1))
            await until(lambda: not pool.running and not pool.pending and desks[3].session.n == 2)
            acquired = [e for e in events if e["kind"] == "model_acquire"]
            assert [e["seq"] for e in acquired] == list(range(1, 11))
            assert [e["slot"] for e in acquired[:6]] == list(range(6))
            assert [e["frame"] for e in acquired[4:6]] == [3, 3]
            assert max(e.get("active", 0) for e in events) == 4
            assert sum(e["kind"] == "model_release" for e in events) == len(acquired)
            # Clients 5 and 6 still owe a receipt. Their permits are already free.
            assert desks[4].session.active and desks[5].session.active
            assert all(not d.position for d in desks)

    asyncio.run(run())


def test_correction_and_frame_fences_do_not_consume_old_input_or_extend_deadline():
    async def run():
        events, pool = [], Scheduler(1)
        a, b, c = desks = [replay(pool, events, i) for i in range(3)]
        a.session.delay_ms = c.session.delay_ms = 10000
        for d in desks:
            instruct(d)
        async with running(*desks):
            await until(lambda: a in pool.running and len(pool.pending) == 2)
            seq, entered = b.seq, b.entered
            b.say(now(), 1, "new text", 3)
            b.heard(dict(sentence="new voice", last=5, end=7))
            b.session.frame(pic(4))
            await until(lambda: not pool.pending[b])
            a.stop()
            await a.retire()
            await until(lambda: c in pool.running)
            assert b.session.used == -1 and b.session.text == "new voice"
            b.session.frame(pic(7))
            await until(lambda: pool.pending[b])
            assert (b.seq, b.entered) == (seq, entered)
            b.session.frame(pic(9))
            c.stop()
            await c.retire()
            await until(lambda: b.session.acts)
            assert b.session.acts[-1][:2] == (1, 9)
            assert [e["slot"] for e in events if e["kind"] == "model_acquire"] == [0, 2, 1]
        assert not pool.pending and not pool.running

    asyncio.run(run())


def test_cancel_before_grant_then_timeout_never_replays():
    async def run():
        events, pool = [], Scheduler(1, wait_ms=120)
        a, b, c = desks = [replay(pool, events) for _ in range(3)]
        a.session.delay_ms = 10000
        for d in desks:
            instruct(d)
        async with running(*desks):
            await until(lambda: a in pool.running and len(pool.pending) == 2)
            b.stop()
            await b.retire()
            assert c.position == 1
            await until(lambda: c.retiring)
            assert {"error": "Model queue timeout"} in c.session.link.events
            assert not pool.pending and c.epoch == 0
            a.stop()
            await a.retire()
            c.session.frame(pic(2))
            await c.retire()
            await asyncio.sleep(.02)
            assert not pool.running and all(not d.session.acts for d in desks)
            assert sum(e["kind"] == "model_cancel" for e in events) == 1
            assert sum(e["kind"] == "model_timeout" for e in events) == 1

    asyncio.run(run())


def test_stale_frame_and_receipt_timeout_are_distinct_from_fifo_expiry():
    pool = Scheduler()
    d = replay(pool, [])
    instruct(d)
    t = d.session.latest.at + 1001
    assert not d._ready(t)
    assert not d._ready(t + 1500)
    assert d.session.link.events[-1]["resync"] == 0
    assert not d._ready(t + 3001)
    assert d.session.link.events[-1]["error"] == "Action confirmation timed out"
    assert d.retiring and not pool.pending


def test_stop_between_dispatch_and_commit_then_delayed_receipt():
    async def run():
        events, pool = [], Scheduler(1)
        d = replay(pool, events)
        instruct(d)
        assert pool.ready(d, True, now())
        # Stop after selection but before the generation coroutine runs.
        job = asyncio.create_task(pool.generate(d))
        d.stop()
        await d.retire()
        await job
        assert not d.session.acts and not pool.running and not pool.pending
        assert not any(e["kind"] == "model_acquire" for e in events)
        async with running(d):
            instruct(d, 1)
            await until(lambda: d.session.n == 1 and not pool.running)
            d.session.frame(pic(2))
            assert not d._ready(now())
            d.session._control(now(), dict(did=1, done=3))
            assert not d._ready(now())
            d.session.frame(pic(4))
            await until(lambda: d.session.n == 2 and not pool.running)
            assert d.session.acts[-1][:2] == (2, 4)

    asyncio.run(run())


def test_abort_failure_stops_dispatch_and_cleanup_waits_despite_stop():
    async def run():
        pool = Scheduler(1)
        release, started = asyncio.Event(), asyncio.Event()

        async def close():
            started.set()
            await release.wait()
            raise RuntimeError("engine cleanup failed")

        job = asyncio.create_task(pool.close_stream(SimpleNamespace(aclose=close)))
        await asyncio.wait_for(started.wait(), 2)
        job.cancel()
        await asyncio.sleep(0)
        assert not job.done()
        release.set()
        with pytest.raises(RuntimeError, match="cleanup failed"):
            await job
        d = replay(pool, [])
        instruct(d)
        assert pool.failed and not pool.ready(d, True, now())

    asyncio.run(run())


def test_input_budget_cancels_without_submission():
    pool = Scheduler(1)
    for texts in (["one"] * 9, ["x" * 4097]):
        d = replay(pool, [])
        for text in texts:
            d.say(now(), 2, text, 1)
        assert d.retiring and not d.session.active and not pool.pending
        assert d.session.link.events[-1]["error"] == "Too many instructions"


def test_online_limit_rejects_without_evicting_or_queueing(tmp_path):
    async def run():
        def factory(link, record):
            return Replay(link, record, ["«done!»"])

        a = Admission(tmp_path, factory, clients=6, scheduler=Scheduler(4))
        peers = [Link() for _ in range(7)]
        try:
            for link in peers[:6]:
                await a.update(link)
                hello = await link.get(wire.LOG)
                assert hello["admission"] == PROTOCOL and hello["epoch"] == 0
                assert "units" in await link.get(wire.LOG)
            for slot in a.sessions:
                slot.last_use -= 200000
            await a.update(peers[-1])
            assert (await peers[-1].get(wire.LOG))["error"] == "online full"
            assert peers[-1].closed and not a.waiters
            assert all(not p.closed for p in peers[:-1])
        finally:
            await a.close()
        assert not a.sessions and all(p.closed for p in peers)

    asyncio.run(run())


def test_audio_close_stop_busy_and_old_packet_fence(tmp_path, monkeypatch):
    async def run():
        streams = []

        async def connect(path):
            writer = Mock()
            writer.transport.get_write_buffer_size.return_value = 0
            streams.append((asyncio.StreamReader(), writer))
            return streams[-1]

        def factory(link, record):
            return Replay(link, record, ["«done!»"])

        monkeypatch.setattr(asyncio, "open_unix_connection", connect, raising=False)
        (tmp_path / "ears.sock").touch()
        link, pool = Link(), Scheduler(1)
        task = asyncio.create_task(connected(link, tmp_path, factory, scheduler=pool))

        def ctrl(**fields):
            link.rx.put((wire.CTRL, wire.ctrl(**fields)))

        def audio(end):
            link.rx.put((wire.AUDIO, struct.pack("<Idh", 1, end, 0)))

        try:
            await link.get(wire.LOG)
            await link.get(wire.LOG)
            audio(10)
            ctrl(audio_close=True, audio_until=20)
            audio(19)
            # A packet ending after the boundary still spans the old utterance.
            link.rx.put((wire.AUDIO, struct.pack("<Id", 2, 25) + bytes(640)))
            ctrl(ping=50)
            assert (await link.get(wire.LOG))["pong"] == 50
            assert len(streams) == 1 and streams[0][1].close.called
            streams[0][0].feed_data(wire.ctrl(sentence="old", last=1, end=10) + b"\n")
            audio(30)
            await until(lambda: len(streams) == 2)
            streams[1][0].feed_data(wire.ctrl(sentence="new", last=20, end=30) + b"\n")
            assert (await link.get(wire.LOG))["heard"] == "new"
            streams[1][0].feed_data(wire.ctrl(busy=True) + b"\n")
            assert await link.get(wire.LOG) == dict(error="ASR busy", asr_error=True)
            ctrl(stop=True, audio_until=40)
            ctrl(stop=True, audio_until=45)
            for i in [1, 2]:
                assert await link.get(wire.LOG) == dict(retired=i, through_action=0)
            audio(44)
            ctrl(say="private", min_frame=1, stamp=50)
            link.rx.put((wire.FRAME, pack(0, wire.whole(bytes(128*64*3)))))
            ctrl(ping=51)
            assert (await link.get(wire.LOG))["pong"] == 51
            assert len(streams) == 2 and streams[1][1].close.called
            link.rx.put((wire.FRAME, pack(1, b"", base=0)))
            assert (await link.get(wire.TOKENS))[-1][:3] == (1, 1, False)
            assert (await link.get(wire.TOKENS))[-1][:3] == (1, 1, True)
        finally:
            link.rx.put(None)
            await task
        assert not pool.running and not pool.pending

    asyncio.run(run())
    events = (tmp_path / "events.jsonl").read_text(encoding="utf-8")
    assert not any(text in events for text in ["private", '"old"', '"new"'])
    assert sum(json.loads(line)["kind"] == "heard" for line in events.splitlines()) == 1


def test_model_stop_between_tokens_waits_for_abort_then_retires(model, tmp_path):
    async def run():
        pool, engine, link = Scheduler(1), Engine(), ModelLink()
        events = []
        s = model.Session(engine, link, lambda kind, **e: events.append(kind),
                          model.options(tmp_path))
        d = Desktop(s, pool)
        cleaned, abort = asyncio.Event(), asyncio.Event()
        generate = engine.generate

        async def delayed(*args):
            try:
                async for word in generate(*args):
                    yield word
                    await asyncio.Event().wait()
            finally:
                abort.set()
                await cleaned.wait()

        engine.generate = delayed
        engine.outputs = [['type!"partial'], ['done!"new"»']]
        async with running(d):
            instruct(d)
            await until(lambda: s.n == 1)
            d.stop()
            retired = asyncio.create_task(d.retire())
            await asyncio.wait_for(abort.wait(), 2)
            assert not retired.done() and d in pool.running
            cleaned.set()
            await retired
            assert not pool.running and not s.acts and s.need == 0
            assert link.events[-1] == {"retired": 1, "through_action": 1}
            engine.generate = generate
            instruct(d, 1)
            await until(lambda: s.n == 2 and not pool.running)
            assert [a[0] for a in s.acts] == [2]
            assert events.count("model_acquire") == events.count("model_release") == 2
            with pytest.raises(RuntimeError, match="Unscheduled"):
                await anext(s._request([], [], 1))

    asyncio.run(run())


def test_six_flash_sessions_share_one_engine_without_crossing_histories(model, tmp_path):
    async def run():
        pool, engine = Scheduler(4), Engine()
        started, release = [], asyncio.Event()
        generate = engine.generate

        async def gated(prompt, params, request_id):
            started.append(request_id)
            await release.wait()
            async for word in generate(prompt, params, request_id):
                yield word

        engine.generate = gated
        engine.outputs = [['done!"ok"»'] for _ in range(6)]
        desks = []
        for i in range(6):
            s = model.Session(engine, ModelLink(), lambda *a, **e: None, model.options(tmp_path))
            s.name = f"desktop{i}"
            d = Desktop(s, pool)
            desks.append(d)
            d.say(now(), 0, f"private {i}", 0)
            s.frame(pic(0))
        async with running(*desks):
            await until(lambda: len(started) == 4 and len(pool.pending) == 2)
            assert len(engine.inputs) == 4  # queued requests have not even rendered
            for d in desks[4:]:
                assert d.session.said and not d.session.ctx.turns
                d.session.frame(pic(7, view=8))
            release.set()
            await until(lambda: all(d.session.resting for d in desks) and not pool.running)
            assert started == [f"desktop{i}-1" for i in range(6)]
            assert sorted(engine.closed) == started
            for i, d in enumerate(desks):
                turn, = d.session.ctx.turns
                assert turn.say == f"private {i}"
                assert turn.frame.n == (0 if i < 4 else 7)
                uuid, = engine.inputs[i]["multi_modal_uuids"]["image"]
                assert uuid.startswith(f"desktop{i}-")

    asyncio.run(run())


def test_cancelled_renderer_cannot_start_engine_or_publish(model, tmp_path):
    async def run():
        pool, engine, link = Scheduler(1), Engine(), ModelLink()
        s = model.Session(engine, link, lambda *a, **e: None, model.options(tmp_path))
        d = Desktop(s, pool)
        started = asyncio.Event()
        process = engine.process_for_engine_async

        async def renderer(p, *args, **kw):
            started.set()
            # Simulate a renderer that finishes despite cancellation in a worker.
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.Event().wait()
            return await process(p, *args, **kw)

        engine.process_for_engine_async = renderer
        async with running(d):
            instruct(d)
            await asyncio.wait_for(started.wait(), 2)
            d.stop()
            await d.retire()
            assert engine.last_skip and not engine.closed and not pool.running
            assert not s.acts and not s.ctx.turns and not s.ctx.words_cache
            assert link.events[-1] == {"retired": 1, "through_action": 0}

    asyncio.run(run())


def test_disconnected_token_consumer_does_not_release_until_engine_closed(model, tmp_path):
    class BrokenLink(ModelLink):
        def send(self, kind, data):
            if kind == wire.TOKENS:
                raise ConnectionError
            super().send(kind, data)

    async def run():
        pool, engine = Scheduler(1), Engine()
        s = model.Session(engine, BrokenLink(), lambda *a, **e: None, model.options(tmp_path))
        d = Desktop(s, pool)
        started, finish = asyncio.Event(), asyncio.Event()
        generate = engine.generate

        async def delayed(*args):
            try:
                async for word in generate(*args):
                    yield word
            finally:
                started.set()
                await finish.wait()

        engine.generate = delayed
        engine.outputs = [["click!12,16»"]]
        instruct(d)
        task = asyncio.create_task(d.run())
        await asyncio.wait_for(started.wait(), 2)
        assert d in pool.running
        finish.set()
        with pytest.raises(ConnectionError):
            await task
        assert not pool.running and not pool.failed

    asyncio.run(run())


def test_model_width_matches_engine_and_warmup_not_online_limit(model, monkeypatch, tmp_path):
    args = arguments(["--run", str(tmp_path), "--model", "q4", "--clients", "8",
                      "--model-seqs", "4"])
    (tmp_path / "options.json").write_text(json.dumps(dict(prime=True, speech_prime=True,
                                                          ahead=True, shrink_ahead=True)))
    seen = []

    def add(parser):
        parser.add_argument("--model")
        parser.add_argument("--max-num-seqs", type=int)
        return parser

    @contextlib.asynccontextmanager
    async def start(opts):
        seen.append(opts.max_num_seqs)
        yield Engine()

    async def warm(engine, path, clients):
        seen.append(clients)
        return True

    fake = SimpleNamespace(add_cli_args=add, from_cli_args=lambda ns: ns)
    monkeypatch.setitem(sys.modules, "vllm.engine.arg_utils", SimpleNamespace(AsyncEngineArgs=fake))
    monkeypatch.setitem(sys.modules, "vllm.utils.argparse_utils",
                        SimpleNamespace(FlexibleArgumentParser=argparse.ArgumentParser))
    monkeypatch.setitem(sys.modules, "vllm.entrypoints.launchers.api_server.entry",
                        SimpleNamespace(build_async_engine_client_from_engine_args=start))
    monkeypatch.setattr(model, "warm", warm)

    async def run():
        async with model.load(args) as factory:
            s = factory(ModelLink(), lambda *a, **kw: None)
            assert not any(s.o[k] for k in ("prime", "speech_prime", "ahead", "shrink_ahead"))
        args.engine_args = ["--max-num-seqs=8"]
        with pytest.raises(ValueError, match="--model-seqs"):
            async with model.load(args):
                pass

    asyncio.run(run())
    assert seen == [4, 4]
