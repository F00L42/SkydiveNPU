"""Private fixtures on loopback only. No system accounts, NPU or microphone."""
import contextlib
import datetime
import ipaddress
import json
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from deploy import gateway, relay


def certificate(folder, ip="127.0.0.1"):
    key = ec.generate_private_key(ec.SECP256R1())
    start = datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "local test")])
    cert = (x509.CertificateBuilder().issuer_name(name).subject_name(name)
            .serial_number(x509.random_serial_number()).public_key(key.public_key())
            .not_valid_before(start - datetime.timedelta(minutes=1))
            .not_valid_after(start + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]), False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .sign(key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (folder / "cert.pem").write_bytes(cert.public_bytes(pem))
    (folder / "key.pem").write_bytes(key.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return folder / "cert.pem", folder / "key.pem"


@pytest.fixture
def team(tmp_path):
    with local_team(tmp_path) as args:
        yield args


@contextlib.contextmanager
def local_team(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    cert, key = certificate(tmp_path)
    reg = gateway.Registry(tmp_path, create=True)
    invitation = tmp_path / "invite"
    reg.invite(invitation, 24)
    ready = tmp_path / "ready"
    live = tmp_path / "live.key"
    live.write_text(secrets.token_hex(32))
    with socket.socket() as backend:
        backend.bind(("127.0.0.1", 0))
        backend.listen()
        backend.settimeout(2)
        ready.write_text(json.dumps(dict(port=backend.getsockname()[1], admission="request-fifo-v1",
                                         mode="replay", clients=8, online_limit=8, model_seqs=4)))
        access = gateway.Access(reg, ready, live)
        with gateway.Gateway(("127.0.0.1", 0), access, cert, key) as g:
            site = dict(service_id=reg.service_id, url=f"https://127.0.0.1:{g.server_port}",
                        invite=invitation.read_text(), pin=gateway.fingerprint(cert), admission=access.admission)
            thread = threading.Thread(target=g.serve_forever, args=(.05,), daemon=True)
            thread.start()
            try:
                yield site, access, backend
            finally:
                g.shutdown()
                thread.join(2)


@contextlib.contextmanager
def failure(code):
    with pytest.raises(relay.AccessError) as caught:
        yield
    assert caught.value.code == code


def test_tls_identity_enrollment_and_revoke(team):
    site, access, backend = team
    assert relay.info({"url": site["url"], "pin": site["pin"]})["service_id"] == site["service_id"]
    for changes, error in ((dict(url=site["url"].replace("https:", "http:")), "url"),
                           (dict(pin="b"*64), "tls"), (dict(service_id="a"*32), "service_mismatch"),
                           (dict(admission="fifo-v2"), "service_mismatch"),
                           (dict(invite=secrets.token_urlsafe(32)), "invalid_invite")):
        with failure(error):
            relay.enroll(dict(site, **changes))
    assert not access.registry.inventory()["devices"]
    with ThreadPoolExecutor(max_workers=6) as pool:
        tokens = list(pool.map(relay.enroll, [site]*6))
    assert len(set(tokens)) == 6
    info = relay.info(site, tokens[0])
    assert info["available"] and info["online"] == 0 and info["model_seqs"] == 4
    assert info["device_id"] == access.registry.device(tokens[0])
    assert "device_id" not in relay.info(site)
    assert len(access.registry.inventory()["devices"]) == 6
    # Keeping a standby open and checking status should not start a desktop.
    with relay.gateway(site, tokens[0]):
        assert not access.tickets and not access.active
        backend.settimeout(.05)
        with pytest.raises(socket.timeout):
            backend.accept()
    group = access.registry.inventory()["invites"][0]["invite_id"]
    access.registry.withdraw(group=group, close=True)
    with failure("invalid_invite"):
        relay.enroll(site)
    relay.revoke(site, tokens[0])
    with failure("invalid_device"):
        relay.info(site, tokens[0])
    assert relay.info(site, tokens[1])["online"] == 0
    access.registry.withdraw(group=group)
    with failure("invalid_device"):
        relay.info(site, tokens[1])
    # Neither the registry nor the list command contains a usable secret.
    for secret in (site["invite"], *tokens):
        assert secret.encode() not in access.registry.path.read_bytes()
        assert secret not in json.dumps(access.registry.inventory())


def test_invitation_expiry_leaves_enrolled_device_until_its_own_expiry(team):
    site, access, _ = team
    token = relay.enroll(site)
    with access.registry.open() as db:
        db.execute("UPDATE groups_ SET expires=?", (int(time.time()) - 1,))
    with failure("invalid_invite"):
        relay.enroll(site)
    device = relay.info(site, token)["device_id"]
    ticket = relay._request(site, "sessions", token)["ticket"]
    with access.claim(ticket) as (_, _, stop):
        assert not stop.is_set()
        with access.registry.open() as db:
            db.execute("UPDATE devices SET expires=? WHERE id=?", (int(time.time()) - 1, device))
        access.refresh()
        assert stop.is_set()
    with failure("invalid_device"):
        relay.info(site, token)
    assert not access.active


def test_status_rejects_untrusted_output(team, monkeypatch):
    site, access, _ = team
    token = relay.enroll(site)
    info = access.info
    for invalid in (dict(online=token), dict(model_active=True),
                    dict(model_waiters=10**6), dict(device_id=token)):
        def reflected(device=None):
            return dict(info(device), **invalid) if device else info()
        monkeypatch.setattr(access, "info", reflected)
        with failure("service_mismatch"):
            relay.info(site, token)


def test_reservation_capacity_replay_and_expiry(team, monkeypatch):
    site, access, _ = team
    tokens = [relay.enroll(site) for _ in range(9)]
    def reserve(t):
        return relay._request(site, "sessions", t)["ticket"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        tickets = list(pool.map(reserve, tokens[:8]))
    assert not relay.info(site, tokens[8])["available"]
    with failure("busy"):
        reserve(tokens[8])
    with failure("device_busy"):
        reserve(tokens[7])
    with access.claim(tickets[0]):
        with pytest.raises(gateway.Denied, match="invalid_ticket"):
            with access.claim(tickets[0]):
                pytest.fail("ticket consumed twice")
    assert reserve(tokens[8])
    future = time.monotonic() + 31
    monkeypatch.setattr(gateway.time, "monotonic", lambda: future)
    with pytest.raises(gateway.Denied, match="invalid_ticket"):
        with access.claim(tickets[1]):
            pytest.fail("expired ticket accepted")
    assert not access.tickets


def test_team_package_never_contains_keys(tmp_path, team):
    site, access, _ = team
    archive, out = tmp_path / "blank.zip", tmp_path / "group.zip"
    with zipfile.ZipFile(archive, "x") as z:
        z.writestr("Skydive/Skydive.exe", b"synthetic")
        z.writestr("Skydive/runtime/app/deploy/sites.py", "")
        z.writestr("Skydive/runtime/app/deploy/relay.py", "")
    def pack(source, target):
        gateway.package(access.registry, source, site["url"], tmp_path/"invite", tmp_path/"cert.pem", target)
    pack(archive, out)
    with zipfile.ZipFile(out) as z:
        cfg = json.loads(z.read("Skydive/.local/sites.json"))
        item, = cfg["sites"]
        assert item == dict(site, name="演示服务", id=cfg["default"])
        assert [n for n in z.namelist() if ".local" in n] == ["Skydive/.local/sites.json"]
        assert access.key_file.read_bytes() not in z.read("Skydive/.local/sites.json")
    with pytest.raises(FileExistsError):
        pack(archive, out)
    with pytest.raises(ValueError):
        pack(out, tmp_path/"repacked.zip")


@pytest.mark.parametrize("legacy", [True, False])
def test_backend_mode_is_explicit_and_status_is_read_only(team, legacy):
    site, access, _ = team
    ready = json.loads(access.ready.read_text())
    ready.update(admission="fifo-v2", clients=4)
    ready.pop("online_limit")
    access.ready.write_text(json.dumps(ready))
    if legacy:
        access.admission = site["admission"] = "fifo-v2"
        assert relay.info(site)["online_limit"] == 4
    else:
        with failure("service_mismatch"):
            relay.info(site)
    access.ready.unlink()
    with failure("not_ready"):
        relay.info(site)


def test_datagrams_and_device_revocation(team):
    site, access, backend = team
    device = relay.enroll(site)
    with relay.gateway(site, device) as (address, key, _):
        assert key not in (device, access.key_file.read_text())
        host, port = address.split(":")
        with socket.create_connection((host, int(port)), timeout=3) as dll:
            dll.sendall(f"session:{key} near\n".encode())
            server, _ = backend.accept()
            with server, socket.socket(type=socket.SOCK_DGRAM) as client_udp, \
                    socket.socket(type=socket.SOCK_DGRAM) as server_udp:
                server.settimeout(3)
                assert server.recv(256) == b"session:" + access.key_file.read_bytes() + b" near\n"
                for s in (client_udp, server_udp):
                    s.bind(("127.0.0.1", 0))
                    s.settimeout(2)
                server.sendall(f"at 127.0.0.1:{server_udp.getsockname()[1]}\n".encode())
                client_udp.connect(relay.tunnel._address(dll.recv(256)))
                dll.sendall(f"at 127.0.0.1:{client_udp.getsockname()[1]}\n".encode())
                server_udp.connect(relay.tunnel._address(server.recv(256)))
                dll.sendall(b"open\n")
                assert server.recv(256) == b"open\n"
                for i in range(15):
                    payload = secrets.token_bytes(1380)
                    server_udp.send(payload)
                    client_udp.send(payload[::-1])
                    assert client_udp.recv(2048) == payload
                    assert server_udp.recv(2048) == payload[::-1]
                assert relay.info(site, device)["online"] == 1
                relay.revoke(site, device)
                assert dll.recv(256) == b""
                assert not access.active


ROOT = Path(__file__).resolve().parents[1]
DLL = ROOT / "upstream/FlashCUA/live/net/target/release/livenet.dll"


@pytest.mark.skipif(not DLL.is_file(), reason="Windows loopback needs livenet.dll")
def test_quic_against_v3_without_giving_the_dll_the_server_secret(team, tmp_path, monkeypatch):
    from server.frames import wire

    site, access, _ = team
    # Separate process: server and client DLLs read different LIVE_KEY values.
    monkeypatch.setenv("LIVENET", str(DLL))
    monkeypatch.setenv("LIVE_KEY", access.key_file.read_text())
    monkeypatch.delenv("CLIENTS", raising=False)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    access.ready = tmp_path / "backend/ready"
    access.admission = site["admission"] = "fifo-v2"
    proc = subprocess.Popen([sys.executable, "-m", "server.live", "--run", str(access.ready.parent),
                             "--fixed", "«done!»", "--port", str(port)], cwd=ROOT)
    try:
        limit = time.monotonic() + 12
        while not access.ready.exists() or not access.ready.stat().st_size:
            assert proc.poll() is None and time.monotonic() < limit
            time.sleep(.05)
        with relay.gateway(site, relay.enroll(site)) as (address, challenge, status):
            assert status["admission"] == "fifo-v2"
            monkeypatch.setenv("LIVE_KEY", challenge)
            net = wire.Net(str(DLL))
            with contextlib.closing(net.connect(address)) as link:
                kind, data = link.recv(3000)
                assert kind == wire.LOG and json.loads(data)["units"] == [1279, 735]
                link.send(wire.SAY, wire.say(1, "test"))
                link.send(wire.FRAME, wire.frame(7, 1, wire.NONE, 480, 320, 0,
                                                wire.whole(secrets.token_bytes(480 * 320 * 3))))
                limit = time.monotonic() + 8
                while time.monotonic() < limit:
                    item = link.recv(100)
                    if item and item[0] == wire.TOKENS:
                        [(n, frame, final, text)] = wire.parse_tokens(item[1])
                        if final:
                            assert (n, frame, text) == (1, 7, "«done!»")
                            break
                else:
                    pytest.fail("missing QUIC response")
    finally:
        proc.terminate()
        proc.wait(5)
