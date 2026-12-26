"""Run FlashCUA over liblivenet on a trusted network. See server/README.md."""
import argparse
import asyncio
import contextlib
import json
import os
import signal
import threading
from pathlib import Path

from .connection import connected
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
        readiness = dict(mode=mode, pid=os.getpid(), port=a.port, startup_ms=round(now() - start))
        ready.write_text(json.dumps(readiness), encoding="utf-8")
        print("ready", json.dumps(readiness), flush=True)
        task = None
        check_at = 0
        try:
            while True:
                link = await asyncio.to_thread(net.accept, listener, 200)
                if task and (link or task.done()):
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    active.unlink(missing_ok=True)
                    task = None
                if link:
                    task = asyncio.create_task(connected(link, a.run, factory))
                if link or now() >= check_at:
                    check_at = now() + 5000
                    if task:
                        active.touch()
                    if getattr(factory, "check_health", None):
                        await factory.check_health()
        finally:
            ready.unlink(missing_ok=True)
            active.unlink(missing_ok=True)
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


async def main():
    if os.name != "nt":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    await serve(arguments())


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt, asyncio.CancelledError):
        asyncio.run(main())
