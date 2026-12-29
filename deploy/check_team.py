"""Verify the most recent Qwen4 two-image warmup before opening a team gateway."""
import argparse
import json
from pathlib import Path


def verify(run):
    ready, probes = run / "ready", run / "probes.jsonl"
    info = json.loads(ready.read_text(encoding="utf8"))
    if info.get("mode") != "qwen4" or info.get("admission") != "request-fifo-v1":
        raise ValueError("Expected a request-fifo-v1 model service")
    n = info.get("model_seqs")
    if type(n) is not int or not 1 <= n <= 16:
        raise ValueError("Invalid model width")
    if not (run.parent / "model.pid").stat().st_mtime_ns <= probes.stat().st_mtime_ns <= ready.stat().st_mtime_ns:
        raise ValueError("Probes are not from this startup")
    batch = []
    with probes.open(encoding="utf8") as stream:
        for line in stream:
            if not line.strip():
                continue
            e = json.loads(line)
            if e["kind"] == "probe" and e["size"] == "448x448" and not e["right"]:
                batch.clear()
            batch.append(e)
    serial = [e for e in batch if e["kind"] in ("probe", "history_probe")]
    expected = [("probe", size, right) for size in ("448x448", "1280x736") for right in (False, True)]
    expected.append(("history_probe", "1280x736", False))
    if ([(e["kind"], e["size"], e["right"]) for e in serial] != expected
            or not all(e["passed"] and e["complete"] for e in serial)):
        raise ValueError("Visual probes incomplete or inaccurate (two-image setting required)")
    sizes = [2, n] if n > 1 else []
    for wave, size in enumerate(sizes, 1):
        checks = [e for e in batch if e["kind"] == "parallel_probe" and e["wave"] == wave]
        result, = [e for e in batch if e["kind"] == "parallel_warmup" and e["wave"] == wave]
        if (result["batch"] != size or result["hits"] != size
                or sorted(e["slot"] for e in checks) != list(range(1, size + 1))
                or not all(e["batch"] == size and e["passed"] and e["complete"] for e in checks)):
            raise ValueError(f"Incomplete or inaccurate parallel wave {wave}")
    return sizes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=Path("runs/q4"))
    try:
        print("Visual probes 5/5, parallel waves passed:", verify(parser.parse_args().run))
    except (ValueError, OSError, KeyError, TypeError) as e:
        raise SystemExit(f"Check probes.jsonl and model.log: {e}") from None
