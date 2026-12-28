"""Exercise bounded concurrent admission without real desktops or credentials."""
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

from server import check_peer_capacity, connection, live
from server.asr import __main__ as asr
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


@pytest.mark.parametrize("parse", [live.arguments, asr.arguments])
def test_clients_cli_limits_and_env(monkeypatch, parse):
    monkeypatch.delenv("CLIENTS", raising=False)
    args = ["--run", "test", "--model", "q4"]
    assert parse(args).clients == 4
    for n in range(1, 6):
        monkeypatch.setenv("CLIENTS", str(n))
        assert parse(args).clients == n
    assert parse([*args, "--clients", "1"]).clients == 1
    for invalid in ("", "0", "6", "02", "1.5"):
        monkeypatch.setenv("CLIENTS", invalid)
        with pytest.raises(SystemExit):
            parse(args)
        with pytest.raises(SystemExit):
            parse([*args, "--clients", invalid])


def test_clients_cli_and_engine_args():
    args = ["--run", "test", "--model", "q4"]
    parsed = live.arguments([*args, "--clients", "5", "--", "--max-num-seqs", "5"])
    assert parsed.clients == 5 and parsed.engine_args == ["--max-num-seqs", "5"]


def test_peer_capacity_allows_text_only_and_legacy_single_client(tmp_path, monkeypatch):
    path = tmp_path / "ears.ready"
    check_peer_capacity(path, 4)
    path.write_text('{"pid":1}', encoding="utf-8")
    check_peer_capacity(path, 1)
    monkeypatch.setenv("LIVE_KEY", "synthetic")
    monkeypatch.setenv("LIVENET", "never loaded")
    args = live.arguments(["--run", str(tmp_path), "--model", "q4", "--clients", "4"])
    with pytest.raises(SystemExit, match="CLIENTS"):
        asyncio.run(live.serve(args))
    for value in (True, 2, "4", 4.0):
        path.write_text(json.dumps(dict(clients=value)), encoding="utf-8")
        with pytest.raises(SystemExit, match="CLIENTS"):
            check_peer_capacity(path, 4)
    path.write_text('{"clients":4}', encoding="utf-8")
    check_peer_capacity(path, 4)


def test_session_error_releases_only_its_slot_and_names_are_unique(tmp_path, monkeypatch):
    # Simultaneous connections must never share image or request namespaces,
    # even if their wall-clock and high-resolution timestamps match.
    monkeypatch.setattr(connection, "now", lambda: 1000)
    models = []

    def create(link, record):
        model = factory(link, record)
        model.name = "same"
        models.append(model)
        return model

    async def run():
        a = live.Admission(tmp_path, create, clients=2)
        first, second, third, fourth = [Peer() for _ in range(4)]
        for peer in (first, second, third, fourth):
            await a.update(peer)
        assert len(models) == 2
        assert third.tx == [{"queue": 1}] and fourth.tx == [{"queue": 2}]
        first.rx.put((wire.CTRL, b"invalid"))
        await asyncio.wait_for(a.task, 2)
        await a.update()
        assert first.closed and first.tx[-1]["error"].startswith("Session failed")
        assert [s.link for s in a.sessions] == [second, third]
        assert "units" in third.tx[-1] and fourth.tx[-1] == {"queue": 1}
        assert a.active.exists()
        second.ctrl(ping=99)
        third.ctrl(ping=55)
        async with asyncio.timeout(2):
            while second.tx[-1].get("pong") != 99 or third.tx[-1].get("pong") != 55:
                await asyncio.sleep(.01)
        fourth.rx.put(None)
        second.rx.put(None)
        await asyncio.wait_for(a.task, 2)
        await a.update()
        assert fourth.closed and a.active.exists() and a.owner is third
        third.rx.put(None)
        await asyncio.wait_for(a.task, 2)
        await a.update()
        assert not a.active.exists()
        await a.close()

    asyncio.run(run())
    rows = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert len({m.name for m in models}) == 3
    for m in models:
        session = [r["kind"] for r in rows if r["session"] == m.name]
        assert session[0] == "connect" and session[-1] == "disconnect"
        assert ("failed" in session) == (m is models[0])


def test_full_service_reclaims_only_longest_idle_slot_for_real_demand(tmp_path, monkeypatch):
    clock = [1000]
    monkeypatch.setattr(live, "now", lambda: clock[0])

    async def run():
        a = live.Admission(tmp_path, factory, clients=3)
        current, oldest, newer, check, guest = peers = [Peer() for _ in range(5)]
        for peer in peers[:3]:
            await a.update(peer)
            clock[0] += 1000
        clock[0] += 125000
        await a.update(check)
        clock[0] += 3000
        await a.update()
        assert not any(p.closed for p in peers)
        check.rx.put(None)
        await a.update(guest)
        current.rx.put((wire.SAY, wire.say(1, "private")))
        current.ctrl(ping=45)
        async with asyncio.timeout(2):
            while current.tx[-1].get("pong") != 45:
                await asyncio.sleep(.01)
        clock[0] += 2000
        guest.ctrl(ping=42)
        await a.update()
        assert oldest.closed and oldest.tx[-1] == {"error": "idle timeout"}
        assert [s.link for s in a.sessions] == [current, newer, guest]
        assert check.closed and "units" in guest.tx[-1]
        assert a.active.exists()
        await a.close()
        assert all(p.closed for p in peers) and not a.active.exists()

    asyncio.run(run())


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
@pytest.mark.parametrize("clients", [1, 4, 5])
def test_five_clients_real_quic(tmp_path, monkeypatch, clients):
    # A dedicated server subprocess owns the listener. Only synthetic commands
    # and blank frames are sent. No NPU, desktop, user credentials or microphone.
    monkeypatch.setenv("LIVE_KEY", secrets.token_hex(32))
    monkeypatch.setenv("LIVENET", str(DLL))
    monkeypatch.delenv("CLIENTS", raising=False)
    net = wire.Net(str(DLL))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    capacity = [] if clients == 4 else ["--clients", str(clients)]
    proc = subprocess.Popen([sys.executable, "-m", "server.live", "--run", str(tmp_path),
                             "--fixed", "«done!»", "--port", str(port), *capacity], cwd=ROOT)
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
        ready = tmp_path / "ready"
        while not ready.exists() or not ready.stat().st_size:
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(.05)
        status = json.loads(ready.read_text())
        assert status["clients"] == clients and status["admission"] == "fifo-v2"
        for i in range(clients + 5):
            link = net.connect(f"127.0.0.1:{port}")
            links.append(link)
            if i < clients:
                assert wait(link, "units") == [1279, 735]
            elif i < clients + 4:
                assert wait(link, "queue") == i - clients + 1
                link.send(wire.CTRL, wire.ctrl(options={"units": [640, 384]}))
                link.send(wire.CTRL, wire.ctrl(after_action=True, settle_ms=800))
                link.send(wire.CTRL, wire.ctrl(ping=i))
            else:
                assert wait(link, "error") == "queue full"
        # Send to every live desktop before reading any response. Frames have
        # unique numbers so misrouted responses cannot accidentally pass.
        for i, active in enumerate(links[:clients]):
            active.send(wire.SAY, wire.say(1, "test"))
            active.send(wire.FRAME, wire.frame(i, 1, wire.NONE, 32, 32, 0,
                                               wire.whole(bytes(32 * 32 * 3))))
        for i, active in enumerate(links[:clients]):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                reply = active.recv(100)
                if reply is not None and reply[0] == wire.TOKENS:
                    [(n, frame, final, action)] = wire.parse_tokens(reply[1])
                    assert (n, frame) == (1, i)
                    if final:
                        assert action == "«done!»"
                        break
            else:
                pytest.fail(f"missing reply on desktop {i}")
        for i in range(clients + 4):
            active = links[i]
            if i >= clients:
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
