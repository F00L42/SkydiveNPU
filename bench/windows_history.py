"""Audit the frozen, previously observed Windows results. Never drive a desktop.

python -m bench.windows_history --out runs/history.json
"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import statistics

from .windows.judge import fingerprint


ROOT = Path(__file__).resolve().parents[1] / "docs/evidence"
RUNS = ("eager", "graph", "mixed", "mtp", "focus-v1", "focus-v2", "focus-v3")


def audit(ids, rows):
    cases = {}
    for row in rows:
        key = row["id"]
        if key in cases or key not in ids:
            raise ValueError(f"duplicate or unexpected id: {key!r}")
        if (row["status"] not in ("pass", "fail") or type(row["observed"]) is not bool
                or type(row["manual"]) is not bool or type(row["mic"]) is not bool
                or type(row["elapsed_ms"]) not in (int, float)
                or not 0 < row["elapsed_ms"] < math.inf):
            raise ValueError(f"invalid result: {key}")
        if (row["status"] == "pass") != row["observed"]:
            raise ValueError(f"inconsistent observed result: {key}")
        cases[key] = row

    def matching(predicate):
        return [key for key in ids if key in cases and predicate(cases[key])]

    passed = matching(lambda r: r["observed"])
    elapsed = [cases[key]["elapsed_ms"] for key in passed]
    return dict(planned=len(ids), recorded=len(cases), passed=len(passed),
                missing=[k for k in ids if k not in cases],
                failed=matching(lambda r: not r["observed"]),
                stopped_pass=len(matching(lambda r: r["observed"] and r["terminal"] == "stopped")),
                done_no_pass=matching(lambda r: not r["observed"] and r["terminal"] == "done"),
                terminal=dict(sorted(Counter(r["terminal"] for r in cases.values()).items())),
                manual=sum(r["manual"] for r in cases.values()),
                mic_enabled=sum(r["mic"] for r in cases.values()),
                median_elapsed_pass_ms=statistics.median(elapsed) if elapsed else None)


def history(folder=ROOT):
    plan = folder / "windows-20-v1.json"
    fixtures = json.loads(plan.read_bytes())["fixtures"]
    if fixtures != fingerprint():
        raise ValueError("frozen Windows fixtures changed")
    ids = [c["id"] for c in fixtures["cases"]]
    reports = {}
    for name in RUNS:
        raw = (folder / f"windows-{name}.jsonl").read_bytes()
        reports[name] = dict(audit(ids, (json.loads(line) for line in raw.splitlines())),
                             source_sha256=hashlib.sha256(raw).hexdigest())
    return dict(kind="historical_observations_only", plan_sha256=hashlib.sha256(
                plan.read_bytes()).hexdigest(), reports=reports)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = history()
    if args.out:
        args.out.parent.mkdir(exist_ok=True, parents=True)
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, indent=2)
            f.write("\n")
    for name, row in report["reports"].items():
        print(name, f"{row['passed']}/{row['planned']}", "missing", row["missing"],
              "stopped, passed", row["stopped_pass"], "done, not passed", row["done_no_pass"])
    return int(any(row["missing"] for row in report["reports"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
