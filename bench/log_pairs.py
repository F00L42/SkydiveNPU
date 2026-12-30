"""Repeat the two Tk history implementations in balanced AB/BA order."""
import argparse
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile

from .offline_compare import BASE, ROOT, sources

APPENDS = 32
LENGTHS = (12, 250, 1500, 4096)
SIDES = ("old", "new")


def p95(values):
    return sorted(values)[math.ceil(.95*len(values))-1]


def key(length, reading):
    return f"{length}-" + ("review" if reading else "follow")


def rows(report):
    if report["repeat"] != APPENDS or report["same_foreground"] is not True:
        raise ValueError("wrong sample count or foreground changed")
    result = {}
    for r in report["results"]:
        ms = r["ms"]
        if (type(r["length"]) is not int or type(r["reading"]) is not bool or
                r["length"] not in LENGTHS or len(ms) != APPENDS or
                not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in ms) or
                p95(ms) != r["p95_ms"] or round(statistics.mean(ms), 3) != r["mean_ms"]):
            raise ValueError("inconsistent timings")
        for name in ("bottom_visible", "start", "end"):
            if type(r[name]) is not int or r[name] < 0:
                raise ValueError("expected nonnegative count")
        label = key(r["length"], r["reading"])
        if label in result or r["bottom_visible"] > APPENDS:
            raise ValueError("invalid or duplicate case")
        result[label] = r
    retained = sum(r["reading"] and r["start"] == r["end"] for r in result.values())
    if (len(result) != 2*len(LENGTHS) or retained != report["reading_retained"] or
            report["reading_trials"] != len(LENGTHS)):
        raise ValueError("missing case or wrong retention total")
    return result


def summarize(pairs):
    if not (2 <= len(pairs) <= 20 and len(pairs)%2 == 0):
        raise ValueError("expected an even number of paired trials")
    indexed = []
    tk = pairs[0][0]["data"]["tk"]
    for index, pair in enumerate(pairs):
        if tuple(p["side"] for p in pair) != (SIDES[::-1] if index % 2 else SIDES):
            raise ValueError("unbalanced order")
        if not all(p["data"]["tk"] == tk for p in pair):
            raise ValueError("Tk changed")
        indexed.append({p["side"]: rows(p["data"]) for p in pair})
    summary = {}
    for length in LENGTHS:
        for reading in (False, True):
            label = key(length, reading)
            item = {}
            for side in SIDES:
                group = [pair[side][label] for pair in indexed]
                raw = [x for row in group for x in row["ms"]]
                item[side] = dict(n=len(raw), p50=round(statistics.median(raw), 3), p95=p95(raw),
                                  retained=sum(r["start"] == r["end"] for r in group),
                                  bottom=sum(r["bottom_visible"] for r in group))
            delta = [round(p["new"][label]["p95_ms"]-p["old"][label]["p95_ms"], 3) for p in indexed]
            item.update(faster=sum(v < 0 for v in delta), slower=sum(v > 0 for v in delta),
                        median_delta_p95_ms=round(statistics.median(delta), 3))
            summary[label] = item
    return summary


def run(out, kit, number):
    from .windows_offline import source_check
    packages = source_check(kit)
    out.mkdir(parents=True, exist_ok=False)
    pairs = []
    with tempfile.TemporaryDirectory(dir=out) as lab:
        before = Path(lab)/"previous"
        sources(before)
        for i in range(number):
            pair = []
            for side in (SIDES[::-1] if i%2 else SIDES):
                folder = before if side == "old" else ROOT
                paths = [folder, ROOT, ROOT/"upstream/FlashCUA/live", ROOT/"upstream/FlashCUA/ril"]
                env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, paths)))
                temp = Path(lab)/f"{i}-{side}.json"
                subprocess.run([sys.executable, "-m", "bench.log_cost", "--repeat", str(APPENDS),
                                "--out", str(temp)], check=True, env=env, cwd=folder,
                               stdout=subprocess.DEVNULL, timeout=150)
                report = json.loads(temp.read_bytes())
                rows(report)
                pair.append(dict(side=side, data=report))
                print(i+1, side, flush=True)
            pairs.append(pair)
    summary = summarize(pairs)
    if packages != source_check(kit):
        raise ValueError("kit changed")
    data = dict(schema="windows-log-pairs-v1", baseline=BASE, packages=packages,
                pairs=pairs, summary=summary)
    with (out/"windows-log-pairs-v1.json").open("x", encoding="utf8", newline="\n") as f:
        json.dump(data, f, separators=(",", ":"), allow_nan=False)
        f.write("\n")
    print(json.dumps(summary["250-follow"]))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--kit", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--pairs", type=int, default=10, choices=range(2, 21, 2))
    a = p.parse_args()
    run(a.out.resolve(), a.kit.resolve(), a.pairs)
