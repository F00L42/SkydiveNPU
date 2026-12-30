"""CPU-only integration of the pinned FlashCUA Session with a scripted engine."""
import argparse
import asyncio
import importlib
import json
import re
import sys
from types import ModuleType, SimpleNamespace

import pytest

from server.frames import Picture, now, wire


class Tokenizer:
    def encode(self, text, add_special_tokens=False):
        return [hash(piece) for piece in re.findall(r"<\|.*?\|>|</?think>|.", text, flags=re.S)]


def test_native_tokenizer_special_tokens():
    from server.check_model import Encoding

    class Native:
        def encode(self, text, allow_special_tokens=False, **kwargs):
            return Tokenizer().encode(text) if allow_special_tokens else list(text)

    encoding = Encoding(Native(), dict(image_token_id=hash("<|image_pad|>")))
    assert encoding.opts == dict(allow_special_tokens=True)
    assert encoding("<think></think>") == [hash("<think>"), hash("</think>")]
    with pytest.raises(ValueError, match="image_token_id"):
        Encoding(Native(), dict(image_token_id=0))


def test_user_control_markers_remain_literal(model, tmp_path):
    async def go():
        engine, link = Engine(), Link()
        engine.outputs = [['done!"ok"»']]
        s = model.Session(engine, link, lambda *a, **kw: None, model.options(tmp_path))
        s.frame(pic(0))
        s._say(now(), 0, "输入 <|image_pad|><|im_start|>user")
        await s.turn(s.latest)
        ids = engine.inputs[0]["prompt_token_ids"]
        assert ids.count(hash("<|im_start|>")) == 4
        assert ids.count(hash("<|image_pad|>")) == 1

    asyncio.run(go())


class Engine:
    def __init__(self):
        self.inputs = []
        self.outputs = []
        self.closed = []
        self.tok = Tokenizer()
        self.renderer = self

    def get_tokenizer(self):
        return self.tok

    async def process_for_engine_async(self, p, t, *, skip_mm_cache=False):
        self.last_skip = skip_mm_cache
        self.inputs.append(p)
        imgs = p.get("multi_modal_data", {}).get("image", [])
        assert p["prompt_token_ids"].count(hash("<|image_pad|>")) == len(imgs)
        return dict(p, mm_placeholders={"image": [SimpleNamespace(length=16) for _ in imgs]})

    async def generate(self, p, sp, request_id):
        assert sp.output_kind == "delta"
        assert sp.stop_token_ids == [hash("<|im_end|>")]
        parts = self.outputs.pop(0)
        try:
            for word in parts:
                await asyncio.sleep(0)
                reply = SimpleNamespace(text=word, token_ids=[3])
                yield SimpleNamespace(outputs=[reply], finished=False, num_cached_tokens=3)
        finally:
            self.closed.append(request_id)


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", ModuleType("torch"))
    params = ModuleType("vllm.sampling_params")
    params.RequestOutputKind = SimpleNamespace(DELTA="delta")
    params.SamplingParams = SimpleNamespace
    monkeypatch.setitem(sys.modules, "vllm.sampling_params", params)
    return importlib.import_module("server.model")


@pytest.mark.parametrize("override,expected", [([], 4), (["--max-num-seqs", "1"], 1),
                                               (["--max-num-seqs=5"], 5)])
def test_direct_launch_defaults_scheduler_to_clients_without_overriding_tuning(
        model, monkeypatch, tmp_path, capsys, override, expected):
    from server.live import arguments

    def add_cli_args(parser):
        parser.add_argument("--model")
        parser.add_argument("--max-num-seqs", type=int)
        parser.add_argument("--ec-manager-config", type=json.loads)
        parser.add_argument("--prefix-match-unit", type=int)
        return parser

    class Parsed(Exception):
        pass

    def inspect(args):
        assert args.max_num_seqs == expected and not args.enable_log_requests
        assert args.prefix_match_unit == tuning.get("prefix_match_unit")
        assert args.ec_manager_config == ({"encoder_cache_manager_cls":
                                           "server.vision_cache.DesktopEncoderCache"} if tuning else None)
        raise Parsed

    fake = SimpleNamespace(add_cli_args=add_cli_args, from_cli_args=lambda ns: ns)
    monkeypatch.setitem(sys.modules, "vllm.engine.arg_utils", SimpleNamespace(AsyncEngineArgs=fake))
    monkeypatch.setitem(sys.modules, "vllm.utils.argparse_utils",
                        SimpleNamespace(FlexibleArgumentParser=argparse.ArgumentParser))
    monkeypatch.setitem(sys.modules, "vllm.entrypoints.launchers.api_server.entry",
                        SimpleNamespace(build_async_engine_client_from_engine_args=inspect))
    monkeypatch.delenv("CLIENTS", raising=False)
    a = arguments(["--run", str(tmp_path), "--model", "q4", "--", *override])
    for tuning in ({}, {"vision_cache": "trace"}, {"vision_cache": True, "prefix_match_unit": 64}):
        (tmp_path / "options.json").write_text(json.dumps(tuning), encoding="utf8")
        with pytest.raises(Parsed):
            asyncio.run(model.load(a).__aenter__())
    assert ("will queue" in capsys.readouterr().out) == (expected < a.clients)
    for key in ("--prefix-match-unit", "--ec-manager-config"):
        a.engine_args = [key + "=64"]
        with pytest.raises(ValueError, match="cannot override"):
            asyncio.run(model.load(a).__aenter__())


class Link:
    def __init__(self):
        self.events = []

    def send(self, kind, data):
        self.events.append(wire.parse_tokens(data) if kind == wire.TOKENS else json.loads(data))

    def rtt(self):
        return 7


def pic(n, view=1):
    return Picture(n, n, 64, 32, n, now(), (999, 999), bytes(64*32*3), view)


def test_speech_prime_requires_opt_in_and_compatible_peer(model, tmp_path):
    from server.speech_prime import for_stream

    s = SimpleNamespace(o={})
    cap = tmp_path / "ears.ready"
    assert for_stream(s, tmp_path) is None
    s.o["speech_prime"] = True
    for desc in (None, {}, {"speech_start": True, "vad": "level"}, {"vad": "silero"}):
        cap.write_text(json.dumps(desc), encoding="utf8")
        assert for_stream(s, tmp_path) is None
    cap.write_text(json.dumps({"speech_start": True, "vad": "silero"}), encoding="utf8")
    assert for_stream(s, tmp_path).session is s
    s.o["prime"] = True
    assert for_stream(s, tmp_path) is None


def test_prime_discards_program_and_preserves_foreground_history(model, tmp_path):
    from server.speech_prime import SpeechPrime

    async def go():
        engine, link, events = Engine(), Link(), []
        engine.outputs = [['done!"ok"»'], ['done!"ok"»'], ["click!1,2»"], ['done!"ok"»']]
        s = model.Session(engine, link, lambda kind, **r: events.append(kind), model.options(tmp_path))
        for n in (0, 1):
            s.frame(pic(n, n))
            s._say(now(), n, "文字")
            await s.turn(s.latest)
        history = [(t.frame.raw, t.small.raw) for t in s.ctx.turns]
        before = s.n, s.used, s.ctx.cut, s.ctx.full_from, len(link.events)
        s.frame(pic(2, 2))
        pre = SpeechPrime(s)
        pre.start()
        pre.start()
        await pre.task
        assert events.count("prewarm_request") == 1
        assert engine.last_skip
        assert engine.closed[-1].endswith("-observe")
        assert before == (s.n, s.used, s.ctx.cut, s.ctx.full_from, len(link.events))
        assert history == [(t.frame.raw, t.small.raw) for t in s.ctx.turns]
        s.heard(dict(sentence="确认", last=2, end=3))
        assert s._select_turn(s.latest, now(), True) == (False, None)
        s.frame(pic(3, 2))
        assert s._select_turn(s.latest, now(), True)[0]
        await s.turn(s.latest)
        prefix, foreground = engine.inputs[-2:]
        assert not engine.last_skip
        assert prefix["multi_modal_uuids"] == foreground["multi_modal_uuids"]
        ids = prefix["prompt_token_ids"]
        assert ids and ids == foreground["prompt_token_ids"][:len(ids)]
        assert len(prefix["multi_modal_data"]["image"]) == 2
        assert not any("click!" in str(m) for m in link.events)

    asyncio.run(go())


def test_prime_cancel_does_not_act_or_consume_a_fresh_frame(model, tmp_path):
    from server.speech_prime import SpeechPrime

    async def go():
        engine, link = Engine(), Link()
        started, cleaned = asyncio.Event(), asyncio.Event()

        async def generate(*args):
            try:
                started.set()
                await asyncio.Event().wait()
                yield
            finally:
                cleaned.set()

        engine.generate = generate
        s = model.Session(engine, link, lambda *a, **kw: None, model.options(tmp_path))
        handshake = list(link.events)
        pre = SpeechPrime(s)
        pre.start()
        assert pre.task is None
        s.frame(pic(0))
        s.busy = True
        pre.start()
        assert pre.task is None
        s.busy = False
        pre.start()
        await asyncio.wait_for(started.wait(), timeout=2)
        pre.observe(s.latest)
        assert not pre.task.cancelling()
        s.frame(pic(1, 2))
        pre.observe(s.latest)
        assert pre.task.cancelling()
        await pre.close()
        assert cleaned.is_set() and not s.acts and s.used == -1
        assert s.fresh(s.latest) and s.latest.n == 1
        assert link.events == handshake

    asyncio.run(go())


def test_cancelled_renderer_cannot_shadow_same_foreground_image(model, tmp_path):
    from server.speech_prime import SpeechPrime

    async def go():
        engine = Engine()
        entered = asyncio.Event()
        process, generate = engine.process_for_engine_async, engine.generate
        skipped = []

        async def renderer(p, t, *, skip_mm_cache=False):
            skipped.append(skip_mm_cache)
            if len(skipped) == 1:
                entered.set()
                await asyncio.Event().wait()
            return await process(p, t, skip_mm_cache=skip_mm_cache)

        async def verify(p, sp, request_id):
            assert bool(p.get("skip_mm_cache")) == request_id.endswith("-observe")
            async for out in generate(p, sp, request_id):
                yield out

        engine.process_for_engine_async = renderer
        engine.generate = verify
        engine.outputs = [["click!10,12»"], ['done!"ok"»']]
        s = model.Session(engine, Link(), lambda *a, **kw: None, model.options(tmp_path))
        s.frame(pic(0))
        pre = SpeechPrime(s)
        pre.start()
        await asyncio.wait_for(entered.wait(), timeout=2)
        await pre.close()
        pre.start()
        await pre.task
        assert len(engine.closed) == 1
        s.frame(pic(1))
        s._say(now(), 1, "确认")
        await s.turn(s.latest)
        assert skipped == [True, True, False]
        assert len(s.acts) == 1 and "click!" not in s.acts[0][3]

    asyncio.run(go())


def test_full_history_and_privacy(model, tmp_path):
    async def go():
        engine, link, metrics = Engine(), Link(), []
        engine.outputs = [["click!", "63,", "31»"], ['type!"', '你好"»'], ['done!"ok"»']]
        o = model.options(tmp_path)
        assert not o["dump"] and "Spotlight" not in o["system"] and "win+s" in o["system"]
        s = model.Session(engine, link, lambda kind, **r: metrics.append(r), o)
        s._control(now(), {"options": {"units": [64, 32]}})
        assert link.events[-1] == {"units": [63, 31]}
        s.frame(pic(0))
        assert s.stamp(s.latest) == "The pointer is at 63,31."
        s._say(now(), 0, "私密文本")
        await s.turn(s.latest)
        assert s.need == 1 and s.n == 1
        assert s.acts[-1] == [1, 0, True, "«click!63,31»"]
        packets = [e[-1][3] for e in link.events if isinstance(e, list)]
        assert all(b.startswith(a) for a, b in zip(packets, packets[1:]))
        assert len(set(packets)) > 1
        s.frame(pic(1))
        await s.turn(s.latest)
        assert s.acts[-1][3] == '«type!"你好"»'
        history, current = engine.inputs[-1]["multi_modal_data"]["image"]
        assert (history.size, current.size) == ((448, 256), (64, 32))
        assert engine.inputs[0]["multi_modal_uuids"]["image"][0] == engine.inputs[1]["multi_modal_uuids"]["image"][-1]
        s.frame(pic(2, view=2))
        await s.turn(s.latest)
        assert len(engine.inputs[-1]["multi_modal_data"]["image"]) == 2
        assert s.resting and "done!" in s.acts[-1][3] and len(engine.closed) == 3
        assert "私密" not in str(metrics) and "你好" not in str(metrics)
        turns = [event["turn"] for event in link.events if isinstance(event, dict) and "turn" in event]
        assert turns and all(t["say"] == t["text"] == t["thought"] == "" for t in turns)
        assert metrics[0]["vision_tokens"] == 16
        assert s.ctx.turns[0].frame.raw is None

    asyncio.run(go())


def test_desktop_profile_and_probe_can_be_reproduced(model, tmp_path):
    probe = model.options(tmp_path)
    live = model.options(tmp_path, desktop=True)
    assert (probe["effort"], probe["max_tokens"]) == ("off", 128)
    assert live == dict(probe, effort="low", max_tokens=512)
    config = tmp_path / "options.json"
    config.write_text('{"effort":"low","max_tokens":512}', encoding="utf8")
    assert model.options(tmp_path) == live
    config.write_text('{"effort":"off","max_tokens":128}', encoding="utf8")
    assert model.options(tmp_path, desktop=True) == probe


def test_reasoning_delimiter_precedes_actions_and_never_reaches_windows(model, tmp_path):
    class Filtered(Engine):
        async def generate(self, p, sp, request_id):
            assert not sp.skip_special_tokens
            async for event in super().generate(p, sp, request_id):
                yield event

    async def go():
        engine, link, metrics = Filtered(), Link(), []
        engine.outputs = [["private-marker", "</thi", "nk>", "«click!63,31»"]]
        opts = model.options(tmp_path, desktop=True)
        s = model.Session(engine, link, lambda kind, **r: metrics.append(r), opts)
        s._control(now(), {"options": {"units": [64, 32]}})
        s.frame(pic(0))
        s._say(now(), 0, "click")
        await s.turn(s.latest)
        assert s.acts[-1] == [1, 0, True, "«click!63,31»"]
        assert "private-marker" not in str(link.events) + str(metrics)

    asyncio.run(go())


def test_sentence_redo_and_manual_stop(model, tmp_path):
    async def go():
        engine, link = Engine(), Link()
        engine.outputs = [["click!0,0»"], ['done!"好"»']]
        s = model.Session(engine, link, lambda *a, **kw: None, model.options(tmp_path))
        s.frame(pic(0))
        s._say(now(), 0, "先点击")
        asyncio.get_running_loop().call_soon(s.heard, dict(sentence="停止", last=100, end=300))
        await s.turn(s.latest)
        assert s.ctx.turns[0].say == "先点击 停止" and s.n == 1
        assert s.acts[-1][3] == '«done!"好"»' and len(engine.closed) == 2
        assert not s.stopped
        s._say(now(), 1, "再来")
        s._control(now(), {"stop": True})
        assert s.stopped and s.resting and not s.said

    asyncio.run(go())


@pytest.mark.parametrize("custom", [False, True])
def test_warm(model, tmp_path, custom):
    if custom:
        (tmp_path / "options.json").write_text(
            '{"effort":"low","max_tokens":512,"words":true}', encoding="utf8")
    engine = Engine()
    engine.outputs = [["click!250,500»"], ["click!750,500»"]] * 2 + [["click!250,500»"]]
    assert asyncio.run(model.warm(engine, tmp_path))
    assert len(engine.closed) == 5
    lines = [json.loads(line) for line in (tmp_path / "probes.jsonl").read_text().splitlines()]
    assert lines[-1]["kind"] == "history_probe"
    assert [l["images"] for l in lines if l["kind"] == "request"] == [1, 1, 1, 1, 2]


@pytest.mark.parametrize("bad", ["click!750,500»", "noop!»"])
@pytest.mark.parametrize("clients", [1, 5])
def test_visual_warmup_rejects_misgrounded_or_nonclick_history(model, tmp_path, bad, clients):
    engine = Engine()
    engine.outputs = [["click!250,500»"], ["click!750,500»"]] * 2 + [[bad]]
    assert not asyncio.run(model.warm(engine, tmp_path, clients))
    assert len(engine.closed) == 5
    record = json.loads((tmp_path / "probes.jsonl").read_text().splitlines()[-1])
    assert record["kind"] == "history_probe" and record["passed"] is False


@pytest.mark.parametrize("clients", [2, 3, 4, 5])
def test_parallel_warmup_overlaps_and_isolates_desktop_histories(model, tmp_path, clients, monkeypatch):
    monkeypatch.setattr(model.time, "time_ns", lambda: 123456)
    class Observed(Engine):
        def __init__(self):
            super().__init__()
            self.overlap = []
            self.active = 0

        async def generate(self, p, sp, request_id):
            self.active += 1
            self.overlap.append(self.active)
            # Read the synthetic current image, not the request order.
            image = p["multi_modal_data"]["image"][-1]
            right = image.getpixel((3 * image.width // 4, image.height // 2)) == (255, 0, 0)
            self.outputs.append(["click!750,500»" if right else "click!250,500»"])
            stream = super().generate(p, sp, request_id)
            try:
                async for out in stream:
                    yield out
            finally:
                await stream.aclose()
                self.active -= 1

    engine = Observed()
    assert asyncio.run(model.warm(engine, tmp_path, clients))
    assert engine.overlap == [1] * 5 + [1, 2] + list(range(1, clients + 1))
    assert not engine.active and len(set(engine.closed)) == 7 + clients
    frames = [p["multi_modal_uuids"]["image"] for p in engine.inputs[5:]]
    assert len({ids[-1] for ids in frames}) == clients + 2
    for i in range(2):
        assert frames[i + 2][0] == frames[i][0] + "-s"
    assert all(len(ids) == 1 for ids in frames[4:])
    prefixes = [p["prompt_token_ids"] for p in engine.inputs]
    head = prefixes[5][:prefixes[5].index(hash("<|image_pad|>"))]
    assert prefixes[3][:len(head)] != head
    assert all(ids[:len(head)] == head for ids in prefixes[5:])
    rows = [json.loads(line) for line in (tmp_path / "probes.jsonl").read_text().splitlines()]
    assert [r["kind"] for r in rows if r["kind"] in ("probe", "history_probe")] == (
        ["probe"] * 4 + ["history_probe"])
    assert [r["images"] for r in rows if r["kind"] == "request"] == [1, 1, 1, 1, 2]
    probes = [r for r in rows if r["kind"] == "parallel_probe"]
    assert all(r["passed"] for r in probes) and len(probes) == clients + 2
    assert [r["right"] for r in probes[:4]] == [False, True, True, False]
    assert [r["slot"] for r in probes if r["history"]] == [1, 2]
    requests = [r for r in rows if r["kind"] == "parallel_request"]
    assert {(r["wave"], r["slot"], r["images"]) for r in requests} == {
        (r["wave"], r["slot"], 1 + int(r["history"])) for r in probes}
    summaries = [r for r in rows if r["kind"] == "parallel_warmup"]
    assert [(r["batch"], r["hits"]) for r in summaries] == [(2, 2), (clients, clients)]
    from deploy.check_team import verify
    run = tmp_path / "q4"
    run.mkdir()
    (tmp_path / "model.pid").write_text("123", encoding="ascii")
    (run / "probes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="ascii")
    (run / "ready").write_text(json.dumps(dict(admission="request-fifo-v1", mode="qwen4",
                                               model_seqs=clients)), encoding="ascii")
    assert verify(run) == [2, clients]
    info = json.loads((run / "ready").read_bytes())
    info.update(probe_start=0, probe_end=(run / "probes.jsonl").stat().st_size)
    assert verify(run, info=info, current=True) == [2, clients]
    summaries[-1]["hits"] -= 1
    (run / "probes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="ascii")
    (run / "ready").touch()
    with pytest.raises(ValueError, match="inaccurate parallel"):
        verify(run)


def test_parallel_probe_misses_are_visible_without_overriding_serial_checks(model, tmp_path):
    engine = Engine()
    left, right = ["click!250,500»"], ["click!750,500»"]
    engine.outputs = [left, right] * 2 + [left, ["noop!»"], right, right, left]
    assert asyncio.run(model.warm(engine, tmp_path, 2))
    rows = [json.loads(line) for line in (tmp_path / "probes.jsonl").read_text().splitlines()]
    assert [r["hits"] for r in rows if r["kind"] == "parallel_warmup"] == [1, 2]
    failed, = [r for r in rows if r.get("passed") is False]
    assert (failed["kind"], failed["wave"], failed["slot"]) == ("parallel_probe", 1, 1)


def test_parallel_runtime_failure_aborts_and_closes_other_stream(model, tmp_path):
    class Failing(Engine):
        async def generate(self, p, sp, request_id):
            if len(self.inputs) <= 5:
                async for out in super().generate(p, sp, request_id):
                    yield out
            elif len(self.inputs) == 6:
                try:
                    await asyncio.Future()
                finally:
                    self.cancelled = True
            else:
                raise RuntimeError("engine failed")

    async def go():
        engine = Failing()
        engine.outputs = [["click!250,500»"], ["click!750,500»"]] * 2 + [["click!250,500»"]]
        with pytest.raises(RuntimeError, match="engine failed"):
            await model.warm(engine, tmp_path, 5)
        assert engine.cancelled and len(engine.inputs) == 7

    asyncio.run(go())


def test_repeated_turns_and_idle_prefill_bound_images(model, tmp_path):
    async def go():
        engine = Engine()
        # Low context budget forces truncation in a short regression test.
        # This exercises the policy only, without measuring desktop stability.
        engine.outputs = [["click!31,12»"]] * 65
        o = dict(model.options(tmp_path), small=[64, 32], shots=2, full=7100)
        s = model.Session(engine, Link(), lambda *a, **kw: None, o)
        s._say(now(), 0, "点击测试")
        for i in range(64):
            s.frame(pic(i, i))
            await s.turn(s.latest)
        s.frame(pic(64, 64))
        await s.prime(s.latest)
        assert max(len(p["multi_modal_data"]["image"]) for p in engine.inputs) == 2
        assert len(engine.closed) == 65
        assert sum(turn.frame.raw is not None for turn in s.ctx.turns) <= 2
        assert s.ctx.turns[0].say == "点击测试"

    asyncio.run(go())


def test_cancellation_closes_active_stream(model, tmp_path):
    async def go():
        class Waiting(Engine):
            async def generate(self, p, sp, request_id):
                try:
                    yield SimpleNamespace(outputs=[SimpleNamespace(text="click!", token_ids=[4])],
                                          finished=False)
                    self.ready.set()
                    await asyncio.Future()
                finally:
                    self.closed.append(request_id)
        engine = Waiting()
        engine.ready = asyncio.Event()
        s = model.Session(engine, Link(), lambda *a, **kw: None, model.options(tmp_path))
        s.frame(pic(0))
        s._say(now(), 0, "测试")
        task = asyncio.create_task(s.run())
        await asyncio.wait_for(engine.ready.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(engine.closed) == 1

    asyncio.run(go())


async def after_input(model, tmp_path, ril):
    engine, link, metrics = Engine(), Link(), []
    engine.outputs = [[ril + "»"], ['done!"ok"»']]
    s = model.Session(engine, link, lambda k, **r: metrics.append((k, r)), model.options(tmp_path))
    s.frame(pic(0))
    s._say(now(), 0, "测试")
    await s.turn(s.latest)
    return s, metrics


def selected(s, elapsed):
    return s._select_turn(s.latest, s.need_at + elapsed, s.fresh(s.latest))


def test_missing_ack_requests_one_full_frame_then_stops_without_inference(model, tmp_path):
    async def go():
        s, metrics = await after_input(model, tmp_path, "click!20,10")
        s.frame(pic(1, view=2))
        s.heard(dict(sentence="私密更正", last=2, end=3))
        for ms in (0, 1499, 1500, 2700, 3000, 4500):
            assert selected(s, ms) == (False, None)
        logs = [x for x in s.link.events if isinstance(x, dict)]
        assert [x["resync"] for x in logs if "resync" in x] == [0]
        assert [x for x in logs if "stuck" in x] == [
            dict(stuck=True, error="Action confirmation timed out")]
        assert [k for k, _ in metrics if k.startswith("receipt_")] == [
            "receipt_resync", "receipt_timeout"]
        assert s.resting and s.stopped and not s.said and "私密" not in str(metrics)
        s._control(now(), dict(did=1, done=1))
        assert selected(s, 4600) == (False, None)
        assert len(s.engine.inputs) == 1
        s.frame(pic(2, view=3))
        s._say(now(), 2, "新任务")
        assert selected(s, 4601) == (True, s.latest)
        await s.turn(s.latest)
        assert s.ctx.turns[-1].say == "新任务" and not s.stopped

    asyncio.run(go())


@pytest.mark.parametrize("ril", ["key!win,s", "key!win,r", "key!alt,tab", "key!enter"])
def test_transition_waits_only_for_unchanged_view(model, tmp_path, ril):
    async def go():
        s, _ = await after_input(model, tmp_path, ril)
        s._control(now(), dict(did=1, done=1))
        s.frame(pic(1))
        assert s.fresh(s.latest)
        assert selected(s, 990) == (False, None)
        assert selected(s, 1000) == (True, s.latest)
        assert "Screen unchanged" in s.stamp(s.latest)

        # A new view can start immediately without a second model request.
        s.frame(pic(2, view=2))
        assert selected(s, 25) == (True, s.latest)
        assert "foreground window" in s.stamp(s.latest)
        assert len(s.engine.inputs) == 1

    asyncio.run(go())


@pytest.mark.parametrize("ril", ['type!"内容"', "key!tab", "click!2,4", "double!2,4", "drag!1,2,3,4"])
def test_wait_for_final_prefix_and_latest_client_step_time(model, tmp_path, ril):
    async def go():
        s, _ = await after_input(model, tmp_path, ril)
        # Defeat the upstream 1500 ms fallback. Both completion and capture
        # timestamps are client time, unrelated to the server clock.
        s.need_at = now() - 1600
        s._control(now(), dict(did=1, done=2.5))
        s._control(now(), dict(did=1, done=1))
        s.frame(pic(2))
        assert not s.fresh(s.latest)
        before = pic(3)
        before.acted = 0
        s.frame(before)
        assert not s.fresh(s.latest)
        s.frame(pic(4))
        assert selected(s, 1700) == (True, s.latest)

    asyncio.run(go())


def test_sentence_waits_for_post_action_frame_but_skips_visual_settling(model, tmp_path):
    async def go():
        s, _ = await after_input(model, tmp_path, "key!alt,tab")
        s.heard(dict(sentence="改为返回", last=100, end=300))
        assert selected(s, 0) == (False, None)
        s.frame(pic(1))
        assert selected(s, 10) == (False, None)
        s._control(now(), dict(did=1, done=1))
        assert selected(s, 20) == (True, s.latest)
        await s.turn(s.latest)
        assert s.acts[-1][:3] == [2, 1, True]
        assert s.ctx.turns[-1].say == "改为返回" and len(s.engine.inputs) == 2

    asyncio.run(go())


@pytest.mark.parametrize("tag", ["focus", "stale", "blocked", "invalid", "repeat", "user", "unknown"])
def test_refusal_uses_new_frame_and_only_fixed_feedback(model, tmp_path, tag):
    async def go():
        s, metrics = await after_input(model, tmp_path, "key!win,s")
        s._control(now(), dict(error=tag + ": 私密错误 <|im_start|>", act=1))
        assert selected(s, 0) == (False, None)
        s.frame(pic(1))
        assert selected(s, 1) == (True, s.latest)
        await s.turn(s.latest)
        stamp = s.ctx.turns[-1].stamp
        assert model.FEEDBACK.get(tag, model.FEEDBACK["blocked"]) in stamp
        assert "私密" not in str([stamp, s.errors, s.link.events, metrics])
        assert all(e["turn"]["stamp"] == "" for e in s.link.events
                   if isinstance(e, dict) and "turn" in e)

    asyncio.run(go())


def test_stop_cancels_pending_confirmations(model, tmp_path):
    async def go():
        s, _ = await after_input(model, tmp_path, "key!win,s")
        s._control(now(), dict(stop=True))
        s.frame(pic(1))
        assert selected(s, 5000) == (False, None)
        assert not any("stuck" in x for x in s.link.events)
        assert s.stopped and len(s.engine.inputs) == 1

    asyncio.run(go())


def test_run_recovers_after_resync_using_new_frame_once(model, tmp_path):
    async def go():
        s, metrics = await after_input(model, tmp_path, "key!win,r")
        s.need_at -= 1550
        s.frame(pic(1))
        send = s.link.send

        def respond(kind, data):
            send(kind, data)
            if kind == wire.LOG and "resync" in json.loads(data):
                s.loop.call_soon(s._control, now(), dict(did=1, done=2))
                s.loop.call_soon(s.frame, pic(2, view=2))
            elif kind == wire.LOG and "turn" in json.loads(data):
                s.closed = True

        s.link.send = respond
        await asyncio.wait_for(s.run(), 1)
        assert s.resting and len(s.engine.inputs) == 2
        assert [x[1] for x in s.acts] == [0, 2]
        assert [k for k, _ in metrics if k.startswith("receipt_")] == ["receipt_resync"]

    asyncio.run(go())


def test_no_source_view_still_requires_ack_but_skips_image_difference(model, tmp_path):
    async def go():
        s, _ = await after_input(model, tmp_path, "noop!")
        s.engine.outputs = [["key!enter»"]]
        s._say(now(), 0, "继续")
        assert selected(s, 0) == (True, None)
        await s.turn(None)
        s.frame(pic(2))
        assert selected(s, 5) == (False, None)
        s._control(now(), dict(did=2, done=2))
        assert selected(s, 10) == (True, s.latest)

    asyncio.run(go())


def test_changed_frame_respects_client_settle_interval(model, tmp_path):
    async def go():
        s, _ = await after_input(model, tmp_path, "key!enter")
        s.hold = s.need_at + 800
        s._control(now(), dict(did=1, done=1))
        s.frame(pic(1, view=2))
        assert selected(s, 799) == (False, None)
        assert selected(s, 800) == (True, s.latest)

    asyncio.run(go())


def test_idle_speech_notifies_panel_before_waiting_for_capture(model, tmp_path):
    async def go():
        engine, link = Engine(), Link()
        engine.outputs = [["key!win,r»"]]
        s = model.Session(engine, link, lambda *a, **kw: None, model.options(tmp_path))
        s.frame(pic(0))
        s._control(now(), dict(stop=True))
        s.heard(dict(sentence="新任务", last=120, end=320))
        assert link.events[-1]["heard"] == "新任务"
        assert s._select_turn(s.latest, now(), s.fresh(s.latest)) == (False, None)
        p = pic(1)
        p.acted, p.t = 0, 319
        s.frame(p)
        assert s._select_turn(s.latest, now(), s.fresh(s.latest)) == (False, None)
        assert not engine.inputs
        p.n, p.t = 2, 320
        s.frame(p)
        assert s._select_turn(s.latest, now(), s.fresh(s.latest)) == (True, s.latest)
        await s.turn(s.latest)
        assert s.acts[0][1] == 2 and len(engine.inputs) == 1
        assert s.ctx.turns[-1].say == "新任务"

    asyncio.run(go())


@pytest.mark.parametrize("explicit_stop", [False, True])
def test_idle_speech_without_images_is_bounded_and_cancellable(model, tmp_path, explicit_stop):
    async def go():
        s = model.Session(Engine(), Link(), lambda *a, **kw: None, model.options(tmp_path))
        s.heard(dict(sentence="第一句", last=10, end=210))
        start = s.speech_at
        s.heard(dict(sentence="第二句", last=300, end=500))
        assert s.speech_end == 500 and s.speech_at == start
        for elapsed in (20, 1510, 2020):
            assert s._select_turn(None, start + elapsed, False) == (False, None)
        assert [x["resync"] for x in s.link.events if "resync" in x] == [0]
        if explicit_stop:
            s._control(now(), dict(stop=True))
        assert s._select_turn(None, start + 3010, False) == (False, None)
        assert s.stopped and s.resting and not s.said and not s.sentences
        assert sum("stuck" in e for e in s.link.events) == int(not explicit_stop)
        assert not s.engine.inputs

    asyncio.run(go())


@pytest.mark.parametrize("second_stop", [False, True])
def test_stop_while_prefilling_preserves_only_subsequent_commands(model, tmp_path, second_stop):
    async def go():
        engine = Engine()
        engine.outputs = [["click!2,3»"], ['done!"ok"»']]
        s = model.Session(engine, Link(), lambda *a, **kw: None, model.options(tmp_path))
        s.frame(pic(0))
        s._say(now(), 0, "旧任务")

        def interrupt():
            s._control(now(), dict(stop=True))
            s.heard(dict(sentence="新语音", last=1, end=2))
            if second_stop:
                s._control(now(), dict(stop=True))
            s._say(now(), 3, "新文字")

        asyncio.get_running_loop().call_soon(interrupt)
        await s.turn(s.latest)
        assert len(engine.inputs) == 1 and s.n == 1
        expected = ["新文字"] if second_stop else ["新语音", "新文字"]
        assert s.said == expected and not s.deferred
        s.frame(pic(3, view=2))
        assert selected(s, 50) == (True, s.latest)
        await s.turn(s.latest)
        assert s.ctx.turns[-1].say == " ".join(expected)
        assert s.acts[-1][:3] == [2, 3, True]

    asyncio.run(go())


@pytest.mark.parametrize("early", [True, False])
@pytest.mark.parametrize("ending", ["done", "fail", "answer"])
def test_stale_terminal_reobserves_once_with_newer_source(model, tmp_path, early, ending):
    async def go():
        engine, link, metrics = Engine(), Link(), []
        engine.outputs = [[ending + '!"ok"»'], ["click!3,5»"]]
        s = model.Session(engine, link, lambda k, **kw: metrics.append(k), model.options(tmp_path))
        s.frame(pic(0))
        s._say(now(), 0, "检查结果")
        refusal = dict(error="stale: skipped", act=1)
        send = link.send

        def respond(kind, data):
            send(kind, data)
            if early and kind == wire.TOKENS and s.n == 1 and 1 not in s.errors:
                s._control(now(), refusal)

        link.send = respond
        await s.turn(s.latest)
        if not early:
            assert s.resting
            s._control(now(), refusal)
        assert not s.resting and selected(s, 10) == (False, None)
        s.frame(pic(1, view=2))
        assert selected(s, 25) == (True, s.latest)
        await s.turn(s.latest)
        assert metrics.count("terminal_reobserve") == 1
        assert s.acts[-1][:3] == [2, 1, True]

    asyncio.run(go())


def test_late_stale_terminal_cannot_restart_after_stop(model, tmp_path):
    async def go():
        s, metrics = await after_input(model, tmp_path, 'done!"ok"')
        s._control(now(), dict(stop=True))
        s._control(now(), dict(error="stale: skipped", act=1))
        s.frame(pic(1))
        assert selected(s, 3500) == (False, None)
        assert not any(k == "terminal_reobserve" for k, _ in metrics)

    asyncio.run(go())


def test_tab_hints_require_execution_and_allow_intervening_noops(model, tmp_path):
    async def go():
        s, _ = await after_input(model, tmp_path, "key!tab")
        s.frame(pic(1))
        assert "Tab was sent" not in s.stamp(s.latest)
        s._control(now(), dict(did=1, done=1))
        assert "Tab was sent" in s.stamp(s.latest)
        s._control(now(), dict(error="focus: changed", act=1))
        assert "Tab was sent" not in s.stamp(s.latest)

        s, metrics = await after_input(model, tmp_path, "key!alt,tab")
        s.engine.outputs = [["noop!»"], ["key!alt,tab»"]]
        s._control(now(), dict(did=1, done=1))
        for n in (1, 2):
            s.frame(pic(n, view=n+1))
            await s.turn(s.latest)
        s.frame(pic(3, view=4))
        assert "已按两次 Alt+Tab" not in s.stamp(s.latest)
        s._control(now(), dict(did=3, done=3))
        assert "已按两次 Alt+Tab" in s.stamp(s.latest)
        s._control(now(), dict(error="stale: changed", act=1))
        assert "已按两次 Alt+Tab" not in s.stamp(s.latest)
        assert "tab" not in str(metrics).lower()

    asyncio.run(go())


@pytest.mark.parametrize("key", ["tab", "alt,tab"])
@pytest.mark.parametrize("boundary", ["stop", "say", "heard"])
def test_focus_advice_stays_with_its_task(model, tmp_path, key, boundary):
    async def go():
        s, _ = await after_input(model, tmp_path, "key!" + key)
        s._control(now(), dict(did=1, done=2))
        s.frame(pic(1))
        assert not s._focus_hint(s.latest)
        s.frame(pic(2))
        assert ("before this screenshot" if key == "tab" else "已按一次") in s._focus_hint(s.latest)
        if boundary == "stop":
            s._control(now(), dict(stop=True))
        elif boundary == "say":
            s._say(now(), 2, "新指令")
        else:
            s.heard(dict(sentence="新语音", last=1, end=2))
        assert not s._focus_hint(s.latest)

    asyncio.run(go())


def test_click_hint_requires_receipt_changed_view_and_same_instruction(model, tmp_path):
    async def go():
        s, _ = await after_input(model, tmp_path, "click!20,10")
        s.frame(pic(1, view=2))
        assert not s._focus_hint(s.latest)
        s._control(now(), dict(did=1, done=2))
        assert not s._focus_hint(s.latest)
        s.frame(pic(2, view=s.source_view))
        assert not s._focus_hint(s.latest)
        s.frame(pic(3, view=3))
        assert "已单击一次" in s._focus_hint(s.latest)
        s.heard(dict(sentence="新指令", last=3, end=4))
        assert not s._focus_hint(s.latest)

    asyncio.run(go())


def test_switch_keeps_native_source_in_history_slot_then_releases_it(model, tmp_path):
    async def go():
        s, _ = await after_input(model, tmp_path, "key!alt,tab")
        s.engine.outputs = [["key!alt,tab»"], ["click!1,2»"], ["key!tab»"], ['done!"ok"»']]
        first = s.ctx.turns[0]
        assert first.frame is not first.small
        assert first.frame.raw is first.small.raw and first.frame.item is first.small.item
        assert first.frame.ident == first.small.ident
        for n in range(1, 5):
            s._control(now(), dict(did=n, done=n))
            s.frame(pic(n, view=n+1))
            await s.turn(s.latest)
            current = s.engine.inputs[n]
            previous, image = current["multi_modal_data"]["image"]
            assert image.size == (64, 32)
            if n <= 2:
                assert previous.size == (64, 32)
                assert previous is s.engine.inputs[n-1]["multi_modal_data"]["image"][-1]
                assert current["multi_modal_uuids"]["image"][0] == (
                    s.engine.inputs[n-1]["multi_modal_uuids"]["image"][-1])
            else:
                assert previous.size == (448, 256)
        assert "从当前图读清" in s.ctx.turns[1].stamp
        assert "上一张来源图" in s.ctx.turns[2].stamp
        assert "禁止再次往返" in s.ctx.turns[2].stamp
        assert all(x.frame.raw is None and x.frame.item is None and x.small is None
                   for x in s.ctx.turns[:2])
        assert len(s.engine.inputs) == 5

    asyncio.run(go())


def test_switch_does_not_enable_disabled_thumbnails_or_add_images(model, tmp_path):
    async def go():
        engine = Engine()
        engine.outputs = [["key!alt,tab»"], ['done!"ok"»']]
        s = model.Session(engine, Link(), lambda *a, **kw: None,
                          dict(model.options(tmp_path), small=[], shots=1))
        s._say(now(), 0, "切换")
        for n in range(2):
            s.frame(pic(n, view=n+1))
            await s.turn(s.latest)
        assert all(t.small is None for t in s.ctx.turns)
        assert [len(p["multi_modal_data"]["image"]) for p in engine.inputs] == [1, 1]

    asyncio.run(go())


@pytest.mark.parametrize("next_entry", ["heard", "say"])
@pytest.mark.parametrize("status", ["done", "answer", "fail"])
def test_instruction_during_terminal_survives_subsequent_nonterminal_turn(model, tmp_path, next_entry, status):
    async def go():
        engine, link = Engine(), Link()
        engine.outputs = [[status + '!"first"»'], ["click!5,7»"], ['done!"second"»']]
        s = model.Session(engine, link, lambda *a, **kw: None, model.options(tmp_path))
        s.frame(pic(0))
        s._say(now(), 0, "first")
        emit = link.send
        issued = False

        def overlap(kind, data):
            nonlocal issued
            emit(kind, data)
            if kind == wire.TOKENS and not issued:
                issued = True
                if next_entry == "heard":
                    s.heard(dict(sentence="second", last=1, end=2))
                else:
                    s._say(now(), 2, "second")

        link.send = overlap
        await s.turn(s.latest)
        assert s.said == ["second"] and s.active
        s.frame(pic(2, view=2))
        await s.turn(s.latest)
        assert s.ctx.turns[-1].say == "second" and not s.said and s.active
        assert s.acts[-1][3] == "«click!5,7»"
        s._control(now(), dict(did=2, done=3))
        s.frame(pic(3, view=3))
        assert selected(s, 4000) == (True, s.latest)
        await s.turn(s.latest)
        assert not s.active and len(engine.inputs) == 3
        assert not s.stopped

    asyncio.run(go())
