"""Review the two separate queue visits of every synthetic task in an 8 × 540 run.

The summary is compiled from strictly projected turn traces. Never include path,
session, prompt, audio, coordinates or an unfiltered source event in the page.
"""
import argparse
from collections import Counter
import hashlib
import itertools
import json
from pathlib import Path
import re

from .concurrent import distribution
from .turn_trace import CLIENTS, SOAK, check, compare, validate


SCHEMA = "skydive-board-order-v1"
PHASES = ("text", "wav", "odd_wav", "even_wav")
COUNT = SOAK // len(PHASES)
CAPACITY = 4


def _ordered(group, number):
    # The coordinator waits for everyone to complete before starting the next round.
    ordered = sorted((turn for task in group for turn in task["turns"]), key=lambda v: v["seq"])
    first = 2 * CLIENTS * number + 1
    check([t["seq"] for t in ordered] == list(range(first, first + 2 * CLIENTS)))
    for key in ("enter", "start"):
        values = [t[key] for t in ordered]
        check(values == sorted(values))
    # An occupied interval is half-open. Resolve ties by freeing a slot first.
    events = [(t[key], delta) for t in ordered for key, delta in (("start", 1), ("release", -1))
              if t["release"] > t["start"]]
    active = peak = 0
    for _, delta in sorted(events):
        active += delta
        peak = max(active, peak)
        check(0 <= active <= CAPACITY)
    check(active == 0)
    ranks = []
    for visit in range(2):
        phase = sorted(t["turns"][visit]["seq"] for t in group)
        ranks.append({s: i for i, s in enumerate(phase, 1)})
    return peak, ranks


def _describe(samples):
    """For each queue visit report rank and wait separately, including late runs."""
    results = []
    for visit in range(2):
        values = [pair[visit] for pair in samples]
        front = [rank <= CAPACITY for rank, _ in values]
        longest = max((len(list(g)) for early, g in itertools.groupby(front) if not early), default=0)
        counts = Counter(rank for rank, _ in values)
        results.append(dict(front=sum(front), longest_late=longest,
                            positions=[counts[p] for p in range(1, CLIENTS + 1)],
                            wait_ms=distribution(ms for _, ms in values),
                            max_ms=max(ms for _, ms in values)))
    return results


def analyze(timeline):
    validate(timeline, rounds=SOAK)
    slots = [[[] for _ in range(CLIENTS)] for _ in PHASES]
    peak = 0
    for n, group in enumerate(timeline):
        count, ranks = _ordered(group, n)
        peak = max(peak, count)
        for slot, task in enumerate(group):
            row = [(rk[t["seq"]], t["wait_ms"]) for rk, t in zip(ranks, task["turns"])]
            slots[n % len(PHASES)][slot].append(row)
    sections = []
    for i, name in enumerate(PHASES):
        columns = slots[i]
        details = [dict(mode=timeline[i][slot]["mode"], visits=_describe(col))
                   for slot, col in enumerate(columns)]
        for v in range(2):
            check(sum(d["visits"][v]["front"] for d in details) == COUNT * CAPACITY)
        sections.append(dict(name=name, desks=details,
                             all_wait_ms=[distribution(pair[k][1] for col in columns for pair in col)
                                          for k in range(2)]))
    return dict(peak=peak, phases=sections), slots


def build(evidence, joined=None):
    from .offline_report import trial

    if joined is None:
        joined = evidence["timeline"]
    else:
        check("timeline" not in evidence or joined == evidence["timeline"])
    sha = evidence["base_sha256"]
    check(re.fullmatch("[0-9a-f]{64}", sha))
    reference = trial(evidence, sha, CLIENTS, long=True)
    compare(joined, reference, rounds=SOAK)
    summary, _ = analyze(joined)
    check(summary["peak"] == reference["server"]["max_active"] == CAPACITY)
    return dict(schema=SCHEMA, client_sha256=sha, summary=summary, timeline=joined)


def encode(obj):
    return (json.dumps(obj, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True)
            + "\n").encode("ascii")


def render(data):
    check(set(data) == {"schema", "client_sha256", "timeline", "summary"} and data["schema"] == SCHEMA)
    check(re.fullmatch("[0-9a-f]{64}", data["client_sha256"]))
    summary, slots = analyze(data["timeline"])
    check(summary["peak"] == CAPACITY and encode(data["summary"]) == encode(summary))
    # Ranks describe order, not contention. Show how widely separated arrivals
    # are, measured solely from model_enter events on the same server clock.
    lags = []
    for group in data["timeline"]:
        zeros = [min(task["turns"][k]["enter"] for task in group) for k in range(2)]
        lags.append([[round(t["enter"] - zero, 3) for t, zero in zip(task["turns"], zeros)]
                     for task in group])
    content = dict(summary=summary, slots=slots, lags=lags, digest=hashlib.sha256(encode(data)).hexdigest())
    template = Path(__file__).with_name("soak_order.html").read_text(encoding="utf8")
    payload = encode(content).decode("ascii")
    check(template.count("__DATA__") == 1 and "<" not in payload)
    return template.replace("__DATA__", payload).encode("utf8")


def export(data, out):
    page = render(data)
    out.mkdir(parents=True, exist_ok=False)
    for name, blob in (("long-order.html", page), ("long-order.json", encode(data))):
        with (out / name).open("xb") as stream:
            stream.write(blob)
        print(name, hashlib.sha256(blob).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--evidence", type=Path, help="evidence.json from team_soak --timeline")
    source.add_argument("--data", type=Path, help="validated long-order.json to rebuild the page")
    parser.add_argument("--out", type=Path, required=True, help="new output folder")
    args = parser.parse_args()
    if args.data:
        data = json.loads(args.data.read_bytes())
    else:
        data = build(json.loads(args.evidence.read_bytes()))
    export(data, args.out)
