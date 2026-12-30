"""Rehearse one private ZIP, site upgrades and device lifetime on Windows.

Use a trusted local deploy.kit with its matching checkout. All connections are
loopback. Only the gateway's Python files are run from the ARM64 archive. The
model and ASR are Windows fixtures, as in bench.team_smoke.
"""
import argparse
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from unittest.mock import patch
import zipfile

from bench.concurrent import run
from bench.team_recovery import check, events, require, wait_until
from bench.team_smoke import certificate, replay_transport
from bench.team_soak import client_report, server_report, verify
from bench.windows_offline import ROOT, source_check
from deploy import gateway, layout, release, sites


PREVIOUS = "f3b7c9175f7d7ff1f89955fe4f586ba4c8fce1e5"
CONFIG = "Skydive/.local/sites.json"


def verify_delivery(base, private, site):
    """A fresh invitation must be the only addition to the verified ZIP."""
    with zipfile.ZipFile(base) as original, zipfile.ZipFile(private) as delivered:
        names = original.namelist()
        require(CONFIG not in names and delivered.namelist() == [*names, CONFIG],
                "Expected only one added site configuration")
        for name in names:
            require(original.read(name) == delivered.read(name), "Changed base client")
        require(json.loads(delivered.read(CONFIG)) == dict(version=1, default="default", sites=[site]),
                "Unexpected fields or values in distributed site")


def probe(home, expected="ready"):
    # Never count an old receipt if the new invocation fails before writing.
    (home / "runs/check.json").unlink(missing_ok=True)
    require(check(home, expected == "ready") == expected, f"Expected {expected} on device check")


def prepare_gateway(folder, files=None):
    for module in ("__init__", "gateway", "relay", "tunnel", "provision"):
        name = f"deploy/{module}.py"
        path = folder / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(files[name] if files is not None else subprocess.check_output(
            ["git", "show", f"{PREVIOUS}:{name}"], cwd=ROOT))


def gateway_command(local, mode, *args):
    # Launch the interpreter directly so terminate() also closes the TCP listener.
    return [sys._base_executable, "-E", "-S", "-u", "-m", "deploy.gateway", mode,
            "--state", local / "auth", *args]


def admin(folder, mode, *args):
    return subprocess.run(gateway_command(folder.parent, mode, *args), cwd=folder,
                          capture_output=True, check=True, timeout=60,
                          creationflags=subprocess.CREATE_NO_WINDOW).stdout


@contextmanager
def process(log, command, cwd):
    with log.open("xb") as stream, subprocess.Popen(
            command, stdout=stream, stderr=subprocess.STDOUT, cwd=cwd,
            creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)


@contextmanager
def serve(folder, number, identity, port=0):
    local = folder.parent
    log = local / f"gateway-{number}.log"
    cmd = gateway_command(local, "serve", "--ready", local / "backend/ready",
                          "--key-file", local / "backend/live.key", "--cert", local / "cert.pem",
                          "--tls-key", local / "tls.key", "--listen", "127.0.0.1", "--port", str(port))
    with process(log, cmd, folder) as proc:
        def listening():
            require(proc.poll() is None, "Local gateway exited before readiness")
            data = log.read_bytes()
            return data.endswith(b"\n") and json.loads(data.splitlines()[0])

        status = wait_until(listening)
        require(status["service_id"] == identity and status["admission"] == layout.PROTOCOL
                and (not port or port == status["port"]), "Site changed on restart")
        yield status["port"]


def trial(local, audio):
    path, tasks = local / "backend/events.jsonl", local / "tasks"
    require(not events(path), "A check opened a desktop session")
    report = run(None, tasks, 8, 4, audio, None, 25, installations=local / "copies", rotate=True)
    wait_until(lambda: sum(r["kind"] == "disconnect" for r in events(path)) >= 8)
    server = server_report(path)
    clients = [client_report(tasks / str(i), i, 4) for i in range(1, 9)]
    checks = verify(server, clients, report, dict(clients=8, rounds=4, min_steps=4, min_minutes=0))
    require(all(checks.values()), f"Failed task checks: {checks}")
    return dict(correct=report["correct"], matched_wav=report["matched"], max_active=server["max_active"],
                grants=server["events"]["model_acquire"], receipts=server["events"]["did"],
                fifo_violations=server["fifo_violations"], leaked=server["leaked"])


def rehearse(local, kit, audio, upgrade):
    current = local / "current"
    prepare_gateway(current, release.server_files(kit / layout.SERVER_NAME))
    first = current
    if upgrade:
        first = local / "previous"
        prepare_gateway(first)
    certificate(local)
    group = json.loads(admin(first, "init", "--invite-out", local / "first.invite",
                             "--invite-hours", "24", "--device-hours", "168"))
    identity = group["service_id"]
    base, private = kit / layout.CLIENT_NAME, local / "team-ui.zip"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        backend_port = sock.getsockname()[1]
    cmd = [sys.executable, "-m", "bench.team_replay", "--run", local / "backend",
           "--port", str(backend_port), "--transport", replay_transport(base, local), "--audio", audio]
    homes = [local / "copies" / str(i) / "Skydive" for i in range(1, 10)]
    with process(local / "backend.log", cmd, ROOT):
        wait_until((local / "backend/ready").is_file)
        with serve(first, 1, identity) as port:
            # Preserve one device from before the gateway replacement. Its
            # invitation will be closed before the new gateway starts.
            previous = local / "previous.zip"
            common = ("--client", base, "--url", f"https://127.0.0.1:{port}",
                      "--cert", local / "cert.pem", "--name", "Local")
            admin(first, "package", *common, "--invite-file", local / "first.invite", "--out", previous)
            with zipfile.ZipFile(previous) as z:
                z.extractall(local / "old")
            old = local / "old/Skydive"
            probe(old)
            admin(first, "close", "--invite-id", group["invite_id"])
            original = json.loads(admin(first, "list"))
            require(len(original["devices"]) == 1, "Unexpected original device count")

        with serve(current, 2, identity, port):
            probe(old)
            require(json.loads(admin(current, "list")) == original, "Original registration changed")
            invite = local / "team-ui.invite"
            group = json.loads(admin(current, "invite", "--invite-out", invite, "--invite-hours", "24"))
            admin(current, "package", *common, "--invite-file", invite, "--out", private)
            verify_delivery(base, private, dict(id="default", name="Local", service_id=identity,
                            url=f"https://127.0.0.1:{port}", pin=gateway.fingerprint(local / "cert.pem"),
                            invite=invite.read_text("ascii"), admission=layout.PROTOCOL))
            before = release.digest(private)
            with zipfile.ZipFile(private) as z:
                for home in homes:
                    z.extractall(home.parent)
            for home in homes[:8]:
                probe(home)
            chosen = sites.Book(homes[2] / ".local/sites.json").selected().inspect()["device_id"]
            admin(current, "close", "--invite-id", group["invite_id"])
            probe(homes[8], "invalid_invite")
            inventory = json.loads(admin(current, "list"))
            devices = {d["device_id"] for d in inventory["devices"] if d["invite_id"] == group["invite_id"]}
            require(chosen in devices and len(devices) == 8 and len(inventory["devices"]) == 9,
                    "Expected eight new devices")

        with serve(current, 3, identity, port):
            result = trial(local, audio)
            require(json.loads(admin(current, "list")) == inventory, "Unexpected re-enrollment")
            admin(current, "revoke", "--device-id", chosen)
            for home in homes[:8]:
                probe(home, "invalid_device" if home == homes[2] else "ready")
            probe(old)
            require(release.digest(private) == before, "Distribution changed")
            return dict(previous_device_reused=True, new_devices=len(devices), closed_invite_rejected=True,
                        after_restart=result, revoked_rejected=1, remaining_ready=7, unchanged_zip=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new JSON file, no device or invitation IDs")
    parser.add_argument("--upgrade", action="store_true", help="start from the pinned f3b7c91 gateway")
    a = parser.parse_args()
    if sys.platform != "win32" or a.out.exists():
        parser.error("Use Windows x64 and a new output file")
    kit, audio = a.kit.resolve(strict=True), a.audio.resolve(strict=True)
    evidence = dict(scope="Windows x64 loopback, one host, synthetic boards and fixture ASR/model, no NPU",
                    previous_gateway=PREVIOUS if a.upgrade else None, packages=source_check(kit))
    a.out.parent.mkdir(exist_ok=True, parents=True)
    with ExitStack() as stack:
        local = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=a.out.resolve().parent)))
        stack.enter_context(patch.dict(os.environ, LOCALAPPDATA=str(local / "profiles")))
        evidence.update(rehearse(local, kit, audio, a.upgrade))
    with a.out.open("x", encoding="utf8", newline="\n") as f:
        json.dump(evidence, f, indent=2)
        f.write("\n")
    print("PASS", a.out)


if __name__ == "__main__":
    main()
