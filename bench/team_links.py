"""Replay real, packaged Windows TLS clients with bounded local network impairment.

Every case gets a disposable loopback service, site file and local user profile.
Each slot has an independent temporary installation, reused across cases.
No external destination, physical desktop, device credentials or models.
"""
import argparse
from collections import Counter
from contextlib import contextmanager, ExitStack
from dataclasses import asdict
import json
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import patch
import zipfile

from bench import team_soak as soak
from bench.concurrent import run, timings
from bench.link_delay import Link, Profile
from bench.team_recovery import events, require, wait_until
from bench.team_smoke import replay_transport, start
from deploy import diagnose, gateway, provision, release

LOCAL = Profile(0, 0, 1024*1024)
MIDDLE = Profile(18, 3, 4096)
REMOTE = Profile(55, 12, 1024)
SCENARIOS = {
    **{f"{label}-{width}": (width, profile, None) for label, profile in
       (("local", LOCAL), ("delay", REMOTE)) for width in (1, 4, 8)},
    "middle-8": (8, MIDDLE, None),
    "mixed-8": (8, REMOTE, None),
    "stop-up": (8, MIDDLE, "up"),
    "stop-down": (8, MIDDLE, "down"),
}


def one_slot(tasks, n):
    return json.loads((tasks/str(n)/"result.json").read_bytes())


def interrupted(path, tasks):
    client, = diagnose.summarize(tasks/"1"/"events.jsonl", "client")["sessions"]
    rows = [r for r in events(path)
            if diagnose.trace_id(diagnose.session_key(r["session"])) == client["trace"]]
    counts = Counter(r["kind"] for r in rows)
    require(client["closed"] and client["trace"] and counts["connect"] == counts["disconnect"] == 1,
            "stopped session mismatch")
    expected = ("stop_to_release_ms", "stop_to_ctrl_ms", "stop_to_retired_ms")
    delays = {k: client["metrics"][k]["p50"] for k in expected if k in client["metrics"]}
    return dict(delays=delays, receipts=counts["did"], sent_actions=counts["action"],
                cancelled=counts["model_cancel"], grants=counts["model_acquire"])


def group_metrics(rows):
    return {key: timings([row for row in rows if row["mode"] == key]) for key in ("text", "wav")}


def samples(reports):
    # Preserve per-task durations so percentiles can be pooled across repeats.
    # Never copy URLs, transcripts, identifiers or wall clock timestamps.
    keys = ("slot", "mode", "ok", "heard_ms", "first_action_ms", "first_action_from_start_ms", "done_ms")
    return [dict(round=n, **{k: row[k] for k in keys})
            for c in reports for n, row in enumerate(c["rounds"], 1) if not row["stopped"]]


@contextmanager
def installations(client, out, width):
    """Extract once per slot, not once per connection. Only under a new directory."""
    provision.validate_client(client)
    with tempfile.TemporaryDirectory(dir=out, prefix="bases-") as tmp:
        copies = Path(tmp)
        with zipfile.ZipFile(client) as z:
            for i in range(1, width+1):
                z.extractall(copies/str(i))
        yield copies
        for i in range(1, width+1):
            app = copies/str(i)/"Skydive"
            if (app/".local/sites.json").exists() or (app/"runs").exists():
                raise RuntimeError("Unexpected state in disposable client")


def provision_slots(stack, kit, copies, indices):
    # The real packaging function appends exactly this file to the unconfigured ZIP.
    # An enrollment or site switch must never bleed into a subsequent trial.
    member = "Skydive/.local/sites.json"
    with zipfile.ZipFile(kit) as z:
        config = z.read(member)
    for i in indices:
        target = copies/str(i)/member
        with target.open("xb") as f:
            stack.callback(target.unlink)
            f.write(config)


def scenario(client, audio, local, name, turns, details, copies):
    width, profile, direction = SCENARIOS[name]
    count = 1 if direction else turns
    service, tasks = local/"service", local/"tasks"
    details.update(scenario=name, clients=width, rounds=count, profile=asdict(profile))
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, LOCALAPPDATA=str(local/"profiles")))
        transport = replay_transport(client, local)
        details["transport_sha256"] = release.digest(transport)
        registry, url = start(stack, service, audio, transport=transport)
        lanes = {}
        split = direction or name in ("middle-8", "mixed-8")
        for label, selected, indices in (
                ("first", profile, range(1, 2 if split else width+1)),
                ("peers", MIDDLE, range(2, width+1) if split else ())):
            if not indices:
                continue
            lanes[label] = stack.enter_context(Link(url, selected))
            kit = local/(label+".zip")
            gateway.package(registry, client, lanes[label].url, service/"invite", service/"cert.pem", kit)
            provision_slots(stack, kit, copies, indices)

        def stall(index, workers):
            if direction:
                # The coordinator publishes the common start 500 ms ahead.
                # Stall only slot 1 and only after the initial text request.
                lanes["first"].pause(direction, time.monotonic()+.62, 1.4)

        log = service/"backend/events.jsonl"
        try:
            t = run(None, tasks, width, count, None if direction else audio, 280 if direction else None,
                    35, installations=copies, rotate=not direction, on_barrier=stall)
        finally:
            if (tasks/"summary.json").is_file():
                summary = json.loads((tasks/"summary.json").read_bytes())
                details["tasks"] = {k: summary[k] for k in ("expected", "correct", "missing", "failed",
                                    "wrong", "duplicate", "transcripts", "matched", "stopped",
                                    "stop_ack_ms", "steps_after_stop", "max_start_skew_ms")}
            details["links"] = {k: dict(profile=asdict(link.profile), directions=link.counts)
                                for k, link in lanes.items()}
        wait_until(lambda: sum(r["kind"] == "disconnect" for r in events(log)) == width)
        details["new_devices"] = len(registry.inventory()["devices"])
        require(details["new_devices"] == width, "expected one fresh temporary device per slot")
        backend = details["server"] = soak.server_report(log)
        require(t["ok"] and t["correct"] == t["expected"] and not t["wrong"] and not t["duplicate"],
                "incomplete or incorrect tasks")
        require(backend["all_disconnected"] and backend["clients"] == width
                and backend["max_active"] <= 4 and not backend["fifo_violations"]
                and not backend["lifecycle_errors"] and not backend["leaked"], "invalid scheduler state")
        reports = [one_slot(tasks, i) for i in range(1, width+1)]
        details["frame_workers"] = sum(c.get("frame_worker") is True for c in reports)
        require(details["frame_workers"] == width, "unverified capture thread")
        if direction:
            data = details["interruption"] = interrupted(log, tasks)
            link = lanes["first"].counts[direction]
            require(link["delayed"] and link["max_blocked_ms"] >= 500 and not t["steps_after_stop"]
                    and not data["receipts"] and t["stopped"] == 1
                    and data["delays"]["stop_to_retired_ms"] >= 500, "missed stop or late input")
            times = data["delays"]
            require(times["stop_to_release_ms"] <= times["stop_to_ctrl_ms"] <= times["stop_to_retired_ms"],
                    "invalid cancellation order")
            require(0 <= data["sent_actions"] <= data["grants"] <= 1, "unexpected delayed action")
        else:
            goals = dict(clients=width, rounds=count, min_steps=count, min_minutes=0)
            slots = [soak.client_report(tasks/str(i), i, count) for i in range(1, width+1)]
            checks = details["checks"] = soak.verify(backend, slots, t, goals)
            require(all(checks.values()), "incomplete task or invalid ordering")
            details["paired"] = len(soak.paired_diagnoses(log, tasks, goals))
        rows = details["samples"] = samples(reports)
        details["timing"] = group_metrics(rows)
        if split:
            details["peers"] = group_metrics([r for r in rows if r["slot"] != 1])
            if not direction:
                details["first"] = group_metrics(reports[0]["rounds"])


def execute(client, audio, out, selected, *, rounds=4, repeat=1):
    if rounds < 4 or rounds%4 or rounds > 800 or repeat < 1 or not selected:
        raise ValueError("use full four-round cycles and at least one scenario")
    out.mkdir(parents=True, exist_ok=False)
    evidence = dict(schema="windows-local-links-v1", base_sha256=release.digest(client),
                    description="synthetic boards, test WAV, local TLS, simulated model/ASR",
                    rounds=rounds, repeat=repeat, scenarios=list(selected), runs=[], passed=False)
    try:
        width = max(SCENARIOS[key][0] for key in selected)
        with installations(client, out, width) as copies:
            for i in range(repeat):
                # Reverse each second pass, including the matched middle/mixed pair.
                for key in selected if i % 2 == 0 else reversed(selected):
                    row = dict(repetition=i+1, passed=False)
                    evidence["runs"].append(row)
                    with tempfile.TemporaryDirectory(dir=out, prefix="local-") as temp:
                        scenario(client, audio, Path(temp), key, rounds, row, copies)
                    row["passed"] = True
                    print("PASS", key, i+1, flush=True)
        evidence["passed"] = True
    finally:
        with (out/"evidence.json").open("x", encoding="utf8") as f:
            json.dump(evidence, f, indent=2, allow_nan=False)
            f.write("\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--client", type=Path, required=True)
    p.add_argument("--audio", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--only", choices=tuple(SCENARIOS), nargs="+", default=tuple(SCENARIOS))
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--rounds", type=int, default=4)
    args = p.parse_args()
    execute(args.client.resolve(), args.audio.resolve(), args.out.absolute(), args.only,
            rounds=args.rounds, repeat=args.repeat)
