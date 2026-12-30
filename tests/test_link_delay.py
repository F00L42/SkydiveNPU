"""Loopback only. A test pause may change timing, never the bytes or order."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import socket
import time

import pytest

from bench.link_delay import DEPTH, HOST, Link, Profile, Schedule


def test_latency_is_pipelined_and_jitter_never_reorders_bytes():
    p = Schedule(Profile(50, 10, 1000))
    assert p.plan(10, 1024) == pytest.approx(10.051)
    assert p.plan(10, 2048) == pytest.approx(10.063)
    assert p.plan(10.001, 1024) == pytest.approx(10.063)
    assert p.plan(11, 2048) == pytest.approx(11.052)


@pytest.mark.parametrize("address", ["http://127.0.0.1:123", "https://127.0.0.1", "https://localhost:443",
                                     "https://user@127.0.0.1:10", "https://192.0.2.1:8000"])
def test_only_disposable_local_destination(address):
    with pytest.raises(ValueError):
        Link(address, Profile(0, 0, 999))


@contextmanager
def echo():
    def serve():
        sock, _ = s.accept()
        with sock:
            sock.settimeout(5)
            while data := sock.recv(65536):
                sock.sendall(data)

    with socket.socket() as s:
        s.bind((HOST, 0))
        s.listen()
        s.settimeout(5)
        with ThreadPoolExecutor(max_workers=1) as workers:
            task = workers.submit(serve)
            yield f"https://{HOST}:{s.getsockname()[1]}"
            task.result(timeout=5)


def test_byte_stream_and_directional_pause():
    with echo() as url, Link(url, Profile(5, 1, 8192)) as link:
        link.pause("down", time.monotonic(), .2)
        with socket.create_connection((HOST, int(link.url.rsplit(":", 1)[1])), timeout=5) as conn:
            data = bytes(range(256))*1024
            conn.sendall(data)
            conn.shutdown(socket.SHUT_WR)
            got = bytearray()
            while packet := conn.recv(65536):
                got.extend(packet)
            assert got == data
    assert not link.connections and not link.thread.is_alive()
    assert link.counts["down"]["delayed"] == 1 and link.counts["up"]["delayed"] == 0
    for direction in link.counts.values():
        assert direction["bytes"] == len(data) and 1 <= direction["max_depth"] <= DEPTH
