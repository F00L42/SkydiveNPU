"""Exercise single-owner admission without using any real desktop or credentials."""
import asyncio
import json
import os
from pathlib import Path
import queue
import secrets
import socket
import subprocess
import sys
import time

import pytest

from server import live
from server.frames import wire
from server.replay import Replay


class Peer:
    def __init__(self):
        self.rx = queue.Queue()
        self.tx = []
        self.closed = False

    def send(self, kind, body):
        assert kind == wire.LOG
        self.tx.append(json.loads(body))

    def recv(self, timeout):
        try:
            msg = self.rx.get(timeout=timeout / 1000)
        except queue.Empty:
            return None
        if msg is None:
            raise ConnectionError
        return msg

    def ctrl(self, **fields):
        self.rx.put((wire.CTRL, wire.ctrl(**fields)))

    def rtt(self):
        return 2

    def close(self):
        self.closed = True


def factory(link, record):
    return Replay(link, record, ["«done!»"])


def test_fifo_discard_disconnected_and_limit(tmp_path):
    async def run():
        a = live.Admission(tmp_path, factory)
        owner, one, two, three, four, excess = peers = [Peer() for _ in range(6)]
        for peer in peers:
            await a.update(peer)
        assert owner.tx == [{"units": [1279, 735]}]
        assert excess.closed and excess.tx == [{"error": "queue full"}]
        for i, peer in enumerate(peers[1:5], 1):
            assert peer.tx == [{"queue": i}]
        two.rx.put(None)
        await a.update()
        assert two.closed and four.tx[-1] == {"queue": 3}
        one.ctrl(options={"units": [640, 384], "dump": True})
        one.ctrl(after_action=True, settle_ms=800)
        one.ctrl(ping=3)
        await a.update()
        assert a.owner is owner and not owner.closed
        assert a.waiters[0].initial == [{"options": {"units": [640, 384]}},
                                       {"after_action": True, "settle_ms": 800}]
        for old, granted in [(owner, one), (one, three), (three, four)]:
            old.rx.put(None)
            await asyncio.wait_for(a.task, 2)
            await a.update()
            await asyncio.sleep(0)
            assert old.closed and a.owner is granted
            assert granted.tx[-1]["units"] == ([639, 383] if granted is one else [1279, 735])
        await a.close()
        assert all(p.closed for p in peers)
        assert not (tmp_path / "active").exists()
    asyncio.run(run())
    kinds = [json.loads(line)["kind"] for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert kinds == ["connect", "disconnect"] * 4


def test_idle_owner_is_released_only_for_live_waiter(tmp_path, monkeypatch):
    clock = [1000]
    monkeypatch.setattr(live, "now", lambda: clock[0])

    async def run():
        a = live.Admission(tmp_path, factory)
        owner, check, guest = Peer(), Peer(), Peer()
        await a.update(owner)
        await asyncio.sleep(0)
        clock[0] += 125000
        await a.update()
        await a.update(check)
        clock[0] += 2200
        await a.update()
        assert a.owner is owner
        check.rx.put(None)
        await a.update(guest)
        assert check.closed and guest.tx[-1] == {"queue": 1}
        owner.ctrl(did=1)
        owner.ctrl(ping=9)
        async with asyncio.timeout(2):
            while "pong" not in owner.tx[-1]:
                await asyncio.sleep(.01)
        for _ in range(59):
            clock[0] += 2000
            guest.ctrl(ping=clock[0])
            await a.update()
            assert a.owner is owner and not owner.closed
        clock[0] += 2000
        guest.ctrl(ping=clock[0])
        await a.update()
        await asyncio.sleep(0)
        assert a.owner is guest and owner.closed
        assert owner.tx[-1] == {"error": "idle timeout"}
        assert "units" in guest.tx[-1]
        await a.close()
    asyncio.run(run())


def test_queue_timeout_and_premature_input(tmp_path, monkeypatch):
    clock = [1000]
    monkeypatch.setattr(live, "now", lambda: clock[0])

    async def run():
        a = live.Admission(tmp_path, factory)
        owner, stale = Peer(), Peer()
        await a.update(owner)
        await a.update(stale)
        await asyncio.sleep(0)
        stale.ctrl(ping=1)
        await a.update()
        clock[0] += 15500
        await a.update()
        assert stale.closed and not a.waiters
        for kind in (wire.AUDIO, wire.FRAME, wire.SAY, wire.CTRL):
            unready = Peer()
            await a.update(unready)
            unready.rx.put((kind, b"untrusted"))
            await a.update()
            assert unready.closed and not a.waiters
        assert a.owner is owner and not owner.closed
        await a.close()
    asyncio.run(run())


ROOT = Path(__file__).resolve().parents[1]
DLL = ROOT / "upstream/FlashCUA/live/net/target/release/livenet.dll"


@pytest.mark.skipif(not DLL.is_file(), reason="Windows loopback needs livenet.dll")
def test_five_clients_real_quic(tmp_path, monkeypatch):
    # A dedicated server subprocess owns the listener. Only synthetic control
    # packets are sent. No NPU, desktop, user credentials or microphone.
    monkeypatch.setenv("LIVE_KEY", secrets.token_hex(32))
    monkeypatch.setenv("LIVENET", str(DLL))
    net = wire.Net(str(DLL))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-m", "server.live", "--run", str(tmp_path),
                             "--fixed", "«done!»", "--port", str(port)], cwd=ROOT)
    links = []

    def wait(link, field):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            reply = link.recv(100)
            if reply:
                assert reply[0] == wire.LOG
                message = json.loads(reply[1])
                if field in message:
                    return message[field]
        pytest.fail(f"missing {field}")

    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / "ready").exists():
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(.05)
        for i in range(6):
            link = net.connect(f"127.0.0.1:{port}")
            links.append(link)
            if i == 0:
                assert wait(link, "units") == [1279, 735]
            elif i < 5:
                assert wait(link, "queue") == i
                link.send(wire.CTRL, wire.ctrl(options={"units": [640, 384]}))
                link.send(wire.CTRL, wire.ctrl(after_action=True, settle_ms=800))
                link.send(wire.CTRL, wire.ctrl(ping=i))
            else:
                assert wait(link, "error") == "queue full"
        for i in range(5):
            active = links[i]
            if i:
                assert wait(active, "units") == [1279, 735]
                assert wait(active, "units") == [639, 383]
            active.send(wire.CTRL, wire.ctrl(ping=90+i))
            assert wait(active, "pong") == 90+i
            active.close()
    finally:
        for link in links:
            link.close()
        proc.terminate()
        proc.wait(timeout=5)
