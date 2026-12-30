"""Coordinate the packaged Windows clients. No operator desktop or microphone."""
import argparse
import json
import math
from pathlib import Path
import statistics
import subprocess
import time


def distribution(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    return {"n": len(values), "median": round(statistics.median(values), 1),
            "p95": round(values[math.ceil(.95 * len(values)) - 1], 1)}


def _turn_metrics(turns):
    """Intersect first-action turns from a single server clock."""
    spans, first_token = {}, []
    for event in turns:
        spans.setdefault(event["task"], []).append((event["start"], event["end"]))
        if "first" in event:
            first_token.append(event["first"] - event["start"])
    return dict(first_token_ms=distribution(first_token),
                max_overlapping_turns=[
                    max(sum(x <= instant < y for x, y in group) for instant, _ in group)
                    for _, group in sorted(spans.items())])


def overlap(folder, slot_instances=None):
    """Only elapsed durations can be pooled across distinct servers."""
    grouped = {1: [], 2: []} if slot_instances else {1: []}
    for log in folder.glob("*/events.jsonl"):
        instance = slot_instances[log.parent.name] if slot_instances else 1
        turns = {}
        for line in log.read_text("utf8").splitlines():
            event = json.loads(line)
            if event["kind"] == "turn" and event["task"] and "end" in event and "start" in event:
                turns.setdefault(event["task"], event)
        grouped[instance].extend(turns.values())
    if not slot_instances:
        return _turn_metrics(grouped[1])
    return dict(slot_instances=slot_instances,
                instances={str(i): _turn_metrics(events) for i, events in grouped.items()},
                first_token_ms=distribution([e["first"] - e["start"]
                                             for events in grouped.values()
                                             for e in events if "first" in e]))


def timings(rows):
    return {k: distribution([r.get(k) for r in rows if r["ok"]]) for k in (
        "heard_ms", "first_action_ms", "first_action_from_start_ms", "done_ms")}


def summary(reports, count, rounds, stop):
    data = [r for report in reports for r in report.get("rounds", [])]
    trials = [r for r in data if not (stop and r["slot"] == 1)]
    ok = [r for r in trials if r["ok"]]
    skew = []
    for i in range(rounds):
        starts = [p["rounds"][i]["start_at"] for p in reports if len(p.get("rounds", [])) > i]
        if len(starts) == count and None not in starts:
            skew.append(round((max(starts) - min(starts)) * 1000, 2))
    checks = [r for r in data if stop and r["slot"] == 1 and r["stopped"]]
    expected = count * rounds - int(bool(stop))
    return dict(clients=count, rounds=rounds, expected=expected,
                complete=len(trials), correct=len(ok),
                missing=max(0, expected-len(trials)), failed=len(trials)-len(ok),
                wrong=sum(r["wrong"] for r in trials),
                duplicate=sum(max(0, r["clicks"] - 1) for r in trials),
                transcripts=sum(r["heard_count"] for r in trials),
                matched=sum(r["asr_match"] is True for r in trials),
                stopped=sum(r["ok"] for r in checks),
                stop_ack_ms=distribution([r.get("stop_ack_ms") for r in checks]),
                steps_after_stop=sum(r.get("steps_after_stop") or 0 for r in checks) if checks else None,
                max_start_skew_ms=max(skew, default=None),
                timing=timings(ok))


def collect(workers):
    """Reap every process before parsing a single possibly truncated report."""
    codes = []
    for proc, _ in workers:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=8)
        codes.append(proc.poll())
    results = []
    for slot, (_, dest) in enumerate(workers, 1):
        try:
            row = json.loads((dest / "result.json").read_bytes())
            if (not isinstance(row, dict) or type(row.get("ok")) is not bool
                    or not isinstance(row.get("status"), str)
                    or not isinstance(row.get("rounds", []), list)
                    or any(not isinstance(r, dict) or r.get("slot") != slot
                           for r in row.get("rounds", []))):
                raise ValueError("Invalid slot report")
        except FileNotFoundError:
            row = dict(ok=False, status="missing")
        except (ValueError, OSError):
            row = dict(ok=False, status="invalid")
        results.append(row)
    return codes, results


def run(exe, out, count, rounds, audio, stop, timeout, second_exe=None, shift_ms=None, mixed=False,
        installations=None, before_start=None, *, rotate=False, on_barrier=None):
    if rotate and (not audio or mixed or any(x is not None for x in (stop, shift_ms, second_exe))):
        raise ValueError("Rotating WAV/text runs require a single instance and no stop/shift")
    if mixed and (not audio or count < 2 or any(x is not None for x in (stop, shift_ms, second_exe))):
        raise ValueError("Mixed runs need speech and text on the same instance without stop/shift")
    slot_instances = None
    if second_exe is not None:
        if count < 2 or second_exe.parent.resolve() == exe.parent.resolve():
            raise ValueError("Two instances require at least two clients and separate package folders")
        slot_instances = {str(slot): 1 if slot % 2 else 2 for slot in range(1, count + 1)}
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    workers = []
    try:
        for slot in range(1, count + 1):
            dest = out / str(slot)
            plan = dict(slot=slot, out=str(dest), go=str(out / "go.json"), sync_rounds=True,
                        rounds=rounds, timeout=timeout, large=count > 5)
            if audio and (not mixed or slot % 2):
                plan["wav"] = str((audio / f"{slot}.wav").resolve(strict=True))
            if rotate:
                plan["rotate"] = True
            if shift_ms is not None:
                plan["shift_ms"] = shift_ms
            if slot == 1 and stop:
                plan["stop_ms"] = stop
            path = out / f"plan-{slot}.json"
            path.write_text(json.dumps(plan), encoding="utf8")
            package = second_exe if slot_instances and slot_instances[str(slot)] == 2 else exe
            if installations:
                package = (installations / str(slot) / "Skydive" / "Skydive.exe").resolve(strict=True)
            proc = subprocess.Popen([package, "--bench-plan", path], cwd=package.parent)
            workers.append((proc, dest))
        for number in range(1, rounds + 1):
            suffix = "" if number == 1 else f"-{number}"
            deadline = time.monotonic() + timeout + 10
            while not all((d / f"ready{suffix}.json").is_file() for _, d in workers):
                if any(p.poll() is not None for p, _ in workers):
                    raise RuntimeError("Client exited before barrier")
                if time.monotonic() >= deadline:
                    raise TimeoutError("Not all participants were admitted")
                time.sleep(.04)
            if number == 1 and before_start is not None:
                before_start()
            if on_barrier:
                on_barrier(number, [proc for proc, _ in workers])
            temp = out / "signal.tmp"
            temp.write_text(json.dumps({"at": time.time() + .5}), encoding="utf8")
            temp.replace(out / f"go{suffix}.json")
            if not rotate or number in (1, rounds) or not number % 20:
                print(out.name, "started", number, flush=True)
        deadline = time.monotonic() + timeout + 8
        for p, _ in workers:
            p.wait(timeout=max(.5, deadline - time.monotonic()))
    finally:
        codes, results = collect(workers)
        report = summary(results, count, rounds, stop)
        report["exit_codes"] = codes
        report.update(overlap(out, slot_instances))
        report["mode"] = "wav" if audio else "text"
        if mixed:
            # Speech starts at the same time as text dispatch. A pooled
            # duration from two different origins isn't meaningful.
            report["mode"] = "mixed"
            del report["timing"]
            report["by_mode"] = {
                mode: summary(results[parity::2], len(range(parity, count, 2)), rounds, None)
                for parity, mode in enumerate(("wav", "text"))
            }
        if rotate:
            from .parallel import voice_round
            report["mode"] = "rotate"
            del report["timing"]
            report["by_mode"] = {}
            for mode in ("text", "wav"):
                rows = [row for report_ in results for row in report_.get("rounds", [])
                        if row["mode"] == mode]
                expected = sum(voice_round(s, i) == (mode == "wav")
                               for s in range(1, count+1) for i in range(1, rounds+1))
                report["by_mode"][mode] = dict(expected=expected, complete=len(rows),
                                                missing=max(0, expected-len(rows)),
                                                correct=sum(r["ok"] for r in rows), timing=timings(rows))
        report["ok"] = (len(results) == count and all(r["ok"] for r in results)
                        and all(code == 0 for code in codes)
                        and all(len(r.get("rounds", [])) == rounds for r in results)
                        and all(g["complete"] == g["expected"] for g in report.get("by_mode", {}).values())
                        and report["expected"] == report["complete"] == report["correct"]
                        and report["stopped"] == int(bool(stop)))
        if shift_ms is not None:
            report["shift_ms"] = shift_ms
            report["shifted"] = sum(row.get("shift_at_ms") is not None
                                    for r in results for row in r.get("rounds", []))
            report["ok"] &= report["shifted"] == count * rounds
        report["statuses"] = [r["status"] for r in results]
        (out / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        print(json.dumps(report), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--exe", type=Path)
    target.add_argument("--installations", type=Path,
                        help="Team ZIP extracted under 1/Skydive, 2/Skydive, ... (distinct device identities)")
    parser.add_argument("--second-exe", type=Path,
                        help="Use a second separately configured portable package for even slots")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--clients", required=True, type=int, choices=range(1, 9))
    parser.add_argument("--rounds", type=int, default=1, choices=range(1, 21))
    parser.add_argument("--audio", type=Path, help="Folder with one numbered WAV per slot")
    parser.add_argument("--stop-ms", type=int, help="Interrupt the first client only")
    parser.add_argument("--shift-ms", type=int, help="Move targets during speech, before final ASR")
    parser.add_argument("--mixed", action="store_true", help="Speak on odd slots, type on even slots")
    parser.add_argument("--timeout", type=int, default=75)
    a = parser.parse_args()
    if a.shift_ms is not None and (not a.audio or a.shift_ms < 1 or a.stop_ms is not None):
        parser.error("A target shift requires speech and cannot be combined with a stop")
    if a.stop_ms is not None and (a.rounds != 1 or a.clients == 1 or not 0 < a.stop_ms < a.timeout * 1000):
        parser.error("Interrupt requires a single round, two or more clients and a valid offset")
    second_exe = a.second_exe.resolve(strict=True) if a.second_exe else None
    if a.installations and second_exe:
        parser.error("Use --second-exe only with --exe")
    r = run(a.exe.resolve(strict=True) if a.exe else None, a.out.resolve(), a.clients, a.rounds,
            a.audio, a.stop_ms, a.timeout, second_exe, a.shift_ms, a.mixed, a.installations)
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
