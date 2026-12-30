"""Freeze the pilot, calibrate the external judge, or score one 48-case channel."""

import argparse
import json
from pathlib import Path

from . import manifest
from .calibration import calibrate
from .score import compare, score


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("plan", "calibrate", "annotate", "score", "compare"))
    parser.add_argument("--run", type=Path)
    parser.add_argument("--pair", type=Path, nargs=2, metavar=("LEFT", "RIGHT"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if bool(args.run) != (args.operation == "score"):
        parser.error("only score requires --run")
    if bool(args.pair) != (args.operation == "compare"):
        parser.error("only compare requires --pair LEFT RIGHT")
    if args.operation == "annotate":
        from .annotate import build
        build(args.out)
        return 0
    if args.operation == "compare":
        report = compare(*(json.loads(p.read_bytes()) for p in args.pair))
        info = dict(status=report["status"], **report["counts"])
    elif args.operation == "score":
        report = score(json.loads(args.run.read_bytes()))
        info = report["summary"]
    elif args.operation == "calibrate":
        report = calibrate()
        info = dict(report, negative_controls=len(report["negative_controls"]))
    else:
        report = manifest()
        info = dict(report, assignments=len(report["assignments"]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")
    print(json.dumps(info, ensure_ascii=False))
    return int(info.get("status") == "incomplete")


if __name__ == "__main__":
    raise SystemExit(main())
