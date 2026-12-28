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


def overlap(folder):
    """Intersect first-action model turns using the common server clock."""
    spans, first_token = {}, []
    for log in folder.glob("*/events.jsonl"):
        turns = {}
        for line in log.read_text("utf8").splitlines():
            event = json.loads(line)
            if event["kind"] == "turn" and event["task"] and "end" in event and "start" in event:
                turns.setdefault(event["task"], event)
        for number, event in turns.items():
            spans.setdefault(number, []).append((event["start"], event["end"]))
            if "first" in event:
                first_token.append(event["first"] - event["start"])
    return dict(first_token_ms=distribution(first_token),
                max_overlapping_turns=[
                    max(sum(x <= instant < y for x, y in group) for instant, _ in group)
                    for _, group in sorted(spans.items())])


def summary(reports, count, rounds, stop):
    data = [r for report in reports for r in report.get("rounds", [])]
    trials = [r for r in data if not (stop and r["slot"] == 1)]
    ok = [r for r in trials if r["ok"]]
    skew = []
    for i in range(rounds):
        starts = [p["rounds"][i]["start_at"] for p in reports if len(p.get("rounds", [])) > i]
        if len(starts) == count and None not in starts:
            skew.append(round((max(starts) - min(starts)) * 1000, 2))
    return dict(clients=count, rounds=rounds, expected=count * rounds - int(bool(stop)),
                complete=len(trials), correct=len(ok),
                wrong=sum(r["wrong"] for r in trials),
                duplicate=sum(max(0, r["clicks"] - 1) for r in trials),
                transcripts=sum(r["heard_count"] for r in trials),
                matched=sum(r["asr_match"] is True for r in trials),
                stopped=sum(r["stopped"] and r["ok"] for r in data),
                max_start_skew_ms=max(skew, default=None),
                timing={k: distribution([r[k] for r in ok]) for k in (
                    "heard_ms", "first_action_ms", "first_action_from_start_ms", "done_ms")})


def run(exe, out, count, rounds, audio, stop, timeout):
    out.mkdir(parents=True, exist_ok=False)
    workers = []
    results = []
    try:
        for slot in range(1, count + 1):
            dest = out / str(slot)
            plan = dict(slot=slot, out=str(dest), go=str(out / "go.json"), sync_rounds=True,
                        rounds=rounds, timeout=timeout)
            if audio:
                plan["wav"] = str((audio / f"{slot}.wav").resolve(strict=True))
            if slot == 1 and stop:
                plan["stop_ms"] = stop
            path = out / f"plan-{slot}.json"
            path.write_text(json.dumps(plan), encoding="utf8")
            proc = subprocess.Popen([exe, "--bench-plan", path], cwd=exe.parent)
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
            temp = out / "signal.tmp"
            temp.write_text(json.dumps({"at": time.time() + .5}), encoding="utf8")
            temp.replace(out / f"go{suffix}.json")
            print(out.name, "started", number, flush=True)
        deadline = time.monotonic() + timeout + 8
        for p, _ in workers:
            p.wait(timeout=max(.5, deadline - time.monotonic()))
    finally:
        for proc, dest in workers:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=8)
            result = dest / "result.json"
            if result.is_file():
                results.append(json.loads(result.read_text("utf8")))
            else:
                results.append(dict(ok=False, status="missing"))
        report = summary(results, count, rounds, stop)
        report.update(overlap(out))
        report["mode"] = "wav" if audio else "text"
        report["ok"] = len(results) == count and all(r["ok"] for r in results)
        report["statuses"] = [r["status"] for r in results]
        (out / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        print(json.dumps(report), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--clients", required=True, type=int, choices=range(1, 6))
    parser.add_argument("--rounds", type=int, default=1, choices=range(1, 21))
    parser.add_argument("--audio", type=Path, help="Folder with 1.wav through 5.wav")
    parser.add_argument("--stop-ms", type=int, help="Interrupt the first client only")
    parser.add_argument("--timeout", type=int, default=75)
    a = parser.parse_args()
    if a.stop_ms is not None and (a.rounds != 1 or a.clients == 1 or not 0 < a.stop_ms < a.timeout * 1000):
        parser.error("Interrupt requires a single round, two or more clients and a valid offset")
    r = run(a.exe.resolve(strict=True), a.out.resolve(), a.clients, a.rounds,
            a.audio, a.stop_ms, a.timeout)
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
