"""Validate paired network, cancellation and recovery trials for one Windows kit.

Use only a trusted local kit and the synthetic WAV board. The test harness
runs on 127.0.0.1 with temporary devices and synthetic screens, no user input.
"""
import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path

from . import heartbeat, team_links, team_recovery, windows_offline
from .concurrent import distribution
from .link_delay import DEPTH
from .offline_report import CHECKS, WINDOWS, numbers, read, require
from .parallel import voice_round


def server(row, clients):
    events = Counter(row["events"])
    require(row["all_disconnected"] is True and row["clients"] == clients
            and events["connect"] == events["disconnect"] == clients
            and row["max_active"] == min(clients, 4)
            and row["leaked"] == row["lifecycle_errors"] == row["fifo_violations"] == 0
            and events["model_acquire"] == events["model_release"]
            and not any(events[k] for k in ("failed", "model_timeout", "receipt_timeout",
                                            "asr_busy", "asr_unavailable")),
            "unbalanced scheduler or unexpected service error")
    return events


def checked_samples(row, width, turns, stopped):
    expected = [(s, n) for s in range(1 + int(stopped), width + 1) for n in range(1, turns + 1)]
    samples = row["samples"]
    require([(s["slot"], s["round"]) for s in samples] == expected, "incomplete sample order")
    for item in samples:
        wav = voice_round(item["slot"], item["round"])
        require(item["ok"] is True and item["mode"] == ("wav" if wav else "text"), "invalid trial")
        numbers(item, "first_action_ms first_action_from_start_ms done_ms")
        if wav:
            numbers(item, "heard_ms")
            require(item["heard_ms"] <= item["first_action_ms"], "action before transcription")
        else:
            require(item["heard_ms"] is None, "unexpected transcription")
        require(item["first_action_ms"] <= min(item["first_action_from_start_ms"], item["done_ms"]),
                "invalid trial timing")
    require(team_links.group_metrics(samples) == row["timing"], "mismatched durations")
    return samples


def validate_run(row, dll):
    name = row["scenario"]
    width, profile, direction = team_links.SCENARIOS[name]
    turns = 1 if direction else 4
    total = width * turns - int(bool(direction))
    voice = 0 if direction else total // 2
    require(row["passed"] is True and row["transport_sha256"] == dll
            and row["clients"] == row["frame_workers"] == row["new_devices"] == width and row["rounds"] == turns
            and row["profile"] == asdict(profile), "wrong transport, profile or round count")
    t = row["tasks"]
    require(t["correct"] == t["expected"] == total and t["matched"] == t["transcripts"] == voice
            and t["stopped"] == int(bool(direction))
            and t["missing"] == t["wrong"] == t["duplicate"] == t["failed"] == 0, "partial tasks")
    counts = server(row["server"], width)
    require(counts["did"] == 2 * total and counts["heard"] == voice, "unexpected receipts")
    profiles = {"first": profile}
    if direction or name in ("middle-8", "mixed-8"):
        profiles["peers"] = team_links.MIDDLE
    require(set(profiles) == set(row["links"]), "wrong cohort")
    for label, wanted in profiles.items():
        lane = row["links"][label]
        require(lane["profile"] == asdict(wanted), "wrong peer conditions")
        for side in ("up", "down"):
            stats = lane["directions"][side]
            numbers(stats, "bytes segments delayed max_ms max_depth max_blocked_ms")
            require(stats["segments"] > 0 and stats["bytes"] > 0 and 1 <= stats["max_depth"] <= DEPTH,
                    "missing traffic or unbounded queue")
            if label == "first" and side == direction:
                require(stats["delayed"] > 0 and stats["max_blocked_ms"] >= 500, "missed stall")
            else:
                require(stats["delayed"] == 0, "stall leaked across cohorts")
    stop = None
    if direction:
        s = row["interruption"]
        metrics = numbers(s["delays"], "stop_to_release_ms stop_to_ctrl_ms stop_to_retired_ms")
        require(metrics["stop_to_release_ms"] <= metrics["stop_to_ctrl_ms"] <= metrics["stop_to_retired_ms"]
                and metrics["stop_to_retired_ms"] >= 500 and s["receipts"] == t["steps_after_stop"] == 0
                and 0 <= s["sent_actions"] <= s["grants"] <= 1
                and counts["action"] == 2 * total + s["sent_actions"], "invalid stop")
        stop = dict(**metrics, sent_actions=s["sent_actions"], receipts=0,
                    blocked_ms=row["links"]["first"]["directions"][direction]["max_blocked_ms"])
    else:
        require(row["paired"] == width and all(row["checks"][k] is True for k in CHECKS if k != "paired")
                and counts["model_enter"] == counts["model_acquire"] == counts["action"] == 2 * total,
                "incomplete paired run")
    return checked_samples(row, width, turns, bool(direction)), stop


def links(data, hashes, repeat):
    order = list(team_links.SCENARIOS)
    planned = [(i + 1, s) for i in range(repeat) for s in order[::1 if i % 2 == 0 else -1]]
    require(data["schema"] == "windows-local-links-v1" and data["base_sha256"] == hashes[WINDOWS]
            and data["passed"] is True and data["rounds"] == 4 and data["repeat"] == repeat
            and data["scenarios"] == order and [(r["repetition"], r["scenario"])
            for r in data["runs"]] == planned, "mixed, missing or reordered scenarios")
    groups = {}
    for name in order:
        samples, stops, waits, peaks, skew = [], [], [], [], []
        for run in data["runs"]:
            if run["scenario"] != name:
                continue
            rows, stop = validate_run(run, hashes["livenet.dll"])
            samples.extend(rows)
            if stop:
                stops.append(stop)
            waits.append(numbers(run["server"], "max_model_wait_ms")["max_model_wait_ms"])
            peaks.append(numbers(run["server"], "max_active")["max_active"])
            skew.append(numbers(run["tasks"], "max_start_skew_ms")["max_start_skew_ms"])
        width, profile, _ = team_links.SCENARIOS[name]
        result = groups[name] = dict(clients=width, first_profile=asdict(profile),
                                     correct=len(samples), timing=team_links.group_metrics(samples),
                                     max_wait_ms=max(waits), max_active=max(peaks), max_skew_ms=max(skew))
        if stops:
            result["stops"] = stops
        if name in ("middle-8", "mixed-8"):
            result["peer_profile"] = asdict(team_links.MIDDLE)
            result["peers"] = team_links.group_metrics([s for s in samples if s["slot"] > 1])
            result["first"] = team_links.group_metrics([s for s in samples if s["slot"] == 1])
    return dict(repeat=repeat, scenarios=groups, correct=sum(s["correct"] for s in groups.values()),
                stop_count=sum(len(s.get("stops", [])) for s in groups.values()))


def recoveries(runs, hashes):
    by_kind = {name: [] for name in ("active", "queued", "revoked")}
    for record in runs:
        require(record["ok"] is True and record["base_sha256"] == hashes[WINDOWS]
                and record["transport_sha256"] == hashes["livenet.dll"]
                and record["notified"] is True and record["devices"] == 8
                and record["closed_invite_probe"] == "invalid_invite"
                and record["revoked_probe"] == "invalid_device", "incomplete recovery or probe")
        counts = server(record["server"], 40)
        require(counts["gateway_disconnect"] == 3 and counts["model_cancel"] == 1
                and counts["action"] == counts["did"] == 74 and counts["heard"] == 16
                and counts["model_acquire"] == 75, "incorrect recovery accounting")
        require(record["recovery"] == [dict(stage="reopen-"+s, correct=8, matched=8)
                                      for s in ("active", "queued")], "incomplete reopen")
        require(team_recovery.immediate_cleanup(record["disruptions"]), "late actuation or missing notice")
        for r in record["disruptions"]:
            key = r["status"]
            require(r["expected"] == 8 and r["interrupted"] == 1 and r["before_acquire"] == int(key == "active")
                    and r["cancelled"] == int(key == "queued"), "unexpected handoff")
            times = numbers(r, "process_exit_ms disconnected_ms")
            if key == "active":
                times.update(numbers(r, "released_ms"))
                require(times["released_ms"] <= times["disconnected_ms"], "unreleased slot")
            else:
                require(r["released_ms"] is None, "unexpected grant")
            by_kind[key].append(times)
    repeat = len(runs)
    require(repeat > 0, "missing recovery")
    stats = {key: {k: distribution([r[k] for r in rows]) for k in rows[0]} for key, rows in by_kind.items()}
    return dict(repeat=repeat, clients=40*repeat, peers_correct=21*repeat, reopened_correct=16*repeat,
                notified=3*repeat, late_action=0, denied_revoked=repeat, denied_closed=repeat,
                distributions=stats, samples=by_kind)


def contention(raw):
    require(raw["repeat"] == 4 and raw["readers"] == 8 and raw["iterations"] == 3200
            and len(raw["results"]) == 8, "unexpected contention budget")
    stats = {}
    for method in ("previous", "current"):
        rows = [s for s in raw["results"] if s["method"] == method]
        require([r["round"] for r in rows] == [1, 2, 3, 4], "missing trials")
        total = Counter()
        for r in rows:
            part = numbers(r, "read_ok read_denied published rename_denied")
            require(part["read_ok"] + part["read_denied"] == 8*3200 and part["published"] > 0
                    and part["published"] + part["rename_denied"] == 3200, "incorrect trial budget")
            total.update(part)
        stats[method] = dict(total)
    return stats



def collect(out, hashes, repeat):
    return dict(schema="windows-stability-v1", packages=hashes,
                scope="Windows loopback, temporary devices, synthetic boards, scripted model and ASR",
                links=links(read(out/"links/evidence.json"), hashes, repeat),
                recoveries=recoveries([read(out/f"drop-{i+1}/evidence.json") for i in range(repeat)], hashes),
                contention=contention(read(out/"contention.json")))


def execute(out, kit, audio, repeat):
    if not 2 <= repeat <= 20 or repeat % 2:
        raise ValueError("Use an even repeat count between 2 and 20 to balance the order")
    hashes = windows_offline.source_check(kit)
    out.mkdir(parents=True, exist_ok=False)
    client = kit/WINDOWS
    # Run each stage separately to keep the stress writer out of the timed trials.
    heartbeat.measure(out/"contention.json", 3200, 4)
    team_links.execute(client, audio, out/"links", list(team_links.SCENARIOS), repeat=repeat)
    for i in range(repeat):
        team_recovery.execute(client, audio, out/f"drop-{i+1}")
    if hashes != windows_offline.source_check(kit):
        raise RuntimeError("Kit changed during tests")
    data = collect(out, hashes, repeat)
    with (out/"offline-stability-v1.json").open("x", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, allow_nan=False)
        f.write("\n")
    print("Verified", data["links"]["correct"], "tasks,", data["links"]["stop_count"], "stops,",
          data["recoveries"]["clients"], "recovery sessions")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--kit", type=Path, required=True)
    p.add_argument("--audio", type=Path, required=True, help="synthetic board WAV directory")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--repeat", type=int, default=10)
    args = p.parse_args()
    execute(args.out.absolute(), args.kit.resolve(), args.audio.resolve(), args.repeat)
