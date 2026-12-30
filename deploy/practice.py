"""Check event-only exports from Windows_Check.html with stock Python 3.10+."""
import argparse
from collections import Counter
import json
from pathlib import Path

SCHEMA = "windows-practice-v1"
MAX_BYTES = 16 * 1024 * 1024
MAX_EVENTS = 4096
MODES = {
    "select": {"a", "b", "number.ok", "number.other", "final.ok", "final.other"},
    "pointer": {"single", "double.click", "double", "nonpointer", "drag", "land", "cancel"},
    "text": {"edit", "ime", "save.ok", "save.other", "final.ok", "final.other"},
    "aim": {"hit", "miss", "extra"},
}
KEYS = {"mode", "events", "overflow", "scripted", "duration_ms", "passed"}


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def read(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("export over 16 MiB")
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)


def milliseconds(value):
    return type(value) is int and 0 <= value < 2**53


def replay(trial):
    if (type(trial) is not dict or set(trial) != KEYS or
            type(trial["mode"]) is not str or trial["mode"] not in MODES or
            not all(type(trial[key]) is bool for key in ("passed", "scripted", "overflow")) or
            not milliseconds(trial["duration_ms"])):
        raise ValueError("unexpected trial fields")
    mode = trial["mode"]
    events = trial["events"]
    if (type(events) is not list or len(events) > MAX_EVENTS or
            (trial["overflow"] and len(events) != MAX_EVENTS)):
        raise ValueError("invalid event count")
    previous = 0
    actions, hit_times = [], []
    blurs = first = 0
    missed = False
    for event in events:
        if (type(event) is not list or len(event) != 2 or
                not milliseconds(event[0]) or not previous <= event[0] <= trial["duration_ms"] or
                type(event[1]) is not str or (event[1] != "blur" and event[1] not in MODES[mode])):
            raise ValueError("invalid event or clock")
        previous, kind = event
        blurs += kind == "blur"
        if kind not in ("blur", "ime"):
            actions.append(kind)
        if kind == "hit":
            hit_times.append(previous)
            first += not missed
            missed = False
        if kind == "miss":
            missed = True
        if mode == "aim" and kind != "blur":
            if len(hit_times) > 30 or (kind == "miss" and len(hit_times) == 30) or (
                    kind == "extra" and len(hit_times) < 30):
                raise ValueError("invalid target sequence")
    if mode in ("select", "text") and not trial["overflow"]:
        final = [i for i, (_, code) in enumerate(events) if code.startswith("final.")]
        if final != [len(events) - 1]:
            raise ValueError("expected final equality check")
    if mode == "select":
        ok = actions == ["a", "b", "number.ok", "final.ok"]
    elif mode == "pointer":
        ok = actions == ["single", "double.click", "double.click", "double", "drag", "land"]
    elif mode == "text":
        edits = actions.count("edit")
        ok = edits >= 1 and actions == ["edit"] * edits + ["save.ok", "final.ok"]
    else:
        ok = actions == ["hit"] * 30
    ok = ok and not trial["overflow"]
    if ok != trial["passed"]:
        raise ValueError("event replay disagrees with pass flag")
    result = dict(mode=mode, passed=ok, blurs=blurs, overflow=trial["overflow"],
                  duration_ms=trial["duration_ms"])
    if mode == "aim":
        gaps = sorted(b - a for a, b in zip(hit_times, hit_times[1:]))
        result.update(hits=len(hit_times), first_hits=first, targets=30, gaps=len(gaps),
                      misses=actions.count("miss"), extra=actions.count("extra"),
                      hit_gap_p95_ms=gaps[(95 * len(gaps) - 1) // 100] if gaps else None)
    return result


def group(rows):
    totals = Counter(r["mode"] for r in rows)
    passed = Counter(r["mode"] for r in rows if r["passed"])
    return {
        "attempts": len(rows),
        "passed": sum(passed.values()),
        "all_modes_all_passed": (
            len(rows) == sum(passed.values()) and set(totals) == set(MODES)),
        "by_mode": {k: dict(passed=passed[k], attempts=totals[k]) for k in MODES},
        "trials": rows,
    }


def summarize(data):
    if (type(data) is not dict or set(data) != {"schema", "trials"} or data["schema"] != SCHEMA or
            type(data["trials"]) is not list or not data["trials"]):
        raise ValueError("expected a nonempty windows-practice-v1 export")
    scripted, unmarked = [], []
    for i, trial in enumerate(data["trials"], 1):
        try:
            row = replay(trial)
        except ValueError as exc:
            raise ValueError(f"trial {i}: {exc}") from None
        row["index"] = i
        (scripted if trial["scripted"] else unmarked).append(row)
    return dict(schema="windows-practice-summary-v1", unmarked=group(unmarked),
                scripted=group(scripted), operator_verified=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--require-complete", action="store_true",
                        help="exit 1 unless all four modes were attempted, all passed and no scripted trials")
    args = parser.parse_args()
    try:
        result = summarize(read(args.export))
    except (ValueError, OSError, RecursionError):
        # An invalid export may contain sensitive text in its keys or values.
        parser.error("invalid, inconsistent or unreadable Windows practice export")
    print(json.dumps(result, indent=2))
    if args.require_complete and (result["scripted"]["attempts"] or
                                  not result["unmarked"]["all_modes_all_passed"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
