"""Exercise the exact remote helper process, with pipes replacing the SSH channel."""
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from deploy import tunnel

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "upstream/FlashCUA/live"
DLL = LIVE / "net/target/release/livenet.dll"


class _LocalChannel:
    proc = None

    def __init__(self, legacy):
        self.legacy = legacy

    def settimeout(self, timeout):
        assert timeout > 0

    def exec_command(self, command):
        assert command.startswith(f"python3 -I -S -u {tunnel.REMOTE} ")
        args = command.split()[-2:]
        if args[0] == "--pool" and self.legacy:
            run = ["-c", "raise SystemExit(2)"]
        else:
            run = [tunnel.__file__, *args]
        self.proc = subprocess.Popen(
            [sys.executable, "-I", "-S", "-u", *run],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
        )

    def recv_exit_status(self):
        return self.proc.wait(3)

    def recv(self, size):
        return self.proc.stdout.read(size)

    def sendall(self, data):
        assert self.proc.stdin.write(data) == len(data)

    def close(self):
        if self.proc:
            self.proc.stdin.close()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
                raise
            self.proc.stdout.close()


class _LocalSSH:
    def __init__(self, legacy=False):
        self.channels = []
        self.legacy = legacy

    def get_transport(self):
        return self

    def open_session(self, timeout):
        ch = _LocalChannel(self.legacy)
        self.channels.append(ch)
        return ch


@pytest.mark.parametrize("line", [
    b"at 10.0.0.1:9090\n", b"at 127.0.0.1:65536\n", b"at 127.0.0.1:0\n",
    b"at 127.0.0.1:1 127.0.0.1:2\n", b"at localhost:9090\n", b"at 127.0.0.1:9\nopen\n",
    b"at 192.168.1.1:9000\n", b"at 0.0.0.0:9000\n", b"at 127.0.0.1:1 192.168.1.1:2\n",
])
def test_reject_bad_address(line):
    with pytest.raises(ValueError):
        tunnel._address(line)


def test_reject_missing_key_or_nonlocal_hello():
    for line in [b"session: near\n", b"session:   near\n", b"session:xyz\n",
                 b"probe:abc\nopen near\n"]:
        with pytest.raises(ValueError):
            tunnel._hello(line)


def test_bind_is_loopback_only_and_exclusive_when_available(monkeypatch):
    calls = []

    class Stub:
        def setsockopt(self, *args):
            calls.append(args)

        def bind(self, addr):
            calls.append(addr)

    monkeypatch.setattr(socket, "SO_EXCLUSIVEADDRUSE", -5, raising=False)
    tunnel._bind_local(Stub())
    assert calls == [(socket.SOL_SOCKET, -5, 1), ("127.0.0.1", 0)]


@pytest.mark.parametrize("blocked", ["exec", "read", "status"])
def test_ssh_startup_has_a_total_deadline_even_when_channel_ignores_settimeout(monkeypatch, blocked):
    class Channel:
        def __init__(self):
            self.closed = threading.Event()

        def settimeout(self, seconds):
            pass

        def exec_command(self, cmd):
            if blocked == "exec":
                assert self.closed.wait(2)

        def recv(self, n):
            if blocked == "read":
                assert self.closed.wait(2)
            return b""

        def recv_exit_status(self):
            if blocked == "status":
                assert self.closed.wait(2)
            return -1

        def close(self):
            self.closed.set()

    ssh, ch = _LocalSSH(), Channel()
    monkeypatch.setattr(ssh, "open_session", lambda timeout: ch)
    monkeypatch.setattr(tunnel, "STARTUP_TIMEOUT", .05)
    t = tunnel.Tunnel(ssh, 19970)
    with pytest.raises(TimeoutError, match="startup timed out"):
        t._warm()
    assert ch.closed.is_set() and t.pool is None and t.channel is None


def test_idle_reads_keep_the_helper_without_opening_remote_sessions():
    count = 0
    sent = []

    def read(size):
        nonlocal count
        count += 1
        if count < 100:
            raise socket.timeout
        return b""

    pool = tunnel._Pool(read, sent.append, port=19970)
    pool.run()
    assert count == 100 and pool.closed
    assert pool.last == 0 and not pool.streams and not sent


def test_unanswered_rendezvous_times_out_and_closes_its_udp_socket(monkeypatch):
    clock = [0.]
    stop = threading.Event()
    sock = MagicMock()
    sock.__enter__.return_value = sock
    sock.getsockname.return_value = (tunnel.HOST, 12345)

    def no_data(readable, _, __, delay):
        clock[0] += delay
        return [], [], []

    def read(size):
        stop.wait(2)
        return b""

    monkeypatch.setattr(tunnel, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(tunnel.select, "select", no_data)
    monkeypatch.setattr(tunnel.socket, "socket", lambda *args: sock)
    tunnel._bridge(MagicMock(), read, lambda _: None, server=False, stop=stop)
    assert clock[0] == tunnel.TIMEOUT and stop.is_set()
    sock.__exit__.assert_called_once()
    sock.connect.assert_not_called()


@pytest.mark.parametrize("phase", ["open", "exec", "ready"])
def test_startup_exception_and_timing_redact_addresses_and_payloads(phase, capsys, monkeypatch):
    ssh, ch = MagicMock(), MagicMock()
    marker = "router.internal/192.168.1.1/private-diagnostic"
    start = ssh.get_transport.return_value.open_session
    start.return_value = ch
    if phase == "open":
        start.side_effect = OSError(marker)
    elif phase == "exec":
        ch.exec_command.side_effect = OSError(marker)
    else:
        ch.recv.return_value = marker.encode()[:len(tunnel.READY)]
    monkeypatch.setenv("SKYDIVE_TUNNEL_TIMING", "1")
    t = tunnel.Tunnel(ssh, 19970)
    with pytest.raises(ConnectionError) as error:
        t._warm()
    assert str(error.value) == f"SSH helper failed at {phase}"
    assert "router" not in capsys.readouterr().err
    if phase != "open":
        ch.close.assert_called_once()
    assert t.channel is None and t.pool is None


def test_partial_ssh_write_fails_the_pool_and_cannot_leak_into_new_stream(capsys):
    sent = []
    def write(data):
        if sent:
            raise OSError("private diagnostic from transport")
        sent.append(data)

    pool = tunnel._Pool(None, write)
    first = pool.open()
    with pytest.raises(ConnectionError, match="SSH channel write failed") as error:
        pool.open()
    assert "private" not in str(error.value)
    assert pool.closed and not pool.streams and first.stop.is_set()
    assert first.recv(100) == b""
    with pytest.raises(ConnectionError):
        pool.open()
    assert len(sent) == 1
    assert not capsys.readouterr().err


def test_shutdown_does_not_block_behind_a_frozen_ssh_write():
    writing = threading.Event()
    resume = threading.Event()

    def write(data):
        writing.set()
        resume.wait(3)

    pool = tunnel._Pool(None, write)
    sender = threading.Thread(target=pool.open, daemon=True)
    sender.start()
    assert writing.wait(2)
    closer = threading.Thread(target=pool.close, daemon=True)
    closer.start()
    try:
        closer.join(1)
        assert not closer.is_alive() and pool.closed and not pool.streams
    finally:
        resume.set()
        sender.join(1)


def test_idle_then_ssh_eof_discards_stale_streams_and_fresh_pool_is_empty():
    reads = iter([socket.timeout(), b""])
    def read(size):
        part = next(reads)
        if isinstance(part, Exception):
            raise part
        return part

    pool = tunnel._Pool(read, lambda _: None)
    old = pool.open()
    pool.run()
    assert old.recv(1) == b""
    with pytest.raises(EOFError):
        old.sendall(b"stale")
    fresh = tunnel._Pool(None, lambda _: None)
    stream = fresh.open()
    assert stream.inbox.empty() and not stream.stop.is_set()
    fresh.close()


def test_fragmented_and_merged_datagrams():
    packets = [(tunnel.TCP, b"open\n"), (tunnel.UDP, bytes(range(256)) * 5),
               (tunnel.UDP, b"\x00\n\xff"), (tunnel.UDP, b"hi")]
    wire = b"".join(tunnel._pack(*packet) for packet in packets)
    for n in [1, 3, 64, 65535]:
        chunks = iter(wire[i:i+n] for i in range(0, len(wire), n))
        assert list(tunnel._packets(lambda size: next(chunks, b""))) == packets


def test_pool_late_messages_do_not_cross_session_boundary():
    # Simulate two streams sharing a helper. Late data from the closed one
    # must not enter its successor even when the SSH read merged both frames.
    sent = []
    def frame(number, data):
        return tunnel.STREAM.pack(number, len(data)) + data

    def read(size):
        return next(chunks, b"")

    pool = tunnel._Pool(read, sent.append)
    old = pool.open()
    old.close()
    new = pool.open()
    assert new.number > old.number
    merged = frame(old.number, b"stale") + frame(new.number, b"fresh")
    chunks = iter([merged[:3], merged[3:]])
    pool.run()
    assert new.inbox.get_nowait() == b"fresh"
    assert new.inbox.get_nowait() == b""
    assert pool.closed and not pool.streams


def _udp():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((tunnel.HOST, 0))
    sock.settimeout(2)
    return sock


def _line(sock):
    data = bytearray()
    while not data.endswith(b"\n"):
        part = sock.recv(1)
        assert part
        data.extend(part)
    return data


def _advertise(sock):
    return f"at {tunnel.HOST}:{sock.getsockname()[1]}\n".encode()


@pytest.mark.parametrize("legacy", [False, True])
def test_rendezvous_rewrites_only_the_two_ports_and_udp_outlives_tcp(legacy):
    ssh = _LocalSSH(legacy)
    with socket.socket() as listener, _udp() as front, _udp() as back:
        listener.bind((tunnel.HOST, 0))
        listener.settimeout(5)
        listener.listen()
        with tunnel.Tunnel(ssh, listener.getsockname()[1]) as relay:
            host, port = relay.split(":")
            with socket.create_connection((host, int(port)), 5) as client:
                server, _ = listener.accept()
                with server:
                    server.settimeout(5)
                    hello = b"session:" + secrets.token_hex(16).encode() + b" near\n"
                    client.sendall(hello[:5])
                    client.sendall(hello[5:])
                    assert _line(server) == hello
                    server.sendall(_advertise(back))
                    local = tunnel._address(_line(client))
                    client.sendall(_advertise(front))
                    remote = tunnel._address(_line(server))
                    assert local != back.getsockname()
                    assert remote != front.getsockname()
                    back.sendto(b"hi", remote)
                    assert front.recvfrom(100) == (b"hi", local)
                    front.sendto(b"yo", local)
                    assert back.recvfrom(100) == (b"yo", remote)
                    client.sendall(b"open\n")
                    assert _line(server) == b"open\n"
            for msg in [b"\x00\xff", secrets.token_bytes(1400), b"again\n"]:
                front.sendto(msg, local)
                assert back.recvfrom(2000) == (msg, remote)
                back.sendto(msg, remote)
                assert front.recvfrom(2000) == (msg, local)
    assert len(ssh.channels) == (2 if legacy else 1)
    assert all(ch.proc.poll() is not None for ch in ssh.channels)


@pytest.mark.skipif(not DLL.is_file(), reason="Build transport/build.ps1 first")
def test_real_quic_tunnel():
    # Run in a subprocess because upstream has no listener destructor.
    subprocess.run([sys.executable, "-m", "tests.test_tunnel"], cwd=ROOT,
                   timeout=50, check=True)


def _run():
    sys.path.insert(0, str(LIVE))
    import wire

    os.environ["LIVE_KEY"] = secrets.token_hex(32)
    net = wire.Net(str(DLL))
    with socket.socket() as tmp:
        tmp.bind(("127.0.0.1", 0))
        port = tmp.getsockname()[1]
    listener = net.listen(port)
    assert listener
    ssh = _LocalSSH()
    with tunnel.Tunnel(ssh, port) as relay:
        probe = net.l.ln_probe(relay.encode())
        assert probe >= 0
        print("tunneled UDP probe, us", probe)
        for _ in range(2):
            client = net.connect(relay)
            server = net.accept(listener, 2000)
            assert server
            body = secrets.token_bytes(180_000)
            assert client.send(wire.FRAME, body) == 0
            assert server.recv(5000) == (wire.FRAME, body)
            result = wire.tokens([(1, 1, True, "«click!500,400»".encode())])
            assert server.send(wire.TOKENS, result) == 0
            assert client.recv(5000) == (wire.TOKENS, result)
            client.close()
            with pytest.raises(ConnectionError):
                server.recv(2000)
            server.close()
    assert len(ssh.channels) == 1
    assert all(ch.proc.poll() is not None for ch in ssh.channels)
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", int(relay.split(":")[1])), timeout=1)


if __name__ == "__main__":
    _run()
