"""A bounded loopback delay line for the disposable TLS service in team_links.

Unmodified TCP byte order. No TLS termination, packet inspection or recording.
The target is always a test server on 127.0.0.1. No command-line proxy.
"""
import asyncio
from dataclasses import dataclass
import socket
import threading
import time
from urllib.parse import urlsplit


HOST = "127.0.0.1"
CHUNK = 16 * 1024
DEPTH = 8


@dataclass(frozen=True)
class Profile:
    one_way_ms: int
    jitter_ms: int
    kib_per_s: int

    def __post_init__(self):
        if not (0 <= self.jitter_ms <= self.one_way_ms <= 500 and self.kib_per_s >= 64):
            raise ValueError("invalid local delay profile")


class Schedule:
    """Serialize at the specified rate, pipeline propagation, never reorder bytes."""
    def __init__(self, profile):
        self.p = profile
        self.free = self.last = 0
        self.records = 0

    def plan(self, stamp, size):
        skew = (0, 1, -1, 0, -1, 1)[self.records % 6]
        self.records += 1
        self.free = max(stamp, self.free) + size/(self.p.kib_per_s*1024)
        latency = self.p.one_way_ms + skew*self.p.jitter_ms
        self.last = max(self.last, self.free + latency/1000)
        return self.last


class Link:
    """Run one delay profile in each direction for a set of local test clients."""
    def __init__(self, gateway, profile):
        target = urlsplit(gateway)
        if (target.hostname != HOST or target.scheme != "https" or not target.port
                or gateway != f"https://{HOST}:{target.port}"):
            raise ValueError("expected the temporary local gateway")
        self.port, self.profile = target.port, profile
        self.online = threading.Event()
        self.thread = threading.Thread(target=self._run, name="test-link", daemon=True)
        self.connections = set()
        self.error = None
        self.hold = None
        self.counts = {key: dict(bytes=0, segments=0, delayed=0, max_depth=0,
                                 max_ms=0., max_blocked_ms=0.) for key in ("up", "down")}

    def __enter__(self):
        self.thread.start()
        if not self.online.wait(5) or self.error:
            raise RuntimeError("could not start loopback delay test") from self.error
        return self

    def __exit__(self, *exc):
        if self.thread.is_alive():
            self.loop.call_soon_threadsafe(self.stop.set)
            self.thread.join(5)
        if self.thread.is_alive() or self.error:
            raise RuntimeError("loopback delay line did not exit cleanly") from self.error

    def pause(self, direction, start, seconds):
        if direction not in self.counts or not 0 < seconds <= 3:
            raise ValueError("invalid test interruption")
        self.hold = direction, start, start+seconds

    def _run(self):
        try:
            asyncio.run(self._serve())
        except Exception as e:
            self.error = e
        finally:
            self.online.set()

    async def _serve(self):
        self.loop, self.stop = asyncio.get_running_loop(), asyncio.Event()
        server = await asyncio.start_server(self._connection, HOST, 0, family=socket.AF_INET)
        async with server:
            self.url = f"https://{HOST}:{server.sockets[0].getsockname()[1]}"
            self.online.set()
            await self.stop.wait()
        await cancel(self.connections.copy())

    async def _connection(self, reader, writer):
        task = asyncio.current_task()
        other = None
        self.connections.add(task)
        try:
            remote, other = await asyncio.open_connection(HOST, self.port)
            await both(self._pump("up", reader, other), self._pump("down", remote, writer))
        except (ConnectionError, OSError):
            pass  # Either end may already have shut down the test tunnel.
        except Exception as e:
            self.error = e
        finally:
            writer.close()
            if other:
                other.close()
            self.connections.discard(task)

    async def _pump(self, name, reader, writer):
        stats = self.counts[name]
        channel = asyncio.Queue(maxsize=DEPTH)
        plan = Schedule(self.profile)

        async def ingest():
            while data := await reader.read(CHUNK):
                received = time.monotonic()
                await channel.put((received, plan.plan(received, len(data)), data))
                stats["max_depth"] = max(stats["max_depth"], channel.qsize())
            await channel.put(None)

        async def deliver():
            while item := await channel.get():
                received, due, data = item
                await asyncio.sleep(max(0, due-time.monotonic()))
                h = self.hold
                now = time.monotonic()
                if h and h[0] == name and h[1] <= now < h[2]:
                    stats["delayed"] += 1
                    await asyncio.sleep(h[2]-now)
                    stats["max_blocked_ms"] = max(stats["max_blocked_ms"], round((time.monotonic()-now)*1000, 3))
                writer.write(data)
                await writer.drain()
                stats["bytes"] += len(data)
                stats["segments"] += 1
                stats["max_ms"] = max(stats["max_ms"], round((time.monotonic()-received)*1000, 3))
            if writer.can_write_eof():
                writer.write_eof()

        await both(ingest(), deliver())


async def cancel(tasks):
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def both(a, b):
    tasks = [asyncio.create_task(c) for c in (a, b)]
    try:
        await asyncio.gather(*tasks)
    finally:
        await cancel(tasks)
