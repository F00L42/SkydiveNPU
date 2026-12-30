"""Exercise ASR queue bounds and data lifetime without loading a model."""
import asyncio
from contextlib import closing
import gc
import json
import threading
import time
from unittest.mock import Mock
import weakref

import numpy as np

from server.asr.worker import RecognizerWorker, Voice
from server.connection import Ears
from tests.test_server import Link


class Engine:
    stride = 512
    device = "cpu"
    chunk = [0, 8, 4]

    def warm(self):
        pass

    def peak(self):
        return 0

    def generate(self, pcm, cache, final):
        return "test"


def wait(condition):
    limit = time.perf_counter() + 3
    while not condition():
        assert time.perf_counter() < limit
        time.sleep(.001)


def test_final_releases_pcm_and_cache_without_waiting_for_next_user():
    class Cache(dict):
        pass

    events = []
    with closing(RecognizerWorker(Engine)) as worker:
        v = Voice(worker, lambda **e: events.append(e))
        pcm, cache = np.ones(512), Cache()
        refs = weakref.ref(pcm), weakref.ref(cache)
        v.submit(pcm, cache, [], True, 1, 2)
        del pcm, cache
        wait(lambda: v.outbox)
        worker.deliver()
        gc.collect()
        assert all(ref() is None for ref in refs)
        assert events[-1]["sentence"] == "test"
        timing = events[0]["timing"]
        assert set(timing) == {"queue_ms", "run_ms", "deliver_ms", "final"}
        assert timing["final"] is True and min(timing.values()) >= 0
        assert "timing" not in events[-1]


def test_selector_stall_drops_backlog_only_for_affected_peer():
    a, b = [], []
    with closing(RecognizerWorker(Engine)) as worker:
        v = Voice(worker, lambda **e: a.append(e))
        other = Voice(worker, lambda **e: b.append(e))
        for i in range(worker.max_results):
            v.submit(np.ones(512), {}, [], True, 0, 1)
            wait(lambda: len(v.outbox) == i+1)
        assert list(worker.results) == [v]
        cache = {}
        v.submit(np.ones(512), cache, [], False, 2, 3)
        wait(lambda: v.failed)
        assert len(v.outbox) == 1 and not v.jobs
        other.submit(np.ones(512), {}, [], True, 4, 5)
        wait(lambda: other.outbox)
        worker.deliver()
        assert a == [dict(busy=True)]
        assert b[-1]["sentence"] == "test" and not worker.results
        v.submit(np.ones(512), cache, [], True, 6, 7)
        assert not v.jobs and not v.outbox
        v.submit(np.ones(512), {}, [], True, 8, 9)
        wait(lambda: v.outbox)
        worker.deliver()
        assert a[-1]["sentence"] == "test" and a[-1]["end"] == 9


def test_asr_failure_stops_tail_before_selector_and_invalidates_pending_result():
    started, release = threading.Event(), threading.Event()
    calls = []

    class Broken(Engine):
        def generate(self, pcm, cache, final):
            calls.append(final)
            started.set()
            assert release.wait(2)
            raise RuntimeError("no transcription")

    events = []
    with closing(RecognizerWorker(Broken)) as worker:
        v = Voice(worker, lambda **e: events.append(e))
        cache = {}
        v.submit(np.ones(512), cache, [], False, 0, 1)
        try:
            assert started.wait(2)
            v.submit(np.ones(512), cache, [], True, 2, 3)
        finally:
            release.set()
        wait(lambda: v.failed)
        assert calls == [False] and not v.jobs
        v.invalidate()
        worker.deliver()
        assert not events and not worker.ready and not worker.results


def test_slow_delivery_cannot_turn_an_expired_sentence_into_a_command(monkeypatch):
    events = []
    clock = [0]
    monkeypatch.setattr("server.asr.worker.ms", lambda: clock[0])
    with closing(RecognizerWorker(Engine, wait_ms=1200)) as worker:
        v = Voice(worker, lambda **e: events.append(e))
        v.submit(np.ones(512), {}, [], True, 0, 1)
        wait(lambda: v.outbox)
        clock[0] += 1201
        worker.deliver()
        assert events == [dict(busy=True)] and not worker.results


def test_ears_records_only_numeric_worker_timings(tmp_path):
    async def run():
        session = Mock(link=Link())
        desk = Mock(retiring=False)
        ears = Ears(tmp_path, session, desk)
        reader = asyncio.StreamReader()
        timing = dict(queue_ms=0., run_ms=12, deliver_ms=.25, final=False)
        for detail in (dict(timing, extra="secret"), dict(timing, run_ms="secret")):
            reader.feed_data(json.dumps(dict(words="private", timing=detail)).encode() + b"\n")
        reader.feed_data(json.dumps(dict(timing=timing)).encode() + b"\n")
        reader.feed_eof()
        await ears.read(reader)
        assert session.record.call_count == 2
        session.record.assert_called_with("asr_chunk", **timing)
        for _ in range(2):
            _, payload = session.link.tx.get_nowait()
            assert json.loads(payload) == dict(words="private")
        assert session.link.tx.empty()
    asyncio.run(run())
