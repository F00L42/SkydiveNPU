"""Derive redacted click timing and acknowledgements from a target trial."""
import argparse
import json
import math
from pathlib import Path
from statistics import fmean


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


def summary(values):
    v = sorted(x for x in values if x is not None)
    if not v:
        return {"count": 0}
    return {"count": len(v), "mean": round(fmean(v), 3), "p95": round(v[math.ceil(.95*len(v))-1], 3)}


def report(folder, session=None):
    client = rows(folder / "client/events.jsonl")
    targets = rows(folder / "targets.jsonl")
    path = folder / "blue-events.jsonl"
    if not path.exists():
        path = folder / "server/events.jsonl"
    server = rows(path)
    sessions = {e["session"] for e in server if e["kind"] == "say"}
    if session is None:
        if len(sessions) != 1:
            raise ValueError("Multiple or no trials in server log. Specify --session")
        session, = sessions
    if session not in sessions:
        raise ValueError("Session has no instruction")
    server = [e for e in server if e["session"] == session]
    observed = [e for e in targets if e["kind"] == "click"]
    hits = [e for e in observed if e["hit"]]
    steps = [e for e in client if e["kind"] == "step" and e["name"] == "click"]
    acts = {e["act"] for e in steps}
    ack = {e["acted"] for e in server if e["kind"] == "frame" and e["changed"]}
    n = {r["frame"] for r in steps}
    requests = [e for e in server if e["kind"] == "request" and e["frame"] in n]
    return {
        "trial": folder.name, "client": client[0]["session"], "server": session,
        "dpi": targets[0]["dpi"], "target_size": [targets[0]["width"], targets[0]["height"]],
        "hits": len(hits), "first_hits": sum(t["first"] for t in hits),
        "misses": len(observed)-len(hits), "typed": targets[-1].get("typed", False),
        "clicks": len(steps), "extra_clicks_same_action": len(steps)-len(acts),
        "duplicate_packets_ignored": sum(e["kind"] == "duplicate" for e in client),
        "rejected": sum(e["kind"] == "reject" for e in client),
        "acted_with_changed_image": sorted(ack & acts),
        "paint_to_hit_ms": summary(t["ms"] for t in hits),
        "warm_hit_interval_ms": summary(b["at"]-a["at"] for a, b in zip(hits, hits[1:])),
        "capture_to_click_ms": summary(e["done"]-e["captured"] for e in steps),
        "first_token_to_action_ms": summary(e["got"]-e["first"] for e in steps),
        "windows_input_ms": summary(e["done"]-e["started"] for e in steps if "started" in e),
        "client_pong_ms": summary(e["rtt"] for e in client if e["kind"] == "pong"),
        "model": {key: summary(e.get(key) for e in requests) for key in
                  ("preprocess_ms", "queue_ms", "prefill_ms", "ttft_ms", "decode_ms", "tpot_ms",
                   "tokens", "cached", "vision_tokens")} if requests else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--session")
    args = parser.parse_args()
    result = report(args.folder, args.session)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    (args.folder / "summary.json").write_text(text + "\n", encoding="utf8")
    print(text)
