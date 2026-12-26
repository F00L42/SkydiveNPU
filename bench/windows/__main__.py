"""Freeze, execute or score the twenty Windows tasks."""
import argparse
import json
import os
import threading
from contextlib import contextmanager
from pathlib import Path

from . import BY_ID, CASES, summarize
from .judge import fingerprint, save_new, verify


@contextmanager
def connection(args):
    if not args.server or args.manual:
        yield args.relay
        return
    from deploy.windows import gateway
    with gateway(args.server) as (relay, key, _):
        old = os.environ.get("LIVE_KEY")
        try:
            os.environ["LIVE_KEY"] = key
            yield relay
        finally:
            if old is None:
                os.environ.pop("LIVE_KEY", None)
            else:
                os.environ["LIVE_KEY"] = old


def score(rows, plan):
    summary = summarize(rows)
    summary["mic_requested"] = plan["mic"]
    summary["mic_active_all"] = bool(rows) and all(
        r["mic"] and r.get("warning") not in ("mic_error", "asr_error") for r in rows)
    summary["failures"] = {r["id"]: r.get("reason", r["status"]) for r in rows if r["status"] != "pass"}
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    subs.add_parser("list")
    freeze = subs.add_parser("freeze")
    freeze.add_argument("plan", type=Path)
    freeze.add_argument("--browser", type=Path, help="Edge/Chrome executable")
    freeze.add_argument("--timeout", type=int, default=90)
    freeze.add_argument("--mic", action="store_true", help="run with real microphone enabled")
    run = subs.add_parser("run")
    run.add_argument("plan", type=Path)
    destinations = run.add_mutually_exclusive_group()
    destinations.add_argument("--relay", default=os.getenv("LIVE_RELAY"))
    destinations.add_argument("--server", help="use the managed blue-zone gateway")
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--case", choices=list(BY_ID), action="append", dest="ids")
    run.add_argument("--manual", action="store_true", help="fixture check only, no model, no automatic input")
    report = subs.add_parser("score")
    report.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.command == "list":
        for case in CASES:
            print(case.id, case.group, case.app, case.task, case.expected, sep="\t")
        return
    if args.command == "score":
        plan = json.loads((args.out / "plan.json").read_text("utf8"))
        rows = [json.loads(s) for s in (args.out / "results.jsonl").read_text("utf8").splitlines()]
        print(json.dumps(score(rows, plan), ensure_ascii=False, indent=2))
        return
    from .runner import environment, guard, run_case
    if args.command == "freeze":
        if args.timeout < 1:
            parser.error("timeout must be positive")
        plan = dict(fixtures=fingerprint(), environment=environment(args.browser),
                    mic=args.mic, timeout=args.timeout, numbers={"K3":"5841", "K4":"7306"})
        save_new(args.plan, plan)
        print(args.plan)
        return
    if not args.manual and not args.server and (not args.relay or not os.getenv("LIVE_KEY", "").strip()):
        parser.error("run requires --server or --relay with LIVE_KEY")
    plan = json.loads(args.plan.read_text("utf8"))
    verify(plan, environment(plan["environment"]["browser"]))
    ids = args.ids or list(BY_ID)
    if len(ids) != len(set(ids)):
        parser.error("duplicate cases")
    args.out.mkdir(parents=True, exist_ok=False)
    save_new(args.out / "plan.json", plan)
    stop = threading.Event()
    rows = []
    with connection(args) as relay, guard(stop), (args.out / "results.jsonl").open("x", encoding="utf8", buffering=1) as log:
        for name in ids:
            if stop.is_set():
                break
            print(name, BY_ID[name].task, flush=True)
            try:
                row = run_case(BY_ID[name], args.out / name, plan, relay, stop, args.manual)
            except (OSError, RuntimeError, ValueError) as exc:
                row = dict(id=name, status="fixture_error", reason=type(exc).__name__, mic=False)
                if isinstance(exc, RuntimeError):
                    row["reason"] = str(exc)
            rows.append(row)
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(name, row["status"], flush=True)
    summary = score(rows, plan)
    save_new(args.out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
