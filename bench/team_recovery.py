"""Drop one owned synthetic test client. Verify the other seven and recovery.

Windows only. Runs a private TEAM service and a fresh, temporary registry,
never a supplied service or registry. Use a trusted, unconfigured local kit.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import zipfile

from bench.concurrent import run
from bench.team_smoke import replay_transport, start
from bench.team_soak import server_report
from deploy import diagnose, gateway, release
from server.frames import now


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def events(path):
    # The service appends one line at a time while we sample. Do not try to
    # parse a final write until it is complete.
    if not path.is_file():
        return []
    data = path.read_bytes()
    return [json.loads(line) for line in data[:data.rfind(b"\n")+1].splitlines()]


def wait_until(fn, timeout=25):
    until = time.monotonic()+timeout
    while time.monotonic() < until:
        result = fn()
        if result:
            return result
        time.sleep(.018)
    raise TimeoutError(f"Missing transition: {fn.__name__}")


def check(home, allowed):
    # Run only in the new installation under a temporary local profile.
    p = subprocess.run([home/"Skydive.exe", "--check"], cwd=home, timeout=25)
    status = json.loads((home/"runs/check.json").read_bytes())
    require(status["ok"] is allowed and p.returncode == (0 if allowed else 1),
            "Unexpected device check result")
    return status.get("access", status["status"])


def map_sessions(folder, base):
    trace = {}
    for i in range(8):
        values = [e["trace"] for e in events(folder/str(i+1)/"events.jsonl")
                  if e["kind"] == "admission"]
        if len(values) != 1:
            return None
        trace[values[0]] = i
    sessions = {k: trace.get(diagnose.session_key(k)) for k in base}
    require(set(sessions.values()) == set(range(8)), "Ambiguous session ownership")
    return sessions


def target(rows, kind):
    """Choose by observed state, never by assuming a slot won a race."""
    active = [r["session"] for r in rows if r["kind"] == "model_acquire"]
    pending = [r["session"] for r in rows if r["kind"] == "model_enter" and r["session"] not in active]
    if len(active) == len(pending) == 4 and not any(r["kind"] == "model_release" for r in rows):
        return active[-1] if kind == "active" else pending[-1]


def health(trial, failed):
    codes = trial["exit_codes"]
    require(len(codes) == 8 and codes[failed] != 0 and sum(x == 0 for x in codes) == 7
            and trial["correct"] == 7 and trial["wrong"] == trial["duplicate"] == 0
            and not trial["ok"], "Unexpected effect on the peer group")


def disruption(folder, installs, log, kind, on_revoke):
    count = len(events(log))
    snapshot = {}

    def disturb(workers):
        def fresh():
            connected = [r["session"] for r in events(log)[count:] if r["kind"] == "connect"]
            return len(connected) == 8 and map_sessions(folder, connected)

        index = wait_until(fresh, 6)
        if kind == "revoked":
            sid, = [sid for sid, i in index.items() if i == 0]
            snapshot.update(at=now(), sid=sid, slot=0)
            on_revoke()
            # Do not start tasks on the remaining installations until this
            # temporary device has actually exited.
            workers[0].wait(timeout=20)
        else:
            sid = wait_until(lambda: target(events(log)[count:], kind), 6)
            slot = index[sid]
            require(workers[slot].poll() is None, "Target client already exited")
            snapshot.update(at=now(), sid=sid, slot=slot)
            # Only the Popen object returned for a dedicated test EXE started
            # by this run. No system process enumeration or PID lookup.
            workers[slot].terminate()
            workers[slot].wait(timeout=5)
        snapshot["exit_ms"] = now()-snapshot["at"]

    with ThreadPoolExecutor(max_workers=1) as executor:
        futures = []

        def armed(n, workers):
            if kind == "revoked":
                disturb(workers)
            else:
                futures.append(executor.submit(disturb, workers))

        trial = run(None, folder, 8, 1, None, None, 30, installations=installs, on_barrier=armed)
        for f in futures:
            f.result()
    health(trial, snapshot["slot"])

    def complete():
        rows = events(log)[count:]
        return sum(e["kind"] == "disconnect" for e in rows) == 8 and rows

    rows = wait_until(complete)
    own = [r for r in rows if r["session"] == snapshot["sid"]]
    before = Counter(r["kind"] for r in own if r["at"] <= snapshot["at"])
    after = Counter(r["kind"] for r in own if r["at"] > snapshot["at"])
    expected = dict(active=(1, 1), queued=(1, 0), revoked=(0, 0))[kind]
    require((before["model_enter"], before["model_acquire"]) == expected
            and not before["model_release"] and not before["action"], "Missed requested disruption")
    require(before["did"] + after["did"] == 0, "Unexpected receipt from interrupted client")
    end, = [r for r in own if r["kind"] == "disconnect"]
    release_at = next((r["at"] for r in own if r["kind"] == "model_release"), None)
    return dict(peers_ok=trial["correct"], interrupted=1, expected=8, status=kind,
                before_acquire=before["model_acquire"], after_acquire=after["model_acquire"],
                after_action=after["action"], after_did=after["did"], cancelled=after["model_cancel"],
                notices=after["gateway_disconnect"],
                process_exit_ms=round(snapshot["exit_ms"], 2),
                released_ms=round(release_at-snapshot["at"], 2) if release_at else None,
                disconnected_ms=round(end["at"]-snapshot["at"], 2))


def immediate_cleanup(rows):
    return ([r["status"] for r in rows] == ["active", "queued", "revoked"]
            and all(r["notices"] == 1 and r["after_acquire"] == 0 and r["after_action"] == 0
                    and r["after_did"] == 0 and r["peers_ok"] == 7 for r in rows)
            and rows[0]["released_ms"] is not None and rows[1]["cancelled"] == 1)


def execute(client, audio, out, *, allow_legacy=False):
    out.mkdir(parents=True, exist_ok=False)
    result = dict(mode="Windows loopback, virtual boards and local test authorizations only",
                  base_sha256=release.digest(client), disruptions=[], recovery=[], ok=False)
    try:
        with ExitStack() as stack:
            local = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=out, prefix="local-")))
            stack.enter_context(patch.dict(os.environ, LOCALAPPDATA=str(local/"profiles")))
            service, copies = local/"service", local/"copies"
            transport = replay_transport(client, local)
            result["transport_sha256"] = release.digest(transport)
            registry, url = start(stack, service, audio, transport=transport)
            kit = local/"private.zip"
            gateway.package(registry, client, url, service/"invite", service/"cert.pem", kit)
            with zipfile.ZipFile(kit) as z:
                for i in range(1, 10):
                    z.extractall(copies/str(i))
            home = copies/"1"/"Skydive"
            require(check(home, True) == "ready", "Cannot prepare temporary device")
            first, = registry.inventory()["devices"]
            log = service/"backend/events.jsonl"

            def revoke():
                registry.withdraw(device=first["device_id"])

            def recovered(name, n):
                t = run(None, out/name, n, 1, audio, None, 25, installations=copies)
                require(t["ok"] and t["correct"] == t["matched"] == n,
                        "Failed full recovery after disruption")
                result["recovery"].append(dict(stage=name, correct=t["correct"], matched=t["matched"]))
                wait_until(lambda: server_report(log)["all_disconnected"])
                time.sleep(.7)  # allow the sampled capacity counter to drain

            for kind in ("active", "queued", "revoked"):
                result["disruptions"].append(disruption(out/kind, copies, log, kind, revoke))
                time.sleep(.7)
                if kind != "revoked":
                    recovered("reopen-"+kind, 8)
            before = len(registry.inventory()["devices"])
            result["revoked_probe"] = check(home, False)
            require(len(registry.inventory()["devices"]) == before == 8, "Unexpected enrollment")
            # Close enrollment for the temporary group. Existing valid clients
            # must still work. The ninth fresh copy must fail without a session.
            registry.withdraw(group=first["invite_id"], close=True)
            result["closed_invite_probe"] = check(copies/"9"/"Skydive", False)
            require(len(registry.inventory()["devices"]) == before, "Closed invitation accepted")
            require(allow_legacy or (result["closed_invite_probe"] == "invalid_invite" and
                                     result["revoked_probe"] == "invalid_device"),
                    "Expected explicit invitation and device denials")
            require(check(copies/"2"/"Skydive", True) == "ready", "Existing device became invalid")
            state = server_report(log)
            require(state["clients"] == 40 and state["all_disconnected"]
                    and state["max_active"] == 4 and not state["leaked"]
                    and not state["lifecycle_errors"] and not state["fifo_violations"],
                    "Incorrect recovery accounting")
            result.update(server=state, devices=before,
                          notified=immediate_cleanup(result["disruptions"]))
            require(allow_legacy or result["notified"], "Bridge did not cancel the departed desktop")
            result["ok"] = True
    finally:
        (out/"evidence.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf8")
    print("PASS", out/"evidence.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--allow-legacy", action="store_true",
                        help="historical transport only, do not require explicit close notification")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Use a trusted, unconfigured Windows x64 base ZIP")
    execute(args.client.resolve(), args.audio.resolve(), args.out.resolve(), allow_legacy=args.allow_legacy)
