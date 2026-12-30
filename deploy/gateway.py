"""Team access for the local FlashCUA service. No SSH identity leaves the host.

Run a single gateway per backend, with a private state directory on local disk.
Only the enrollment database persists. Reservations and single-use tickets are
discarded at shutdown. Neither tickets nor SSH/FlashCUA keys go in the ZIP.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import relay, tunnel


def digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


class Denied(Exception):
    def __init__(self, code, status=403):
        super().__init__(code)
        self.code, self.status = code, status


class Registry:
    """Store non-secret identifiers and hashes of random 256-bit grants."""
    def __init__(self, state, *, create=False, device_hours=168):
        self.path = Path(state) / "gateway.sqlite3"
        if create:
            self.path.parent.mkdir(exist_ok=True, mode=0o700, parents=True)
            os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        if not self.path.is_file() or self.path.is_symlink():
            raise ValueError("Initialize a private gateway directory first")
        with self.open() as db:
            if create:
                db.execute("CREATE TABLE site (id TEXT PRIMARY KEY, lifetime INTEGER)")
                db.execute("INSERT INTO site VALUES (?,?)", (secrets.token_hex(16), device_hours * 3600))
                db.execute("""CREATE TABLE groups_ (
                    id TEXT PRIMARY KEY, digest TEXT UNIQUE, expires INTEGER,
                    closed INTEGER DEFAULT 0, revoked INTEGER DEFAULT 0)""")
                db.execute("""CREATE TABLE devices (
                    id TEXT PRIMARY KEY, digest TEXT UNIQUE, group_id TEXT, expires INTEGER,
                    revoked INTEGER DEFAULT 0)""")
            self.service_id, self.lifetime = db.execute("SELECT * FROM site").fetchone()

    @contextlib.contextmanager
    def open(self):
        with contextlib.closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            yield db

    def invite(self, path, hours):
        group, token = secrets.token_hex(8), secrets.token_urlsafe(32)
        expires = int(time.time()) + hours * 3600
        with self.open() as db:
            db.execute("INSERT INTO groups_ (id,digest,expires) VALUES (?,?,?)",
                       (group, digest(token), expires))
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
                f.write(token.encode("ascii"))
        return dict(service_id=self.service_id, invite_id=group, expires=expires)

    @staticmethod
    def group(db, token):
        item = db.execute("""SELECT id FROM groups_ WHERE digest=? AND expires>?
                             AND closed=0 AND revoked=0""", (digest(token), int(time.time()))).fetchone()
        if not item:
            raise Denied("invalid_invite")
        return item[0]

    def enroll(self, token):
        secret, device = secrets.token_urlsafe(32), secrets.token_hex(8)
        with self.open() as db:
            db.execute("BEGIN IMMEDIATE")
            group = self.group(db, token)
            expires = int(time.time()) + self.lifetime
            db.execute("INSERT INTO devices (id,digest,group_id,expires) VALUES (?,?,?,?)",
                       (device, digest(secret), group, expires))
        return dict(device_id=device, token=secret, expires=expires)

    def device(self, token):
        with self.open() as db:
            item = db.execute("""SELECT d.id FROM devices d JOIN groups_ g ON g.id=d.group_id
                                 WHERE d.digest=? AND d.revoked=0 AND g.revoked=0 AND d.expires>?""",
                              (digest(token), int(time.time()))).fetchone()
        if not item:
            raise Denied("invalid_device", 401)
        return item[0]

    def valid(self, devices):
        if not devices:
            return set()
        ids = tuple(devices)
        with self.open() as db:
            rows = db.execute("""SELECT d.id FROM devices d JOIN groups_ g ON g.id=d.group_id
                                 WHERE d.revoked=0 AND g.revoked=0 AND d.expires>?
                                 AND d.id IN (""" + ",".join("?" for _ in ids) + ")",
                              (int(time.time()), *ids))
            return {r[0] for r in rows}

    def withdraw(self, *, device=None, group=None, close=False):
        with self.open() as db:
            if device:
                result = db.execute("UPDATE devices SET revoked=1 WHERE id=?", (device,))
            elif close:
                result = db.execute("UPDATE groups_ SET closed=1 WHERE id=?", (group,))
            else:
                result = db.execute("UPDATE groups_ SET revoked=1,closed=1 WHERE id=?", (group,))
            if result.rowcount != 1:
                raise ValueError("No matching device or invitation")

    def inventory(self):
        with self.open() as db:
            db.row_factory = sqlite3.Row
            return dict(service_id=self.service_id,
                        invites=[dict(r) for r in db.execute(
                            "SELECT id AS invite_id,expires,closed,revoked FROM groups_")],
                        devices=[dict(r) for r in db.execute(
                            "SELECT id AS device_id,group_id AS invite_id,expires,revoked FROM devices")])


def _load(path):
    value = json.loads(tunnel._file(path, 8192))
    if not isinstance(value, dict):
        raise ValueError
    return value


_HEARTBEAT_READS = 5 if os.name == "nt" else 1


def _heartbeat(path):
    # Read the timestamp and data from the same generation. Windows can
    # briefly deny open while replacing the file. No retry of stale or
    # inconsistent snapshots, and never reuse a previous admission decision.
    for attempt in range(_HEARTBEAT_READS):
        try:
            with path.open("rb") as f:
                stamp = os.fstat(f.fileno()).st_mtime
                data = f.read(8193)
            break
        except PermissionError:
            if attempt + 1 == _HEARTBEAT_READS:
                raise
            time.sleep(.002)
    if abs(time.time() - stamp) >= 5 or len(data) > 8192:
        raise ValueError
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError
    return value


@dataclass(frozen=True, repr=False)
class Backend:
    port: int
    key: bytes
    status: dict
    usage: dict
    instance: str
    close_port: int | None = None


class StreamStop(threading.Event):
    """End one desktop. Only the gateway holds its local close notice."""
    def __init__(self, port):
        super().__init__()
        self.port = port
        self.notice = secrets.token_bytes(32) if port else None
        self._once = threading.Lock()

    def set(self):
        # The TLS reader observes EOF before the forwarding loop returns
        # from select(). A simultaneous revocation must not notify twice.
        with self._once:
            if self.is_set():
                return
            super().set()
        if self.notice:
            # Keep QUIC's ordinary disconnect path if local delivery fails.
            # No credential, session ID or user-controlled packet/port.
            with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.setblocking(False)
                s.sendto(self.notice, (tunnel.HOST, self.port))


@dataclass(frozen=True, repr=False)
class Reservation:
    device: str
    expires: float
    instance: str


class Access:
    """One bounded reservation per device, consumed by one TLS upgrade."""
    def __init__(self, registry, ready, key_file, allow_v3=False):
        self.registry, self.ready, self.key_file = registry, Path(ready), Path(key_file)
        self.admission = "fifo-v2" if allow_v3 else "request-fifo-v1"
        self.lock = threading.Lock()
        self.tickets = {}
        self.active = {}
        self.attempts = collections.deque()

    def usage(self, ready, online, models):
        """A fresh, coherent snapshot can describe only its own live process."""
        if self.admission == "fifo-v2":
            return {}
        state = self.ready.with_name("state.json")
        try:
            usage = _heartbeat(state)
            if "instance_id" in ready:
                instance = ready["instance_id"]
                if (not isinstance(instance, str) or not re.fullmatch("[0-9a-f]{32}", instance)
                        or usage.get("instance_id") != instance):
                    raise ValueError
            limits = dict(online=online, model_active=models, model_waiters=online)
            if (any(type(usage.get(k)) is not int or not 0 <= usage[k] <= cap
                    for k, cap in limits.items())
                    or usage["model_active"] + usage["model_waiters"] > usage["online"]):
                raise ValueError
            return {k: usage[k] for k in limits}
        except (OSError, ValueError, RecursionError):
            # New services promise a heartbeat. Stop admitting new clients
            # without interrupting any running ones. Old snapshots are advisory.
            if "instance_id" in ready:
                raise Denied("not_ready", 503) from None
            return {}

    def backend(self):
        try:
            r = _load(self.ready)
            if r.get("admission") != self.admission or r.get("mode") not in ("qwen4", "replay"):
                raise Denied("service_mismatch", 503)
            legacy = self.admission == "fifo-v2"
            online = r.get("online_limit", r.get("clients"))
            models = online if legacy else r.get("model_seqs")
            audio = r.get("audio_streams", online)
            if (type(online) is not int or not 1 <= online <= (5 if legacy else 128)
                    or type(models) is not int or not 1 <= models <= online
                    or type(audio) is not int or not 0 <= audio <= 128):
                raise ValueError
            port = tunnel._port(r["port"])
            key = tunnel._file(self.key_file, tunnel.MAX_KEY)
            tunnel._check_key(key)
            status = dict(service_id=self.registry.service_id, admission=self.admission,
                          mode=r["mode"], online_limit=online, model_seqs=models, audio_streams=audio)
            close_port = None
            if not legacy and "instance_id" in r and "gateway_close_port" in r:
                close_port = tunnel._port(r["gateway_close_port"])
                if close_port < 1024:
                    raise ValueError
            return Backend(port, key, status, self.usage(r, online, models),
                           r.get("instance_id", ""), close_port)
        except (KeyError, OSError, ValueError, RecursionError):
            raise Denied("not_ready", 503) from None

    def enroll(self, invitation):
        # Bound both valid and invalid requests, independent of supplied names.
        now = time.monotonic()
        with self.lock:
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 60:
                raise Denied("rate_limit", 429)
            self.attempts.append(now)
        return self.registry.enroll(invitation)

    def _expire(self):
        now = time.monotonic()
        for ticket, lease in tuple(self.tickets.items()):
            if lease.expires <= now:
                del self.tickets[ticket]

    def _status(self, backend):
        self._expire()
        status, usage = backend.status, backend.usage
        online = max(len(self.active), usage.get("online", 0))
        return dict(status, online=online, model_active=usage.get("model_active", 0),
                    model_waiters=usage.get("model_waiters", 0), load_known=bool(usage),
                    available=online + len(self.tickets) < status["online_limit"])

    def info(self, device=None):
        backend = self.backend()
        with self.lock:
            state = self._status(backend)
        if device:
            return dict(state, device_id=device)
        return dict(backend.status, available=state["available"])

    def reserve(self, device):
        backend = self.backend()
        with self.lock:
            state = self._status(backend)
            if device in self.active or any(lease.device == device for lease in self.tickets.values()):
                raise Denied("device_busy", 409)
            if not state["available"]:
                raise Denied("busy", 409)
            ticket = secrets.token_urlsafe(32)
            self.tickets[digest(ticket)] = Reservation(device, time.monotonic() + 30, backend.instance)
        return dict(ticket=ticket, expires_in=30)

    def abandon(self, handle):
        """Release only an unclaimed opt-in reservation on this transport."""
        with self.lock:
            self.tickets.pop(handle, None)

    @contextlib.contextmanager
    def claim(self, ticket, *, notify=False):
        backend = self.backend()
        stop = StreamStop(backend.close_port if notify else None)
        with self.lock:
            self._expire()
            reservation = self.tickets.pop(digest(ticket), None)
            if not reservation or reservation.instance != backend.instance:
                raise Denied("invalid_ticket", 401)
            device = reservation.device
            if device not in self.registry.valid([device]):
                raise Denied("invalid_device", 401)
            if device in self.active or len(self.active) >= backend.status["online_limit"]:
                raise Denied("busy", 409)
            self.active[device] = stop
        try:
            yield backend.port, backend.key, stop
        finally:
            stop.set()
            with self.lock:
                self.active.pop(device, None)

    def refresh(self):
        with self.lock:
            self._expire()
            devices = set(self.active) | {lease.device for lease in self.tickets.values()}
            try:
                valid = self.registry.valid(devices)
            except sqlite3.Error:
                valid = set()
            for device, stop in self.active.items():
                if device not in valid:
                    stop.set()
            for ticket, lease in tuple(self.tickets.items()):
                if lease.device not in valid:
                    del self.tickets[ticket]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Desktop"
    sys_version = ""
    upgrading = None

    def finish(self):
        try:
            super().finish()
        finally:
            if self.upgrading is not None:
                self.server.access.abandon(self.upgrading)

    def log_message(self, *_):
        pass  # Request lines and headers are untrusted and may contain secrets.

    def handle_expect_100(self):
        self.send_error(417)
        return False

    def respond(self, code, payload, *, keep=False):
        body = json.dumps(payload, separators=(",", ":")).encode("ascii")
        self.send_response(code)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if not keep:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def request_token(self):
        if self.headers.get_all("X-Skydive-Service") != [self.server.access.registry.service_id]:
            raise Denied("service_mismatch")
        values = self.headers.get_all("Authorization", [])
        if len(values) != 1 or not values[0].startswith("Bearer "):
            raise Denied("invalid_device", 401)
        token = values[0][7:]
        if not relay.TOKEN.fullmatch(token):
            raise Denied("invalid_device", 401)
        return token

    def _handle(self):
        target = self.command, self.path
        if ("Transfer-Encoding" in self.headers
                or self.headers.get_all("Content-Length", []) not in ([], ["0"])):
            raise Denied("network", 400)
        a = self.server.access
        if self.upgrading is not None and target != ("GET", "/v1/desktop"):
            raise Denied("network", 400)
        if target == ("GET", "/v1/info") and "Authorization" not in self.headers:
            # Exactly one optional identity check before an authenticated request.
            if getattr(self, "checked", False):
                raise Denied("network", 400)
            self.checked = True
            return self.respond(200, a.info(), keep=True)
        token = self.request_token()
        if target == ("POST", "/v1/enroll"):
            return self.respond(200, a.enroll(token))
        if target == ("GET", "/v1/desktop"):
            if (self.headers.get("Connection", "").lower() != "upgrade"
                    or self.headers.get("Upgrade") != relay.UPGRADE):
                raise Denied("service_mismatch", 400)
            if self.upgrading is not None and self.upgrading != digest(token):
                raise Denied("invalid_ticket", 401)
            notify = self.headers.get_all("X-Skydive-Notify") == ["close-v1"]
            with a.claim(token, notify=notify) as (port, key, stop):
                self.upgrading = None
                try:
                    tcp = socket.create_connection((tunnel.HOST, port), timeout=3)
                except OSError:
                    raise Denied("not_ready", 503) from None
                with tcp:
                    self.close_connection = True
                    self.send_response(101)
                    self.send_header("Connection", "Upgrade")
                    self.send_header("Upgrade", relay.UPGRADE)
                    if stop.notice:
                        self.send_header("X-Skydive-Bridge", hashlib.sha256(stop.notice).hexdigest())
                    self.end_headers()
                    # Wait for the client to consume HTTP headers before handing
                    # the socket to the binary relay. No pooled NEW frames.
                    if self.rfile.readline(16) != relay.HANDSHAKE or stop.is_set():
                        return
                    tcp.sendall(b"session:" + key + b" near\n")
                    relay.bridge(tcp, self.connection, stop, server=True)
            return
        device = a.registry.device(token)
        if target == ("GET", "/v1/info"):
            return self.respond(200, a.info(device))
        if target == ("POST", "/v1/sessions"):
            lease = a.reserve(device)
            # The original client uses another connection. Only a new client
            # on a checked connection may continue directly to its upgrade.
            if (getattr(self, "checked", False) and not self.close_connection
                    and self.headers.get_all("X-Skydive-Continue") == ["desktop"]):
                self.upgrading = digest(lease["ticket"])
                return self.respond(200, dict(lease, continue_here=True), keep=True)
            return self.respond(200, lease)
        if target == ("POST", "/v1/revoke"):
            a.registry.withdraw(device=device)
            a.refresh()
            return self.respond(200, {"ok": True})
        raise Denied("network", 404)

    def do_GET(self):
        try:
            self._handle()
        except Denied as e:
            self.respond(e.status, {"error": e.code})
        except sqlite3.Error:
            self.respond(503, {"error": "not_ready"})

    do_POST = do_GET


class Gateway(ThreadingHTTPServer):
    """TLS handshakes run in bounded workers, never in the accept loop."""
    request_queue_size = 64

    def __init__(self, addr, access, cert, tls_key):
        self.access = access
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(cert, tls_key)
        self.slots = threading.BoundedSemaphore(64)
        self.next_poll = 0
        super().__init__(addr, Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            self.shutdown_request(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(relay.TIMEOUT)
            with self.context.wrap_socket(request, server_side=True) as conn:
                self.finish_request(conn, client_address)
        except (OSError, ValueError, EOFError):
            pass
        finally:
            request.close()
            self.slots.release()

    def service_actions(self):
        if time.monotonic() >= self.next_poll:
            self.next_poll = time.monotonic() + 1
            self.access.refresh()

    def server_close(self):
        with self.access.lock:
            for stop in self.access.active.values():
                stop.set()
        super().server_close()


def fingerprint(cert):
    leaf = Path(cert).read_text("ascii").split("-----END CERTIFICATE-----", 1)[0]
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(leaf + "-----END CERTIFICATE-----")).hexdigest()


def package(registry, client, url, invite_file, cert, out, *, name="演示服务", allow_v3=False):
    """Write one private, team-wide ZIP. Reject a personal or previous team ZIP."""
    from .provision import validate_client
    host, _ = relay.address(url)
    if len(url) > 512 or not re.fullmatch("[a-z0-9.:_-]+", host):
        raise ValueError("Use a valid HTTPS gateway hostname or IP")
    if not name.isprintable() or not name.strip() or len(name) > 128:
        raise ValueError("Use a short, printable service name")
    validate_client(client)
    with zipfile.ZipFile(client) as z:
        if not all("Skydive/runtime/app/deploy/" + f in z.namelist() for f in ("sites.py", "relay.py")):
            raise ValueError("Use the new, unconfigured gateway client ZIP")
    invitation = Path(invite_file).read_text("ascii").strip()
    with registry.open() as db:
        registry.group(db, invitation)
    site = dict(id="default", name=name, url=url, pin=fingerprint(cert),
                service_id=registry.service_id, invite=invitation,
                admission="fifo-v2" if allow_v3 else "request-fifo-v1")
    config = dict(version=1, default="default", sites=[site])
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        tmp = Path(folder) / "team.zip"
        shutil.copyfile(client, tmp)
        tmp.chmod(0o600)
        with zipfile.ZipFile(tmp, "a") as z:
            z.writestr("Skydive/.local/sites.json", json.dumps(config, ensure_ascii=False, indent=2))
        (os.rename if os.name == "nt" else os.link)(tmp, out)


def _hours(raw):
    n = int(raw)
    if not 1 <= n <= 8760:
        raise argparse.ArgumentTypeError("expected 1..8760 hours")
    return n


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "invite", "list", "close", "revoke", "serve", "package"):
        p = modes.add_parser(name)
        p.add_argument("--state", type=Path, required=True)
        if name == "init":
            p.add_argument("--device-hours", type=_hours, default=168)
        if name in ("init", "invite"):
            p.add_argument("--invite-out", type=Path, required=True)
            p.add_argument("--invite-hours", type=_hours, default=24)
        if name == "close":
            p.add_argument("--invite-id", required=True)
        if name == "revoke":
            who = p.add_mutually_exclusive_group(required=True)
            who.add_argument("--invite-id")
            who.add_argument("--device-id")
        if name in ("serve", "package"):
            p.add_argument("--cert", type=Path, required=True)
            p.add_argument("--allow-v3", action="store_true", help="require v3 instead of request scheduling")
        if name == "serve":
            p.add_argument("--ready", type=Path, required=True)
            p.add_argument("--key-file", type=Path, required=True)
            p.add_argument("--tls-key", type=Path, required=True)
            p.add_argument("--listen", default="127.0.0.1")
            p.add_argument("--port", type=int, default=8443)
        if name == "package":
            p.add_argument("--client", type=Path, required=True)
            p.add_argument("--url", required=True)
            p.add_argument("--invite-file", type=Path, required=True)
            p.add_argument("--out", type=Path, required=True)
            p.add_argument("--name", default="演示服务")
    a = parser.parse_args()
    os.umask(0o077)
    registry = Registry(a.state, create=a.command == "init", device_hours=getattr(a, "device_hours", 168))
    if a.command in ("init", "invite"):
        print(json.dumps(registry.invite(a.invite_out, a.invite_hours)))
    elif a.command == "list":
        print(json.dumps(registry.inventory(), indent=2))
    elif a.command in ("close", "revoke"):
        registry.withdraw(device=getattr(a, "device_id", None), group=a.invite_id, close=a.command == "close")
        print("Updated")
    elif a.command == "package":
        package(registry, a.client, a.url, a.invite_file, a.cert, a.out, name=a.name, allow_v3=a.allow_v3)
        print("Private team ZIP, keep off public releases:", a.out)
    else:
        access = Access(registry, a.ready, a.key_file, a.allow_v3)
        with Gateway((a.listen, a.port), access, a.cert, a.tls_key) as gateway:
            print(json.dumps(dict(port=gateway.server_port, pid=os.getpid(), service_id=registry.service_id,
                                  admission=access.admission, pin=fingerprint(a.cert))), flush=True)
            gateway.serve_forever(poll_interval=.25)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, Denied, sqlite3.Error, zipfile.BadZipFile) as error:
        raise SystemExit(f"Gateway failed: {error}") from None
