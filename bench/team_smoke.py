"""Exercise packaged Windows clients on two isolated test gateways. No live desktop or NPU."""
import argparse
from contextlib import ExitStack
import datetime
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import wave
import zipfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from bench.concurrent import distribution, run
from deploy import gateway, release, sites


def replay_transport(client, local):
    """Run both ends on the trusted package's transport, without installing it."""
    with zipfile.ZipFile(client) as z:
        members = [m for m in z.infolist() if m.filename == release.TRANSPORT]
        if len(members) != 1 or not 0 < members[0].file_size <= 64*1024**2:
            raise ValueError("Expected one Windows transport DLL in the base ZIP")
        data = z.read(members[0])
    release.check_pe(data)
    path = local/"livenet.dll"
    with path.open("xb") as f:
        f.write(data)
    return path


def certificate(folder):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Local simulation")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=1))
            .not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False).sign(key, hashes.SHA256()))
    (folder / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (folder / "tls.key").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def start(stack, folder, audio, *, transport, processes=None):
    folder.mkdir()
    certificate(folder)
    registry = gateway.Registry(folder / "state", create=True)
    registry.invite(folder / "invite", 1)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    backend = folder / "backend"

    def spawn(module, *args):
        log = folder / (module + ".log")
        stream = stack.enter_context(log.open("wb"))
        proc = stack.enter_context(subprocess.Popen([sys.executable, "-m", module, *args],
                                  stdout=stream, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW))
        stack.callback(proc.terminate)
        end = time.monotonic() + 20
        while time.monotonic() < end and proc.poll() is None:
            if module == "bench.team_replay" and (backend / "ready").is_file():
                status = json.loads((backend / "ready").read_text("utf8"))
            elif module == "deploy.gateway" and log.read_bytes().startswith(b'{"port":'):
                status = json.loads(log.read_text("utf8").splitlines()[0])
            else:
                time.sleep(.08)
                continue
            if processes is not None:
                # A Windows venv may insert a small redirector process.
                processes[module] = status["pid"]
            return status
        raise RuntimeError(f"Local {module} did not become ready (process exit code {proc.poll()})")

    spawn("bench.team_replay", "--run", backend, "--port", str(port), "--audio", audio,
          "--transport", transport)
    status = spawn("deploy.gateway", "serve", "--state", folder / "state", "--ready", backend / "ready",
                   "--key-file", backend / "live.key", "--cert", folder / "cert.pem",
                   "--tls-key", folder / "tls.key", "--port", "0")
    return registry, "https://127.0.0.1:" + str(status["port"])


def events(folder):
    path = folder / "backend/events.jsonl"
    return [json.loads(s) for s in path.read_text("utf8").splitlines()] if path.exists() else []


def metrics(rows):
    events = [e for e in rows if e["kind"] == "model_acquire"]
    order = [e["seq"] for e in events]
    waits = [e["wait_ms"] for e in events]
    return dict(connections=sum(e["kind"] == "connect" for e in rows),
                sessions=len({e["session"] for e in events}),
                turns=len(order), max_active=max((e["active"] for e in events), default=0),
                waiting_at_capacity=max((e.get("waiting", 0) for e in rows if e.get("active") == 4), default=0),
                fifo=order == sorted(set(order)), queue_ms=distribution(waits),
                longest_wait_ms=max(waits, default=None),
                timeouts=sum(e["kind"] == "model_timeout" for e in rows))


def quiet_peers(root, installs, backend):
    """Four real EXEs send 20 ms silent packets while two others give orders."""
    work = root / "silence"
    work.mkdir()
    wav = work / "quiet.wav"
    with wave.open(str(wav), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(32000 * 14))
    initial = len(events(backend))
    with ExitStack() as stack:
        workers = []
        for i in range(3, 7):
            home = installs / str(i) / "Skydive"
            path = work / f"plan-{i}.json"
            dest = work / str(i)
            path.write_text(json.dumps(dict(slot=i, large=True, wav=str(wav), timeout=20, stop_ms=12000,
                                            out=str(dest), go=str(work / "go.json"))), encoding="utf8")
            proc = stack.enter_context(subprocess.Popen([home / "Skydive.exe", "--bench-plan", path], cwd=home))
            stack.callback(proc.terminate)
            workers.append((proc, dest))
        limit = time.monotonic() + 20
        while not all((dest / "ready.json").exists() for _, dest in workers):
            if time.monotonic() > limit or any(p.poll() is not None for p, _ in workers):
                raise RuntimeError("Silent clients did not connect")
            time.sleep(.1)
        signal = work / "go.tmp"
        signal.write_text(json.dumps(dict(at=time.time() + .3)), encoding="ascii")
        signal.replace(work / "go.json")
        time.sleep(1)
        tasks = run(None, work / "speakers", 2, 1, None, None, 14, installations=installs)
        if not tasks["ok"] or any(p.poll() is not None for p, _ in workers):
            raise RuntimeError("Expected two successful tasks with four silent peers")
        for proc, dest in workers:
            if proc.wait(timeout=15) or json.loads((dest / "result.json").read_text("utf8"))["clicks"]:
                raise RuntimeError("An idle client was interrupted or acted")
    rows = events(backend)[initial:]
    silent = {e["session"] for e in rows if e["kind"] == "asr_connected"}
    active = {e["session"] for e in rows if e["kind"] == "model_acquire"}
    if len(silent) != 4 or len(active) != 2 or silent & active:
        raise RuntimeError("Idle audio held a generation permit")
    return dict(silent_streams=len(silent), correct=tasks["correct"], silent_turns=0, A=metrics(rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = args.out.resolve()
    root.mkdir(parents=True, exist_ok=False)
    with ExitStack() as stack:
        # Do not retain test TLS keys, invitations, credentials or provisioned
        # client copies, including after a failed assertion.
        local = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=root, prefix="local-")))
        stack.enter_context(patch.dict(os.environ, LOCALAPPDATA=str(local / "profiles")))
        a, b = local / "A", local / "B"
        package = local / "private.zip"
        installs = local / "copies"
        transport = replay_transport(args.client, local)
        reg, url = start(stack, a, args.audio.resolve(), transport=transport)
        gateway.package(reg, args.client, url, a / "invite", a / "cert.pem", package)
        with zipfile.ZipFile(package) as z:
            if [i for i in z.namelist() if "/.local/" in i and "example" not in i] != ["Skydive/.local/sites.json"]:
                raise RuntimeError("Unexpected local config")
            for i in range(1, 10):
                z.extractall(installs / str(i))
        results = dict(platform="Windows x64, independent installations on one host",
                       clients="packaged EXE, synthetic screens, SAPI prerecorded PCM",
                       models="simulated board/PCM recognition, 650 ms per turn, no NPU",
                       transport_sha256=release.digest(transport),
                       base_sha256=hashlib.sha256(args.client.read_bytes()).hexdigest(),
                       team_sha256=hashlib.sha256(package.read_bytes()).hexdigest(), scenarios={})

        def probe_full():
            home = installs / "9/Skydive"
            outcome = subprocess.run([home / "Skydive.exe", "--check"], cwd=home, timeout=15)
            status = json.loads((home / "runs/check.json").read_text("utf8"))["status"]
            if outcome.returncode != 3 or status != "busy":
                raise RuntimeError("Ninth client should report busy")
            results["ninth_check"] = status

        def trial(name, n=6, rounds=1, *, wav=False, mixed=False, stop=None, split=False):
            before = [len(events(x)) for x in (a, b)]
            report = run(None, root / name, n, rounds, args.audio if wav else None, stop, 18,
                         mixed=mixed, installations=installs, before_start=probe_full if n == 8 else None)
            after = [metrics(events(x)[k:]) for x, k in zip((a, b), before)]
            if [r["connections"] for r in after] != [n-int(split), int(split)]:
                raise RuntimeError("Incorrect service routing")
            if not report["ok"] or any(not r["fifo"] or r["max_active"] > 4 or r["timeouts"] for r in after):
                raise RuntimeError(f"{name} failed")
            keys = ("clients", "rounds", "expected", "complete", "correct", "missing", "failed",
                    "wrong", "duplicate", "transcripts", "matched", "stopped", "stop_ack_ms",
                    "steps_after_stop", "max_start_skew_ms", "timing", "by_mode")
            summary = {k: report[k] for k in keys if k in report}
            summary.update(A=after[0], B=after[1] if split else None)
            results["scenarios"][name] = summary
            results["devices_on_A"] = len(reg.inventory()["devices"])
            (root / "evidence.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf8")
            return after[0]

        first = trial("text", rounds=3)
        if (first["max_active"], first["waiting_at_capacity"], results["devices_on_A"]) != (4, 2, 6):
            raise RuntimeError("Expected six devices, four active and two waiting")
        trial("voice", rounds=3, wav=True)
        trial("mixed", rounds=2, wav=True, mixed=True)
        trial("stop_text", stop=250)
        trial("stop_voice", wav=True, stop=850)
        reg_b, url_b = start(stack, b, args.audio.resolve(), transport=transport)
        home = installs / "5/Skydive"
        book = sites.Book(home / ".local/sites.json")
        old = book.selected().site
        candidate, _ = book.discover(url_b, "B", gateway.fingerprint(b / "cert.pem"))
        sites.Target(book.folder, candidate).check((b / "invite").read_text("ascii"))
        book.remember(candidate)
        subprocess.run([home / "Skydive.exe", "--check"], cwd=home, timeout=15, check=True)
        if events(b):
            raise RuntimeError("Connection test consumed a session")
        trial("switch_to_B", wav=True, split=True)
        if len(reg_b.inventory()["devices"]) != 1:
            raise RuntimeError("Device registration was not reused")
        book.remember(old)
        trial("return_to_A")
        if results["devices_on_A"] != 6:
            raise RuntimeError("Reconnect should not re-enroll")
        results["silence"] = quiet_peers(root, installs, a)
        trial("eight", n=8, wav=True)
        print("PASS", root / "evidence.json")


if __name__ == "__main__":
    main()
