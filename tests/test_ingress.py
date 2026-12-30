"""Validate thread boundaries with explicit barriers, no timing assumptions about CPU speed."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import threading

import pytest

from server import frames
from server.connection import _read, connected
from server.frames import Decoder, now, wire
from server.replay import Replay
from server.scheduler import Scheduler
from tests.test_server import Link, nop, pack


def test_dimensions_are_part_of_view_identity():
    d = Decoder(Link(), nop)
    pixels = wire.whole(bytes(128 * 64 * 3))
    a = d.parse(now(), pack(1, pixels))
    b = d.parse(now(), pack(2, pixels, w=64, h=128))
    assert a.raw == b.raw and b.view == a.view + 1


def test_discard_before_commit_has_no_side_effects():
    events = []
    link = Link()
    d = Decoder(link, lambda kind, **kw: events.append(kind))
    missing = d.decode(now(), pack(3, b"", 2))
    key = d.decode(now(), pack(4, wire.whole(bytes(128 * 64 * 3))))
    assert not events and not d.lost and d.prev is None and link.tx.empty()
    d.commit(missing)
    assert d.lost and events == ["resync"]
    assert json.loads(link.tx.get_nowait()[1])["resync"] == 3
    assert d.commit(key).n == 4
    assert d.prev.n == 4 and events == ["resync", "frame"] and not d.lost


def test_empty_heartbeat_does_not_let_fifo_head_be_overtaken():
    link = Link()
    decoder, fence = Decoder(link, nop), threading.Event()
    first = decoder.parse(now(), pack(0, wire.whole(bytes(24576))))
    for n in range(1, 201):
        link.rx.put((wire.FRAME, pack(n, b"", n-1)))
        kind, data, _ = _read(decoder, fence)
        # Between the worker returning and the loop running commit, a permit
        # may be released. The queued picture remains eligible in this gap.
        assert kind == wire.FRAME and not fence.is_set()
        assert decoder.commit(data).raw is first.raw
    link.rx.put((wire.FRAME, pack(201, b"", 199)))
    _, data, _ = _read(decoder, fence)
    assert fence.is_set() and decoder.commit(data) is None and decoder.lost


@pytest.mark.parametrize("close_early", [True, False])
def test_stalled_decode_cannot_delay_another_stop_or_publish_after_close(
        monkeypatch, tmp_path, close_early):
    hold, decoding = threading.Event(), threading.Event()
    original = frames.inflate
    main = threading.get_ident()
    workers_used = []

    def slow(body, size):
        workers_used.append((threading.get_ident(), threading.current_thread().name))
        decoding.set()
        assert hold.wait(5)
        return original(body, size)

    monkeypatch.setattr(frames, "inflate", slow)

    async def run():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        pool = Scheduler(1)
        sessions = {}

        def factory(link, record):
            def checked(kind, **fields):
                assert threading.get_ident() == main
                record(kind, **fields)

            s = sessions[link] = Replay(link, checked, ["«done!»"])
            return s

        a, b = Link(), Link()
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="test-rx") as workers:
            tasks = [asyncio.create_task(connected(peer, tmp_path, factory, scheduler=pool,
                                                   workers=workers)) for peer in (a, b)]
            try:
                for peer in (a, b):
                    assert "admission" in await peer.get(wire.LOG)
                    assert "units" in await peer.get(wire.LOG)
                a.rx.put((wire.FRAME, pack(1, wire.whole(bytes(24576)))))
                a.rx.put((wire.FRAME, pack(2, b"", 1)))
                a.rx.put((wire.CTRL, wire.ctrl(ping=111)))
                async with asyncio.timeout(2):
                    while not decoding.is_set():
                        await asyncio.sleep(.001)
                assert workers_used[0][0] != main and workers_used[0][1].startswith("test-rx")
                assert sessions[a].desktop.decoding.is_set()
                # A model turn cannot consume the old frame during a decode.
                d = sessions[a].desktop
                sessions[a].active = True
                sessions[a].latest = frames.Picture(0, 0, 128, 64, 0, now(), None, bytes(24576), 1)
                assert d.frame(now()) is None
                sessions[a].latest = None
                sessions[a].active = False
                b.rx.put((wire.CTRL, wire.ctrl(stop=True, audio_until=1)))
                b.rx.put((wire.CTRL, wire.ctrl(ping=222)))
                assert (await b.get(wire.LOG))["retired"] == 1
                assert (await b.get(wire.LOG))["pong"] == 222
                assert a.tx.empty() and sessions[a].latest is None
                if close_early:
                    tasks[0].cancel()
                    await asyncio.gather(tasks[0], return_exceptions=True)
                    assert a.closed
                hold.set()
                if not close_early:
                    assert (await a.get(wire.LOG))["pong"] == 111
                    assert sessions[a].latest.n == 2
                    assert not sessions[a].desktop.decoding.is_set()
            finally:
                hold.set()
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        assert a.closed and b.closed and not pool.pending and not pool.running
        rows = [json.loads(row) for row in (tmp_path / "events.jsonl").read_text().splitlines()]
        assert not any(e["kind"] == "failed" for e in rows)
        assert [e["frame"] for e in rows if e["kind"] == "frame"] == ([] if close_early else [1, 2])

    asyncio.run(run())


def test_optional_bridge_close_is_scoped_idempotent_and_not_in_the_log(tmp_path):
    import hashlib
    from server.connection import BridgeClosures

    async def run():
        pool = Scheduler(1)
        listener = pool.bridges = BridgeClosures()
        a, b = Link(), Link()
        markers = [hashlib.sha256(k).hexdigest() for k in (b"a"*32, b"b"*32)]

        def factory(link, record):
            return Replay(link, record, ["«done!»"])

        tasks = [asyncio.create_task(connected(peer, tmp_path, factory, scheduler=pool))
                 for peer in (a, b)]
        local = ("127.0.0.1", 29000)
        try:
            for peer, marker in zip((a, b), markers):
                assert "admission" in await peer.get(wire.LOG)
                assert "units" in await peer.get(wire.LOG)
                peer.rx.put((wire.CTRL, wire.ctrl(bridge=marker)))
                peer.rx.put((wire.CTRL, wire.ctrl(ping=1)))
                assert (await peer.get(wire.LOG))["pong"] == 1
            assert len(listener.readers) == 2
            for data in (b"", b"short", b"c"*32, markers[0].encode()):
                listener.datagram_received(data, local)
            listener.datagram_received(b"a"*32, ("192.0.2.1", 29000))
            for reader, _ in listener.readers.values():
                assert not reader.cancelling()
            listener.datagram_received(b"a"*32, local)
            listener.datagram_received(b"a"*32, local)
            await asyncio.wait_for(asyncio.gather(tasks[0], return_exceptions=True), timeout=2)
            assert a.closed and not b.closed
            assert set(listener.readers) == {markers[1]}
            listener.datagram_received(b"a"*32, local)
            b.rx.put((wire.CTRL, wire.ctrl(ping=2)))
            assert (await b.get(wire.LOG))["pong"] == 2
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        assert not listener.readers
        text = (tmp_path/"events.jsonl").read_text("utf8")
        assert all(key not in text for key in markers)
        assert text.count('"gateway_disconnect"') == 1 and '"failed"' not in text

    asyncio.run(run())


@pytest.mark.parametrize("extra", [dict(bridge=0), dict(bridge=""), dict(bridge="A"*64),
                                   dict(bridge="b"*64, say="test"), dict(bridge="b"*64)])
def test_reject_invalid_or_repeated_bridge_binding(tmp_path, extra):
    from server.connection import BridgeClosures

    async def run():
        pool = Scheduler(1)
        pool.bridges = BridgeClosures()
        link = Link()
        if extra == dict(bridge="b"*64):
            link.rx.put((wire.CTRL, wire.ctrl(bridge="a"*64)))
        link.rx.put((wire.CTRL, wire.ctrl(**extra)))
        await asyncio.wait_for(connected(link, tmp_path, lambda l,r: Replay(l, r, ["«done!»"]),
                                         scheduler=pool), timeout=2)
        assert link.closed and not pool.bridges.readers
        assert '"failed"' in (tmp_path/"events.jsonl").read_text("utf8")

    asyncio.run(run())
