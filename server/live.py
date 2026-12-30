"""Run FlashCUA over liblivenet on a trusted network. See server/README.md."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
import contextlib
import json
import os
import signal
import sys
import threading
from pathlib import Path

from . import add_clients_argument, check_peer_capacity
from .connection import BridgeClosures, client_options, connected
from .frames import now, wire
from .replay import Replay
from .scheduler import PROTOCOL, Scheduler


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--wait-go", action="store_true", help="wait for <run>/go before model load")
    p.add_argument("--port", type=int, default=os.getenv("LIVE_PORT", "9000"))
    add_clients_argument(p)
    p.add_argument("--model-seqs", type=int,
                   help="enable request FIFO with this many concurrent model turns")
    p.add_argument("--model-wait-ms", type=int, default=5000)
    modes = p.add_mutually_exclusive_group(required=True)
    modes.add_argument("--fixed", help="one test RIL, e.g. «click!640,368»")
    modes.add_argument("--script", type=Path, help="JSON array of test RIL programs")
    modes.add_argument("--target-rgb", help="test window only, e.g. ff5064")
    modes.add_argument("--model", help="local Qwen4 checkpoint")
    p.add_argument("--count", type=int, default=30, help="test window target count")
    p.add_argument("engine_args", nargs=argparse.REMAINDER, help="-- followed by AsyncEngineArgs")
    a = p.parse_args(argv)
    if a.model_seqs is None and a.clients > 5:
        p.error("legacy CLIENTS must be 1..5")
    if a.model_seqs is not None and sys.version_info < (3, 11):
        p.error("request FIFO requires Python 3.11 or later")
    if a.model_seqs is not None and not 1 <= a.model_seqs <= a.clients:
        p.error("--model-seqs must be between 1 and --clients")
    if not 1 <= a.model_wait_ms <= 60000:
        p.error("--model-wait-ms must be 1..60000")
    if not 1 <= a.port <= 65535:
        p.error("invalid port")
    if a.engine_args[:1] == ["--"]:
        a.engine_args.pop(0)
    if not a.model and a.engine_args:
        p.error("unexpected engine options")
    if a.target_rgb is not None:
        a.target_rgb = bytes.fromhex(a.target_rgb.lstrip("#"))
        if len(a.target_rgb) != 3 or a.count < 1:
            p.error("invalid target")
    if not a.model and not a.target_rgb:
        a.script = json.loads(a.script.read_text(encoding="utf-8-sig")) if a.script else [a.fixed]
        if not isinstance(a.script, list) or not a.script or not all(
                isinstance(s, str) and s.startswith("«") and s.endswith("»") for s in a.script):
            p.error("expected a non-empty JSON array of RIL programs")
    return a


@contextlib.contextmanager
def loading(net, listener, enabled):
    """Reject early links instead of executing buffered commands after warm-up."""
    if not enabled:
        yield
        return
    done = threading.Event()

    def reject():
        while not done.is_set():
            link = net.accept(listener, 100)
            if link:
                try:
                    with contextlib.suppress(ConnectionError):
                        link.send(wire.LOG, wire.ctrl(error="the model is still loading"))
                        done.wait(.1)
                finally:
                    link.close()

    worker = threading.Thread(target=reject, daemon=True)
    worker.start()
    try:
        yield
    finally:
        done.set()
        worker.join()


class Waiting:
    """Buffer handshake metadata only. Never queue a task or desktop input."""
    def __init__(self, link):
        self.link = link
        self.joined = now()
        self.ping = None
        self.reported = self.position = 0
        self.initial = []

    def report(self, position):
        if self.position != position or now() - self.reported >= 2000:
            self.link.send(wire.LOG, wire.ctrl(queue=position))
            self.position, self.reported = position, now()

    def poll(self):
        # recv(0) is nonblocking in liblivenet. Bound each poll so a noisy
        # peer cannot starve the current session or leave a pre-grant backlog.
        for _ in range(32):
            msg = self.link.recv(0)
            if msg is None:
                return now() - (self.ping or self.joined) < 15000
            kind, data = msg
            if kind != wire.CTRL or len(data) > 8192:
                return False
            m = json.loads(data)
            if not isinstance(m, dict):
                return False
            if m.keys() == {"ping"}:
                self.ping = now()
            elif len(self.initial) < 2 and m.keys() == {"options"}:
                self.initial.append(dict(options=client_options(m["options"])))
            elif len(self.initial) < 2 and m.keys() == {"after_action", "settle_ms"}:
                self.initial.append(m)
            else:
                return False
        return False


async def reject(link, message):
    try:
        with contextlib.suppress(ConnectionError):
            link.send(wire.LOG, wire.ctrl(error=message))
            await asyncio.sleep(.15)
    finally:
        await asyncio.to_thread(link.close)


class Active:
    """Only activity from this desktop can renew its own slot."""
    def __init__(self, link, run, factory, initial, scheduler, workers):
        self.link = link
        self.touch()
        self.task = asyncio.create_task(connected(
            link, run, factory, initial=initial, activity=self.touch, scheduler=scheduler,
            workers=workers))

    def touch(self):
        self.last_use = now()


class Admission:
    """Bounded online desktops, with connection queueing on legacy servers only."""
    def __init__(self, run, factory, clients=1, *, scheduler=None, workers=None):
        limit = 16 if scheduler else 5
        if type(clients) is not int or not 1 <= clients <= limit:
            raise ValueError(f"clients must be in 1..{limit}")
        self.scheduler = scheduler
        self.workers = workers
        self.run, self.factory, self.clients = run, factory, clients
        self.active = run / "active"
        self.sessions, self.waiters = [], []

    @property
    def owner(self):
        return self.sessions[0].link if self.sessions else None

    @property
    def task(self):
        return self.sessions[0].task if self.sessions else None

    async def grant(self, link, initial=()):
        self.sessions.append(Active(link, self.run, self.factory, initial, self.scheduler,
                                    self.workers))
        self.active.touch()
        # Enter connected's cleanup block before shutdown can cancel this slot.
        await asyncio.sleep(0)

    async def retire(self, slots, reason=None):
        if not slots:
            return
        for slot in slots:
            if not slot.task.done():
                slot.task.cancel(reason)
        # Never reuse a slot until its input, ASR and generation have stopped.
        await asyncio.gather(*(s.task for s in slots), return_exceptions=True)
        for slot in slots:
            self.sessions.remove(slot)

    async def promote(self):
        while self.waiters and len(self.sessions) < self.clients:
            head = self.waiters.pop(0)
            await self.grant(head.link, head.initial)

    async def update(self, link=None):
        occupied = bool(self.sessions)
        for peer in self.waiters.copy():
            try:
                if peer.poll():
                    continue
            except (ConnectionError, ValueError, TypeError, KeyError, RecursionError):
                pass
            self.waiters.remove(peer)
            await asyncio.to_thread(peer.link.close)

        await self.retire([s for s in self.sessions if s.task.done()])
        await self.promote()
        # --check never sends a heartbeat. Only reclaim for actual FIFO
        # demand after filling all unoccupied slots, longest idle first.
        demand = 0
        for peer in self.waiters:
            if peer.ping is None or peer.ping - peer.joined < 2000:
                break
            demand += 1
        if demand and all(not s.task.done() for s in self.sessions):
            cutoff = now() - 120000
            idle = sorted((s for s in self.sessions if s.last_use <= cutoff),
                          key=lambda s: s.last_use)
            await self.retire(idle[:demand], "idle timeout")
            await self.promote()
        if link:
            if len(self.sessions) < self.clients:
                await self.grant(link)
            elif self.scheduler:
                await reject(link, "online full")
            elif len(self.waiters) < 4:
                self.waiters.append(Waiting(link))
            else:
                await reject(link, "queue full")
        if occupied and not self.sessions:
            self.active.unlink(missing_ok=True)
        for peer in self.waiters.copy():
            try:
                peer.report(self.waiters.index(peer) + 1)
            except ConnectionError:
                self.waiters.remove(peer)
                await asyncio.to_thread(peer.link.close)

    async def close(self):
        await self.retire(self.sessions.copy())
        self.active.unlink(missing_ok=True)
        await asyncio.gather(*(asyncio.to_thread(p.link.close) for p in self.waiters))
        self.waiters.clear()


def publish(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def probe_size(run):
    try:
        return (run / "probes.jsonl").stat().st_size
    except FileNotFoundError:
        return 0


async def serve(a, *, replay_factory=None):
    if not os.environ.get("LIVE_KEY", "").strip():
        raise SystemExit("Set a non-empty LIVE_KEY in the process environment.")
    lib = os.getenv("LIVENET") or os.getenv("LIVENET_LIB")
    if not lib:
        raise SystemExit("Set LIVENET to the live/net shared library.")
    if a.model:
        check_peer_capacity(a.run / "ears.ready", a.clients,
                            request_fifo=a.model_seqs is not None)
    net = wire.Net(lib)
    listener = net.listen(a.port)
    if not listener:
        raise SystemExit("Could not listen on LIVE_PORT")
    a.run.mkdir(mode=0o700, parents=True, exist_ok=True)
    ready, active, state = a.run / "ready", a.run / "active", a.run / "state.json"
    ready.unlink(missing_ok=True)
    active.unlink(missing_ok=True)
    state.unlink(missing_ok=True)
    start = now()
    print(f"listening on port {a.port}", flush=True)
    async with contextlib.AsyncExitStack() as stack:
        with loading(net, listener, a.wait_go or a.model):
            if a.wait_go:
                while not (a.run / "go").exists():
                    await asyncio.sleep(.1)
            if a.model:
                from .model import load
                probe_start = probe_size(a.run)
                factory = await stack.enter_async_context(load(a))
                mode = "qwen4"
            else:
                def factory(link, record):
                    return Replay(link, record, a.script, a.target_rgb, a.count)
                if replay_factory is not None:
                    factory = replay_factory
                mode = "replay"
        readiness = dict(mode=mode, pid=os.getpid(), port=a.port, startup_ms=round(now() - start),
                         admission="fifo-v2", clients=a.clients)
        scheduler = None
        if a.model_seqs is not None:
            scheduler = Scheduler(a.model_seqs, a.model_wait_ms)
            instance = scheduler.instance_id
            readiness.update(admission=PROTOCOL, online_limit=a.clients,
                             model_seqs=a.model_seqs, model_wait_ms=a.model_wait_ms,
                             instance_id=instance)
            # Same-host TEAM gateway only. If local UDP is unavailable use
            # the normal QUIC disconnect path and do not advertise a port.
            with contextlib.suppress(OSError):
                stream, bridges = await asyncio.get_running_loop().create_datagram_endpoint(
                    BridgeClosures, local_addr=("127.0.0.1", 0))
                stack.callback(stream.close)
                scheduler.bridges = bridges
                readiness["gateway_close_port"] = stream.get_extra_info("sockname")[1]
            if a.model:
                # The probe log is append-only. Bound the gate to bytes
                # written during this load, even on a reused run directory.
                readiness.update(probe_start=probe_start, probe_end=probe_size(a.run))
            publish(state, dict(instance_id=instance, online=0, model_active=0, model_waiters=0))
        # Each idle link may block for 100 ms. Keep accept, close and other
        # default-executor users responsive even on small CPU hosts.
        workers = stack.enter_context(ThreadPoolExecutor(
            max_workers=a.clients, thread_name_prefix="live-rx"))
        admission = Admission(a.run, factory, a.clients, scheduler=scheduler, workers=workers)
        publish(ready, readiness)
        print("ready", json.dumps(readiness), flush=True)
        check_at = state_at = 0
        online = 0
        try:
            while True:
                link = await asyncio.to_thread(net.accept, listener, 200)
                await admission.update(link)
                if scheduler and scheduler.failed:
                    raise RuntimeError("Model stream cleanup failed. Restart the engine.")
                if scheduler and (now() >= state_at or online != len(admission.sessions)):
                    # A Windows reader can briefly deny a rename. Retry on
                    # the next tick without disconnecting established users.
                    with contextlib.suppress(PermissionError):
                        publish(state, dict(instance_id=instance, online=len(admission.sessions),
                                            model_active=len(scheduler.running),
                                            model_waiters=sum(scheduler.pending.values())))
                        online = len(admission.sessions)
                        state_at = now() + 1000
                if now() >= check_at:
                    check_at = now() + 5000
                    if admission.sessions:
                        active.touch()
                    if getattr(factory, "check_health", None):
                        await factory.check_health()
        finally:
            ready.unlink(missing_ok=True)
            state.unlink(missing_ok=True)
            await admission.close()


async def main():
    if os.name != "nt":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    await serve(arguments())


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt, asyncio.CancelledError):
        asyncio.run(main())
