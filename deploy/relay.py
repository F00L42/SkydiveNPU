"""HTTPS team access and a single-use TLS stream for FlashCUA datagrams.

There is no generic TCP forwarding here. A successful upgrade opens exactly
one desktop flow. Only the local DLL sees the local challenge and only the
gateway sends the backend's real rendezvous secret.
"""
import contextlib
import functools
import hashlib
import hmac
import http.client
import json
import re
import secrets
import select
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

from . import tunnel


UPGRADE = "skydive-live/1"
HANDSHAKE = b"desktop\n"
TIMEOUT = 8
ADMISSIONS = ("request-fifo-v1", "fifo-v2")
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
ERRORS = {
    "invalid_invite": "邀请无效或已过期。",
    "invalid_device": "本机授权已失效，请重新申请。",
    "invalid_ticket": "本次连接已过期，请重连。",
    "device_busy": "本机已连接该服务，请先断开原连接。",
    "busy": "在线人数已满，请稍后重试。",
    "rate_limit": "请求过于频繁，请稍后重试。",
    "not_ready": "服务尚未就绪。",
    "service_mismatch": "服务身份或协议已变更，请核验站点信息。",
    "tls": "服务证书或主机名校验失败。",
    "url": "请填写 HTTPS 服务地址。",
    "network": "无法连接服务，请检查地址与网络。",
}


class AccessError(tunnel.NotReady):
    """Safe to show in the settings UI. Never echo credentials or HTTP text."""
    def __init__(self, code):
        self.code = code if isinstance(code, str) and code in ERRORS else "network"
        super().__init__(ERRORS[self.code])


def failure_code(error):
    """Only expose a known denial category, never an HTTP or exception string."""
    if isinstance(error, AccessError) and isinstance(error.code, str) and error.code in ERRORS:
        return error.code


def address(url):
    try:
        if not isinstance(url, str) or len(url) > 1024 or re.search(r"[\s\\?#@\x00-\x1f\x7f]", url):
            raise ValueError
        target = urlsplit(url)
        if (target.scheme != "https" or not target.hostname or target.path not in ("", "/")
                or target.port == 0 or target.netloc.endswith(":") or "%" in target.netloc):
            raise ValueError
        return target.hostname, target.port or 443
    except (TypeError, ValueError):
        raise AccessError("url") from None


@functools.lru_cache(maxsize=16)
def _context(host, port, pin):
    if not pin:
        return ssl.create_default_context()
    if not re.fullmatch("[0-9a-f]{64}", pin):
        raise AccessError("tls")
    # Fetch only public certificate material; no application request, bearer
    # or invitation is sent. Trust this leaf only if it matches the site pin.
    pem = ssl.get_server_certificate((host, port), timeout=TIMEOUT)
    if not hmac.compare_digest(hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest(), pin):
        raise AccessError("tls")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cadata=pem)
    ctx.verify_flags |= getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
    return ctx


def _json(reply):
    length = int(reply.getheader("Content-Length", "-1"))
    if not 0 < length <= 8192 or reply.chunked:
        raise AccessError("network")
    result = json.loads(reply.read(length))
    if not isinstance(result, dict):
        raise AccessError("network")
    if reply.status != 200:
        raise AccessError(result.get("error"))
    return result


def _validate(site, status):
    identity = status.get("service_id")
    if (not isinstance(identity, str) or not re.fullmatch("[0-9a-f]{32}", identity)
            or site.get("service_id") and site["service_id"] != identity
            or status.get("admission") not in ADMISSIONS
            or site.get("admission") and site["admission"] != status["admission"]
            or status.get("mode") not in ("qwen4", "replay")
            or type(status.get("available")) is not bool):
        raise AccessError("service_mismatch")
    for field in ("online_limit", "model_seqs"):
        if type(status.get(field)) is not int or not 1 <= status[field] <= 1024:
            raise AccessError("service_mismatch")
    if status["model_seqs"] > status["online_limit"]:
        raise AccessError("service_mismatch")
    return status


@contextlib.contextmanager
def _connection(site):
    host, port = address(site.get("url"))
    pin = site.get("pin") or ""
    if not isinstance(pin, str):
        raise AccessError("tls")
    pin = pin.lower()
    try:
        context = _context(host, port, pin)
        with contextlib.closing(http.client.HTTPSConnection(host, port, timeout=TIMEOUT, context=context)) as conn:
            conn.connect()
            if pin and not hmac.compare_digest(
                    hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest(), pin):
                raise AccessError("tls")
            # Confirm identity and protocol before sending *any* secret. Do
            # not let HTTPConnection silently reconnect between the two.
            conn.auto_open = False
            conn.request("GET", "/v1/info")
            with conn.getresponse() as reply:
                status = _validate(site, _json(reply))
            yield conn, status
    except AccessError:
        raise
    except ssl.SSLError:
        raise AccessError("tls") from None
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        raise AccessError("network") from None


def _headers(site, token, error):
    if not site.get("service_id"):
        raise AccessError("service_mismatch")
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise AccessError(error)
    return {"Authorization": "Bearer " + token, "X-Skydive-Service": site["service_id"]}


def _request(site, path, token, *, enroll=False):
    with _connection(site) as (conn, status):
        if path == "info" and token is None:
            return status
        headers = _headers(site, token, "invalid_invite" if enroll else "invalid_device")
        conn.request("GET" if path == "info" else "POST", "/v1/" + path, headers=headers)
        with conn.getresponse() as reply:
            return _json(reply)


def info(site, token=None):
    """Read status without creating a desktop or spending a ticket."""
    status = _validate(site, _request(site, "info", token))
    if token is not None:
        # These fields can reach settings or the local --check receipt. Do not
        # forward arbitrary strings, including accidentally reflected tokens.
        device = status.get("device_id")
        if not isinstance(device, str) or not re.fullmatch("[0-9a-f]{16}", device):
            raise AccessError("service_mismatch")
        for field in ("online", "model_active", "model_waiters"):
            if type(status.get(field)) is not int or not 0 <= status[field] <= 1024:
                raise AccessError("service_mismatch")
        if (type(status.get("load_known", False)) is not bool
                or status["online"] > status["online_limit"]
                or status["model_active"] > status["model_seqs"]
                or status["model_active"] + status["model_waiters"] > status["online"]):
            raise AccessError("service_mismatch")
    return status


def enroll(site, invitation=None):
    grant = _request(site, "enroll", site.get("invite") if invitation is None else invitation, enroll=True)
    token = grant.get("token")
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise AccessError("invalid_device")
    return token


def revoke(site, token):
    _request(site, "revoke", token)


def bridge(tcp, tls, stop, *, server):
    """Serialize OpenSSL calls without holding the lock during network waits."""
    tls.setblocking(False)
    tls.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    lock = threading.Lock()

    def io(op, arg):
        deadline = time.monotonic() + tunnel.TIMEOUT
        while not stop.is_set() and time.monotonic() < deadline:
            with lock:
                try:
                    return op(arg)
                except ssl.SSLWantReadError:
                    read = True
                except ssl.SSLWantWriteError:
                    read = False
            select.select([tls] if read else [], [] if read else [tls], [], .25)
        raise TimeoutError

    def send(data):
        left = memoryview(data)
        while left:
            n = io(tls.send, left)
            if n <= 0:
                raise EOFError
            left = left[n:]

    tunnel._bridge(tcp, lambda n: io(tls.recv, n), send, server=server, stop=stop, hello_done=True)


class DesktopStatus(dict):
    """Keep in-process signalling separate from public JSON status fields."""
    def __init__(self, status, closed):
        super().__init__(status)
        self.closed = closed
        self.bridge_id = None
        self.denial = None


def _upgrade(conn, site, lease, status=None):
    headers = _headers(site, lease.get("ticket"), "invalid_ticket")
    headers.update(Connection="Upgrade", Upgrade=UPGRADE)
    notify = status is not None and status["admission"] == "request-fifo-v1"
    if notify:
        headers["X-Skydive-Notify"] = "close-v1"
    conn.request("GET", "/v1/desktop", headers=headers)
    with conn.getresponse() as reply:
        if reply.status != 101:
            _json(reply)
            raise AccessError("network")
        if reply.getheader("Upgrade") != UPGRADE or conn.sock is None:
            raise AccessError("service_mismatch")
        if notify:
            marker = reply.getheader("X-Skydive-Bridge")
            if marker is not None and not re.fullmatch("[0-9a-f]{64}", marker):
                raise AccessError("service_mismatch")
            status.bridge_id = marker
    conn.sock.sendall(HANDSHAKE)
    return conn.sock


@contextlib.contextmanager
def _desktop(site, token, status=None):
    # Keep the checked/pinned TLS socket only for one immediate reservation
    # and its own upgrade. Never pool authenticated streams or retry a lease.
    with _connection(site) as (conn, _):
        checked = conn.sock
        headers = _headers(site, token, "invalid_device")
        headers["X-Skydive-Continue"] = "desktop"
        conn.request("POST", "/v1/sessions", headers=headers)
        with conn.getresponse() as reply:
            lease = _json(reply)
        if lease.get("continue_here") is True:
            if checked is None or conn.sock is not checked:
                raise AccessError("network")
            yield _upgrade(conn, site, lease, status)
            return
    # Old gateways send Connection: close. Check the site and certificate
    # afresh, then spend the *same* ticket, exactly as in the original flow.
    with _connection(site) as (conn, _):
        yield _upgrade(conn, site, lease, status)


@contextlib.contextmanager
def gateway(site, token):
    """Preflight without reserving a slot. Wait for a genuine local session."""
    stop = threading.Event()
    status = DesktopStatus(info(site, token), stop)
    if not status["available"]:
        raise AccessError("busy")
    key = secrets.token_urlsafe(32)
    errors = []
    with socket.socket() as listener:
        tunnel._bind_local(listener)
        listener.settimeout(.25)
        listener.listen(1)

        def accept():
            try:
                while not stop.is_set():
                    try:
                        tcp, _ = listener.accept()
                    except socket.timeout:
                        continue
                    with tcp:
                        tcp.settimeout(3)
                        with tcp.makefile("rb", buffering=0) as incoming:
                            line = incoming.readline(256)
                        if not hmac.compare_digest(line, f"session:{key} near\n".encode()):
                            continue
                        if stop.is_set():
                            return
                        listener.close()
                        with _desktop(site, token, status) as tls:
                            bridge(tcp, tls, stop, server=False)
                        return
            except AccessError as exc:
                status.denial = failure_code(exc)
                errors.append(exc)
            except (OSError, ValueError, EOFError):
                pass
            finally:
                stop.set()

        worker = threading.Thread(target=accept, daemon=True, name="desktop-gateway")
        relay = f"{tunnel.HOST}:{listener.getsockname()[1]}"
        worker.start()
        try:
            yield relay, key, status
        except Exception:
            if errors:
                raise errors[0] from None
            raise
        finally:
            stop.set()
            listener.close()
            worker.join(timeout=1)
