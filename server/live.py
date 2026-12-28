"""Run FlashCUA over liblivenet on a trusted network. See server/README.md."""
import argparse
import asyncio
import contextlib
import json
import os
import signal
import threading
from pathlib import Path

from .connection import client_options, connected
from .frames import now, wire
from .replay import Replay


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--wait-go", action="store_true", help="wait for <run>/go before model load")
    p.add_argument("--port", type=int, default=os.getenv("LIVE_PORT", "9000"))
    modes = p.add_mutually_exclusive_group(required=True)
    modes.add_argument("--fixed", help="one test RIL, e.g. «click!640,368»")
    modes.add_argument("--script", type=Path, help="JSON array of test RIL programs")
    modes.add_argument("--target-rgb", help="test window only, e.g. ff5064")
    modes.add_argument("--model", help="local Qwen4 checkpoint")
    p.add_argument("--count", type=int, default=30, help="test window target count")
    p.add_argument("engine_args", nargs=argparse.REMAINDER, help="-- followed by AsyncEngineArgs")
    a = p.parse_args(argv)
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


class Admission:
    """One active inference session. FIFO peers have no decoder or ASR stream."""
    def __init__(self, run, factory):
        self.run, self.factory = run, factory
        self.active = run / "active"
        self.owner = self.task = None
        self.waiters = []

    def touch(self):
        self.last_use = now()

    def grant(self, link, initial=()):
        self.touch()
        self.owner = link
        self.task = asyncio.create_task(connected(
            link, self.run, self.factory, initial=initial, activity=self.touch))
        self.active.touch()

    async def release(self, reason=None):
        if self.task:
            if not self.task.done():
                self.task.cancel(reason)
            # Wait for input, ASR and inference cleanup before reusing the engine.
            await asyncio.gather(self.task, return_exceptions=True)
            self.owner = self.task = None
            self.active.unlink(missing_ok=True)

    async def update(self, link=None):
        for peer in self.waiters.copy():
            try:
                if peer.poll():
                    continue
            except (ConnectionError, ValueError, TypeError, KeyError, RecursionError):
                pass
            self.waiters.remove(peer)
            await asyncio.to_thread(peer.link.close)

        if self.task and self.task.done():
            await self.release()
        # --check opens a link but never sends pings. It cannot evict an
        # idle owner. Do not expire any owner when no one else wants the slot.
        if (self.task and now() - self.last_use >= 120000
                and any(p.ping is not None and p.ping - p.joined >= 2000 for p in self.waiters)):
            await self.release("idle timeout")

        if not self.task and self.waiters:
            head = self.waiters.pop(0)
            self.grant(head.link, head.initial)
        if link:
            if not self.task:
                self.grant(link)
            elif len(self.waiters) < 4:
                self.waiters.append(Waiting(link))
            else:
                await reject(link, "queue full")
        for peer in self.waiters.copy():
            try:
                peer.report(self.waiters.index(peer) + 1)
            except ConnectionError:
                self.waiters.remove(peer)
                await asyncio.to_thread(peer.link.close)

    async def close(self):
        await self.release()
        await asyncio.gather(*(asyncio.to_thread(p.link.close) for p in self.waiters))
        self.waiters.clear()


async def serve(a):
    if not os.environ.get("LIVE_KEY", "").strip():
        raise SystemExit("Set a non-empty LIVE_KEY in the process environment.")
    lib = os.getenv("LIVENET") or os.getenv("LIVENET_LIB")
    if not lib:
        raise SystemExit("Set LIVENET to the live/net shared library.")
    net = wire.Net(lib)
    listener = net.listen(a.port)
    if not listener:
        raise SystemExit("Could not listen on LIVE_PORT")
    a.run.mkdir(mode=0o700, parents=True, exist_ok=True)
    ready, active = a.run / "ready", a.run / "active"
    ready.unlink(missing_ok=True)
    active.unlink(missing_ok=True)
    start = now()
    print(f"listening on port {a.port}", flush=True)
    async with contextlib.AsyncExitStack() as stack:
        with loading(net, listener, a.wait_go or a.model):
            if a.wait_go:
                while not (a.run / "go").exists():
                    await asyncio.sleep(.1)
            if a.model:
                from .model import load
                factory = await stack.enter_async_context(load(a))
                mode = "qwen4"
            else:
                def factory(link, record):
                    return Replay(link, record, a.script, a.target_rgb, a.count)
                mode = "replay"
        readiness = dict(mode=mode, pid=os.getpid(), port=a.port, startup_ms=round(now() - start),
                         admission="fifo-v2")
        ready.write_text(json.dumps(readiness), encoding="utf-8")
        print("ready", json.dumps(readiness), flush=True)
        admission = Admission(a.run, factory)
        check_at = 0
        try:
            while True:
                link = await asyncio.to_thread(net.accept, listener, 200)
                await admission.update(link)
                if now() >= check_at:
                    check_at = now() + 5000
                    if admission.task:
                        active.touch()
                    if getattr(factory, "check_health", None):
                        await factory.check_health()
        finally:
            ready.unlink(missing_ok=True)
            active.unlink(missing_ok=True)
            await admission.close()


async def main():
    if os.name != "nt":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    await serve(arguments())


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt, asyncio.CancelledError):
        asyncio.run(main())
