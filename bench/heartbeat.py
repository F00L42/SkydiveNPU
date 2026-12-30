"""Force collisions between one Windows heartbeat writer and eight readers.

Synthetic local JSON only. Not a service, uptime estimate or expected load.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from unittest.mock import patch

from deploy import gateway
from server.live import publish


def once(path):
    # Exact previous read order, with the same expiry threshold.
    if abs(time.time() - path.stat().st_mtime) >= 5:
        raise ValueError
    return gateway._load(path)


def burst(folder, count, read):
    status = folder/"state.json"
    ready = {"instance_id": "a"*32}
    access = gateway.Access(None, folder/"ready", folder/"key")
    start = threading.Barrier(9)

    def write(i):
        online = i % 9
        publish(status, dict(**ready, online=online, model_active=online//2,
                             model_waiters=online-online//2))

    def worker(i):
        steps = Counter()
        start.wait(timeout=10)
        for n in range(count):
            if not i:
                try:
                    write(n)
                    steps["published"] += 1
                except PermissionError:
                    steps["rename_denied"] += 1  # service retries at the next tick
                continue
            try:
                snapshot = access.usage(ready, 8, 4)
            except gateway.Denied as e:
                if e.code != "not_ready" or not isinstance(e.__context__, PermissionError):
                    raise
                steps["read_denied"] += 1
                continue
            if snapshot["model_active"] + snapshot["model_waiters"] != snapshot["online"]:
                raise ValueError("Inconsistent snapshot")
            steps["read_ok"] += 1
        return steps

    write(0)
    with patch.object(gateway, "_heartbeat", read), ThreadPoolExecutor(max_workers=9) as pool:
        counts = sum(pool.map(worker, range(9)), Counter())
    if counts["read_ok"]+counts["read_denied"] != count*8 or (
            counts["published"]+counts["rename_denied"] != count or not counts["published"]):
        raise RuntimeError("Incomplete heartbeat trial")
    return {k: counts[k] for k in ("read_ok", "read_denied", "published", "rename_denied")}


def measure(out, count, repeat):
    if os.name != "nt" or count <= 0 or repeat <= 0:
        raise ValueError("Expected Windows and positive round counts")
    rows = []
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        for r in range(repeat):
            for name, read in [("previous", once), ("current", gateway._heartbeat)][::1 if r%2==0 else -1]:
                row = dict(round=r+1, method=name, **burst(Path(temp), count, read))
                rows.append(row)
                print(json.dumps(row), flush=True)
    with out.open("x", encoding="utf-8") as f:
        json.dump(dict(mode="continuous local Windows file replacement, synthetic",
                       readers=8, iterations=count, repeat=repeat, results=rows), f, indent=2)
        f.write("\n")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=3200)
    parser.add_argument("--repeat", type=int, default=4)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = measure(args.out, args.iterations, args.repeat)
    if any(r["read_denied"] for r in rows if r["method"] == "current"):
        raise SystemExit("Observed heartbeat read failures")
