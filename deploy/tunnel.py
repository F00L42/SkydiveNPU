"""Carry FlashCUA rendezvous and UDP datagrams inside a pinned SSH connection.

The same file is the remote helper (stdlib only). A fresh logical stream and
pair of UDP sockets belong to each probe or session. QUIC continues after
the rendezvous TCP socket closes. No keys, audio, or frames are logged here.
"""
import argparse
import contextlib
import json
import os
from pathlib import Path
import queue
import re
import select
import socket
import struct
import sys
import threading
import time


HOST = "127.0.0.1"
REMOTE = "/opt/skydive-stage1/deploy/tunnel.py"
HEADER = struct.Struct("!BH")  # Private to SSH stream. No change to livenet.
TCP, UDP = 1, 2
TIMEOUT = 20
STARTUP_TIMEOUT = 45
READY = b"SKYDIVE-TUNNEL/2\n"
SERVICES = {"q4": ("qwen4", 19970), "graph": ("qwen4", 19972),
            "targets": ("replay", 19971)}
GATEWAY = struct.Struct("!8sHH")  # magic, JSON readiness length, raw key length
MAGIC = b"SKYGATE1"
MAX_READY, MAX_KEY = 4096, 512
STREAM = struct.Struct("!II")  # stream number and byte count
NEW = 0xFFFFFFFF


class NotReady(ConnectionError):
    pass


def _profiles(request):
    if request == "auto":
        return ("q4", "graph")
    if request in SERVICES:
        return (request,)
    raise NotReady("服务配置无效。")


def _status(data, request):
    status = json.loads(data)
    if (not isinstance(status, dict) or status.get("admission") == "request-fifo-v1"
            or type(status.get("port")) is not int
            or not any((status.get("mode"), status["port"]) == SERVICES[p]
                       for p in _profiles(request))):
        raise NotReady("服务配置不匹配。")
    # A v2 gateway/ready file may omit capacity. Do not infer a v3 default
    # for it, or silently downgrade a malformed v3 capacity to legacy v2.
    if "clients" in status and (type(status["clients"]) is not int
                                 or not 1 <= status["clients"] <= 5):
        raise NotReady("服务并发数无效。")
    # Only send fields produced by server.live, never arbitrary file contents.
    return {"mode": status["mode"], "port": status["port"],
            **({"admission": "fifo-v2"} if status.get("admission") == "fifo-v2" else {}),
            **{k: status[k] for k in ("clients", "pid", "startup_ms") if type(status.get(k)) is int}}


def _file(path, limit):
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise NotReady("服务配置无效。")
    return data.strip()


def _check_key(key):
    if not key or not key.isascii() or any(c in key for c in (0, 10, 13)):
        raise NotReady("服务密钥无效。")


def _gateway_start(base, request):
    """Remote only. One bounded reply, then the same stdio becomes the pool."""
    # An accidental interactive invocation must never print the key.
    if sys.stdin.isatty() or sys.stdout.isatty():
        raise SystemExit(1)
    try:
        profile = request
        if request == "auto":
            try:
                profile = _file(base / "active-profile", 32).decode("ascii")
            except FileNotFoundError:
                profile = "q4"
        if profile not in _profiles(request):
            raise NotReady("服务配置无效。")
        status = _status(_file(base / "runs" / profile / "ready", MAX_READY), profile)
        data = json.dumps(status).encode("ascii")
        key = _file(base / "live.key", MAX_KEY)
        _check_key(key)
    except (OSError, ValueError, RecursionError):
        _stdout(GATEWAY.pack(MAGIC, 0, 0))
        raise SystemExit(1) from None
    _stdout(GATEWAY.pack(MAGIC, len(data), len(key)) + data + key)
    return status["port"]


def _receive_gateway(read, request):
    def exact(n):
        data = bytearray()
        while len(data) < n:
            part = read(n - len(data))
            if not part:
                raise EOFError
            data.extend(part)
        return bytes(data)

    magic, size, key_size = GATEWAY.unpack(exact(GATEWAY.size))
    if magic != MAGIC or size > MAX_READY or key_size > MAX_KEY:
        raise ValueError("Invalid gateway response")
    if not size or not key_size:
        raise NotReady("服务尚未就绪，请检查服务状态。")
    status = _status(exact(size), request)
    key = exact(key_size)
    _check_key(key)
    return key.decode("ascii"), status


def _port(value):
    if not isinstance(value, int) or isinstance(value, bool) or not 0 < value < 65536:
        raise ValueError("Invalid port")
    return value


def _address(line):
    m = re.fullmatch(rb"at 127\.0\.0\.1:([0-9]{1,5})\n", line)
    if not m:
        raise ValueError("Expected one IPv4 loopback endpoint")
    return HOST, _port(int(m[1]))


def _hello(line):
    match = re.fullmatch(rb"(?:session|probe):([^\x00\r\n]+) near\n", line)
    if not match or not match[1].strip():
        raise ValueError("Invalid rendezvous")
    return line


def _bind_local(sock):
    # Prevent a second process using SO_REUSEADDR from shadowing a Windows
    # loopback port. Never advertise a wildcard or a routable interface.
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    sock.bind((HOST, 0))


@contextlib.contextmanager
def _startup_timeout(channel, seconds):
    """Bound the entire handshake, including Paramiko's unbounded event waits.

    Channel.settimeout applies to send/recv, not exec_command's reply event
    or recv_exit_status. Closing the channel wakes both without closing SSH.
    """
    expired = threading.Event()

    def expire():
        expired.set()
        with contextlib.suppress(Exception):
            channel.close()

    timer = threading.Timer(seconds, expire)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
        if expired.is_set():
            raise TimeoutError("SSH helper startup timed out") from None


def _pack(kind, data):
    return HEADER.pack(kind, len(data)) + data


def _packets(read):
    buffer = bytearray()
    while True:
        try:
            chunk = read(65536)
        except Exception:
            raise ConnectionError("SSH channel read failed") from None
        if not chunk:
            return
        buffer.extend(chunk)
        pos = 0
        while len(buffer) - pos >= HEADER.size:
            kind, n = HEADER.unpack_from(buffer, pos)
            if kind not in (TCP, UDP) or (kind == TCP and n > 4096):
                raise ValueError("Invalid tunnel packet")
            end = pos + HEADER.size + n
            if end > len(buffer):
                break
            yield kind, bytes(buffer[pos + HEADER.size:end])
            pos = end
        del buffer[:pos]


def _bridge(tcp, read, write, *, server, stop, trace=None, hello_done=False):
    """Proxy only the path.rs near handshake. Pass each QUIC datagram intact."""
    tcp.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    tcp.settimeout(TIMEOUT)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        _bind_local(udp)
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
        udp.setblocking(False)
        advertised = f"at {HOST}:{udp.getsockname()[1]}\n".encode()
        opened = threading.Event()
        probe = threading.Event()
        last = [time.monotonic()]

        def control(line, from_server, first):
            if from_server:
                _address(line)
            elif first:
                _hello(line)
                if line.startswith(b"probe:"):
                    probe.set()
            elif line == b"open\n":
                opened.set()
            elif line != b"again\n":
                _address(line)
            if trace:
                if from_server:
                    trace("server_at")
                elif first:
                    trace("probe" if probe.is_set() else "session")
                elif line.startswith(b"at "):
                    trace("client_at")
                elif line == b"open\n":
                    trace("open")
                else:
                    trace("again")

        def receive():
            # The team gateway validates each side's session hello locally.
            # Once consumed, never allow another hello (or probe) on this stream.
            first = not hello_done
            try:
                for kind, data in _packets(read):
                    if stop.is_set():
                        return
                    last[0] = time.monotonic()
                    if kind == UDP:
                        if trace:
                            trace("quic_rx" if len(data) > 16 else "udp_rx")
                        udp.send(data)
                    else:
                        control(data, not server, first)
                        first = False
                        tcp.sendall(advertised if data.startswith(b"at ") else data)
            except (EOFError, OSError, ValueError):
                pass
            finally:
                stop.set()

        threading.Thread(target=receive, daemon=True).start()
        # Only listen for packets after connect() has restricted the peer to
        # the UDP port advertised by the local endpoint.
        sockets = [tcp]
        partial = bytearray()
        first = not hello_done
        try:
            while not stop.is_set() and time.monotonic() - last[0] < TIMEOUT:
                ready, _, _ = select.select(sockets, [], [], 0.25)
                if udp in ready:
                    # Amortize SSH overhead without waiting for another packet.
                    batch = bytearray()
                    while len(batch) < 30000:
                        try:
                            data = udp.recv(65535)
                        except BlockingIOError:
                            break
                        if trace:
                            trace("quic_tx" if len(data) > 16 else "udp_tx")
                        batch.extend(_pack(UDP, data))
                    if batch:
                        write(bytes(batch))
                if tcp in ready:
                    data = tcp.recv(4096)
                    if not data:
                        if trace:
                            trace("tcp_eof")
                        if not opened.is_set() or probe.is_set():
                            return
                        sockets.remove(tcp)
                        continue
                    partial.extend(data)
                    if len(partial) > 4096:
                        return
                    while b"\n" in partial:
                        end = partial.index(b"\n") + 1
                        line = bytes(partial[:end])
                        del partial[:end]
                        control(line, server, first)
                        first = False
                        if line.startswith(b"at "):
                            # The local endpoint alone chooses our UDP peer.
                            udp.connect(_address(line))
                            if udp not in sockets:
                                sockets.append(udp)
                        write(_pack(TCP, line))
        finally:
            stop.set()


def _stdout(data):
    view = memoryview(data)
    while view:
        view = view[os.write(1, view):]


def serve(port):
    with socket.create_connection((HOST, _port(port)), timeout=5) as tcp:
        _bridge(tcp, lambda n: os.read(0, n), _stdout, server=True,
                stop=threading.Event())


class _Stream:
    def __init__(self, pool, number):
        self.pool, self.number = pool, number
        self.stop = threading.Event()
        self.inbox = queue.Queue(maxsize=256)

    def recv(self, _size):
        return b"" if self.stop.is_set() else self.inbox.get()

    def sendall(self, data):
        if self.stop.is_set():
            raise EOFError
        self.pool.send(self.number, data)

    def close(self, notify=True):
        with self.pool.lock:
            if self.pool.streams.pop(self.number, None) is None:
                return
        self.stop.set()
        with contextlib.suppress(queue.Full):
            self.inbox.put_nowait(b"")
        if notify:
            with contextlib.suppress(EOFError, OSError):
                self.pool.send(self.number, b"")


class _Pool:
    """Multiplex isolated socket pairs through one already-running SSH helper."""

    def __init__(self, read, write, port=None):
        self.read, self.write, self.port = read, write, port
        self.streams = {}
        self.last = 0
        self.lock = threading.Lock()
        self.sender = threading.Lock()
        self.closed = False

    def send(self, number, data):
        with self.sender:
            self._send(number, data)

    def _send(self, number, data):
        if self.closed:
            raise EOFError
        n = NEW if data is None else len(data)
        try:
            self.write(STREAM.pack(number, n) + (data or b""))
        except Exception:
            # sendall may have sent a partial record. The next stream must
            # never be parsed as a continuation, including on a later retry.
            self.close()
            raise ConnectionError("SSH channel write failed") from None

    def close(self):
        with self.lock:
            self.closed = True
            streams = list(self.streams.values())
        for stream in streams:
            stream.close(notify=False)

    def open(self, number=None):
        # Keep local NEW records in order but never hold the stream registry
        # lock across blocking SSH I/O. Teardown must be able to wake readers.
        with self.sender if self.port is None else contextlib.nullcontext():
            with self.lock:
                if self.closed or len(self.streams) >= 8:
                    raise ConnectionError("SSH helper unavailable")
                if number is None:
                    number = self.last + 1
                if number <= self.last:
                    raise ValueError("Reused stream")
                self.last = number
                stream = self.streams[number] = _Stream(self, number)
            if self.port is None:
                self._send(number, None)
        return stream

    def _remote(self, stream):
        try:
            with socket.create_connection((HOST, self.port), timeout=5) as tcp:
                _bridge(tcp, stream.recv, stream.sendall, server=True, stop=stream.stop)
        except (EOFError, OSError, ValueError):
            pass
        finally:
            stream.close()

    def run(self):
        buf = bytearray()
        try:
            while not self.closed:
                try:
                    chunk = self.read(65536)
                except socket.timeout:
                    continue  # Idle helper. SSH keepalive is owned by the caller.
                except Exception:
                    break  # Transport errors must not log remote exception text.
                if not chunk:
                    break
                buf.extend(chunk)
                while len(buf) >= STREAM.size:
                    number, n = STREAM.unpack_from(buf)
                    if n == NEW and self.port is not None:
                        del buf[:STREAM.size]
                        stream = self.open(number)
                        threading.Thread(target=self._remote, args=(stream,), daemon=True).start()
                        continue
                    if n > 100000:
                        raise ValueError("Invalid stream frame")
                    end = STREAM.size + n
                    if len(buf) < end:
                        break
                    with self.lock:
                        stream = self.streams.get(number)
                    if stream is not None:
                        if not n:
                            stream.close(notify=False)
                        else:
                            try:
                                stream.inbox.put_nowait(bytes(buf[STREAM.size:end]))
                            except queue.Full:
                                stream.close()
                    del buf[:end]
        except (EOFError, OSError, ValueError):
            pass
        finally:
            self.close()


def _trace(started):
    if os.environ.get("SKYDIVE_TUNNEL_TIMING") != "1":
        return None
    seen = set()

    def mark(stage):
        if stage not in seen:
            seen.add(stage)
            elapsed = 1000 * (time.perf_counter() - started)
            print(f"tunnel {stage} +{elapsed:.1f}ms", file=sys.stderr, flush=True)

    return mark


class Tunnel:
    """Supply a fixed port or a managed profile. The caller owns ssh."""

    def __init__(self, ssh, port=None, *, profile=None):
        if profile is not None:
            _profiles(profile)
            if port is not None:
                raise ValueError("Choose a profile or a port")
        else:
            _port(port)
        self.transport = ssh.get_transport()
        self.port, self.profile = port, profile
        self._credentials = None
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.sessions = {}
        self.pool = self.channel = None

    def take_credentials(self):
        if self._credentials is None:
            raise NotReady("服务尚未就绪。")
        value, self._credentials = self._credentials, None
        return value

    def _warm(self):
        # Keep login shell and Python startup outside livenet's 15 s deadline.
        trace = _trace(time.perf_counter())
        channel = None
        phase = "open"
        try:
            channel = self.transport.open_session(timeout=8)
            if trace:
                trace("ssh_channel")
            channel.settimeout(STARTUP_TIMEOUT)
            with _startup_timeout(channel, STARTUP_TIMEOUT):
                phase = "exec"
                mode = f"--gateway {self.profile}" if self.profile else f"--pool {self.port}"
                channel.exec_command(f"python3 -I -S -u {REMOTE} {mode}")
                if trace:
                    trace("ssh_exec")
                phase = "ready"
                if self.profile:
                    self._credentials = _receive_gateway(channel.recv, self.profile)
                    self.port = self._credentials[1]["port"]
                else:
                    line = b""
                    while len(line) < len(READY):
                        data = channel.recv(len(READY) - len(line))
                        if not data:
                            if not line and channel.recv_exit_status() == 2:
                                # Older installed helper only supports --serve.
                                if trace:
                                    trace("legacy")
                                return
                            raise ConnectionError("SSH helper exited before readiness")
                        line += data
                    if line != READY:
                        raise ConnectionError("Unexpected SSH helper response")
            if trace:
                trace("helper_ready")
            channel.settimeout(TIMEOUT)
            self.pool = _Pool(channel.recv, channel.sendall)
            threading.Thread(target=self.pool.run, daemon=True).start()
            self.channel = channel
        except NotReady:
            raise
        except TimeoutError:
            raise TimeoutError("SSH helper startup timed out") from None
        except Exception:
            # Keep the failure stage, never print remote banners/addresses.
            raise ConnectionError(f"SSH helper failed at {phase}") from None
        finally:
            if self.channel is None and channel is not None:
                self._credentials = None
                with contextlib.suppress(Exception):
                    channel.close()

    def __enter__(self):
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            _bind_local(self.listener)
            self._warm()
            self.listener.listen(8)
        except BaseException:
            self._credentials = None
            self.listener.close()
            if self.channel:
                self.channel.close()
            raise
        self.listener.settimeout(0.25)
        self.worker = threading.Thread(target=self._accept, daemon=True)
        self.worker.start()
        return f"{HOST}:{self.listener.getsockname()[1]}"

    def _accept(self):
        while not self.stopped.is_set():
            try:
                tcp, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self.lock:
                if self.stopped.is_set() or len(self.sessions) >= 8 or (self.pool and self.pool.closed):
                    tcp.close()
                    continue
                self.sessions[tcp] = None
            started = time.perf_counter()
            threading.Thread(target=self._run, args=(tcp, started), daemon=True).start()

    def _run(self, tcp, started):
        trace = _trace(started)
        try:
            with tcp, contextlib.closing(self.pool.open() if self.pool else
                                         self.transport.open_session(timeout=8)) as channel:
                if trace:
                    trace("stream" if self.pool else "ssh_channel")
                with self.lock:
                    if self.stopped.is_set():
                        return
                    self.sessions[tcp] = channel
                if not self.pool:
                    channel.settimeout(TIMEOUT)
                    with _startup_timeout(channel, TIMEOUT):
                        channel.exec_command(f"python3 -I -S -u {REMOTE} --serve {self.port}")
                    if trace:
                        trace("ssh_exec")
                _bridge(tcp, channel.recv, channel.sendall, server=False,
                        stop=channel.stop if self.pool else threading.Event(), trace=trace)
        except Exception:
            # A failed SSH channel closes this rendezvous. Never print payloads
            # or a remote exception that might contain credentials.
            pass
        finally:
            with self.lock:
                self.sessions.pop(tcp, None)

    def __exit__(self, *exc):
        self._credentials = None
        self.stopped.set()
        self.listener.close()
        if self.pool is not None:
            # A single SSH channel close tears down all logical streams. Do
            # not wait for one sendall timeout per stream on a broken link.
            self.pool.close()
            with contextlib.suppress(Exception):
                self.channel.close()
        self.worker.join(timeout=1)
        with self.lock:
            sessions = list(self.sessions.items())
        for tcp, channel in sessions:
            tcp.close()
            if channel is not None:
                channel.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--serve", type=int)
    modes.add_argument("--pool", type=int)
    modes.add_argument("--gateway", choices=("auto", *SERVICES))
    args = parser.parse_args()
    try:
        if args.serve is not None:
            serve(args.serve)
        else:
            if args.gateway:
                port = _gateway_start(Path(__file__).resolve().parents[1], args.gateway)
            else:
                port = _port(args.pool)
                _stdout(READY)
            _Pool(lambda n: os.read(0, n), _stdout, port).run()
    except (EOFError, OSError, ValueError):
        raise SystemExit(1) from None
