"""Loopback TLS reservation through 101 and the backend hello, no user traffic."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import secrets
import socket
import tempfile
import threading
import time

from bench.concurrent import distribution
from bench.team_smoke import certificate
from deploy import gateway, relay


class Connections:
    def __init__(self, *args):
        self.connections = 0
        self.refresh_at = time.monotonic() + 1
        super().__init__(*args)

    def service_actions(self):
        if time.monotonic() >= self.refresh_at:
            self.access.ready.with_name("state.json").touch()
            self.refresh_at = time.monotonic() + 1
        super().service_actions()

    def process_request(self, *args):
        self.connections += 1
        super().process_request(*args)


def burst(width, rounds, server, backend, site, clients, client):
    def open_one(token):
        barrier.wait(timeout=10)
        start = time.perf_counter()
        with client._desktop(site, token):
            upgraded = time.perf_counter()
            # No desktop, model, relay datagrams or QUIC. The backend receives
            # the standard session hello once per participant, in any order.
            peer, _ = backend.accept()
            with peer, peer.makefile("rb") as received:
                peer.settimeout(5)
                if received.readline(128) != b"session:" + secret + b" near\n":
                    raise RuntimeError("loopback backend handshake failed")
                return ((upgraded-start)*1000, (time.perf_counter()-start)*1000)

    secret = server.access.key_file.read_bytes()
    barrier = threading.Barrier(width)
    samples = []
    with ThreadPoolExecutor(max_workers=width) as users:
        for index in range(rounds+1):
            if index == 1:  # one warm-up burst
                start_count = server.connections
            times = list(users.map(open_one, clients[:width]))
            limit = time.monotonic() + 4
            while True:
                with server.access.lock:
                    if not server.access.active and not server.access.tickets:
                        break
                if time.monotonic() > limit:
                    raise RuntimeError("uncleared reservation after burst")
                time.sleep(.002)
            if index:
                samples.extend(times)
    upgraded, hello = zip(*samples)
    return dict(width=width, rounds=rounds, sessions=len(samples),
                tls_connections=server.connections-start_count,
                upgrade_ms=distribution(upgraded), through_hello_ms=distribution(hello))


def run(folder, repeat, *, service=gateway, client=relay):
    class CountingGateway(Connections, service.Gateway):
        pass

    certificate(folder)
    registry = service.Registry(folder / "auth", create=True)
    registry.invite(folder / "invite", 1)
    ready, key = folder / "ready", folder / "live.key"
    key.write_text(secrets.token_hex(32), encoding="ascii")
    with socket.socket() as backend:
        backend.bind(("127.0.0.1", 0))
        backend.listen(16)
        backend.settimeout(5)
        ready.write_text(json.dumps(dict(port=backend.getsockname()[1], admission="request-fifo-v1",
                                         instance_id="a"*32, mode="replay", clients=8, online_limit=8,
                                         model_seqs=4)))
        ready.with_name("state.json").write_text(json.dumps(dict(
            instance_id="a"*32, online=0, model_active=0, model_waiters=0)))
        access = service.Access(registry, ready, key)
        with CountingGateway(("127.0.0.1", 0), access, folder/"cert.pem", folder/"tls.key") as server:
            site = dict(url=f"https://127.0.0.1:{server.server_port}", service_id=registry.service_id,
                        admission=access.admission, pin=service.fingerprint(folder/"cert.pem"))
            loop = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
            loop.start()
            try:
                clients = [client.enroll(site, (folder/"invite").read_text()) for _ in range(8)]
                return [burst(n, rounds, server, backend, site, clients, client) for n, rounds in
                        ((1, repeat), (8, max(1, repeat//8)))]
            finally:
                server.shutdown()
                loop.join(timeout=2)


def measure(out, repeat, **kwargs):
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        rows = run(Path(temp), repeat, **kwargs)
    report = dict(mode="loopback, warm certificate context, reservation through hello, no QUIC",
                  results=rows)
    print(json.dumps(report), flush=True)
    with out.open("x", encoding="utf8") as f:
        json.dump(report, f, indent=2)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=80)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.repeat < 8 or args.repeat % 8:
        parser.error("repeat must be a positive multiple of eight")
    measure(args.out, args.repeat)


if __name__ == "__main__":
    main()
