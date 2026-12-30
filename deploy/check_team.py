"""Read-only checks for the TEAM q4 deployment. Run on the host before activate."""
import argparse
import json
import os
from pathlib import Path
import re
import time


PROTOCOL = "request-fifo-v1"


class CheckFailed(ValueError):
    """Diagnostic text contains only allowlisted fields and expected values."""


def read(path):
    if not path.is_file() or path.is_symlink():
        raise CheckFailed(f"Missing regular file {path.name}")
    try:
        data = json.loads(path.read_text(encoding="utf8"))
    except ValueError:
        raise CheckFailed(f"Invalid JSON in {path.name}") from None
    if not isinstance(data, dict):
        raise CheckFailed(f"Expected an object in {path.name}")
    return data


def expect(name, data, **expected):
    for key, value in expected.items():
        if type(data.get(key)) is not type(value) or data[key] != value:
            raise CheckFailed(f"Check {name}.{key} (expected {value})")


def check_pid(run, component, file):
    path = run.parent / (component + ".pid")
    if not path.is_file() or path.is_symlink():
        raise CheckFailed(f"Missing {component}.pid")
    pid = int(path.read_text(encoding="ascii").strip())
    if pid <= 0 or path.stat().st_mtime_ns > (run / file).stat().st_mtime_ns:
        raise CheckFailed(f"Stale {file}. Check {component}.pid")
    return pid


def probe_batch(run, info, current):
    ready, probes = run / "ready", run / "probes.jsonl"
    if (not probes.is_file() or probes.is_symlink() or
            not (run.parent / "model.pid").stat().st_mtime_ns <= probes.stat().st_mtime_ns
            <= ready.stat().st_mtime_ns):
        raise CheckFailed("Probes are not from this startup")
    # In the new TEAM service the in-process loader publishes the append
    # interval. A partial line left by a crashed previous start is irrelevant.
    # Older services lack this information and support only the legacy check.
    offset = 0
    if current:
        offset, end = info.get("probe_start"), info.get("probe_end")
        if (type(offset) is not int or type(end) is not int
                or not 0 <= offset < end == probes.stat().st_size):
            raise CheckFailed("Check this startup's probe_start and probe_end")
    batch = []
    observed = {"request", "probe", "history_probe", "parallel_probe", "parallel_warmup", "parallel_request"}
    with probes.open("rb") as stream:
        stream.seek(offset)
        for line in stream:
            if not line.strip():
                continue
            e = json.loads(line)
            if not isinstance(e, dict) or not isinstance(e.get("kind"), str):
                raise CheckFailed("Invalid probe row")
            if (not current and e["kind"] == "probe" and e["size"] == "448x448"
                    and e["right"] is False):
                batch.clear()
            if e["kind"] in observed:
                batch.append(e)
        if current and stream.tell() != end:
            raise CheckFailed("Probe log changed during the check")
    return batch


def verify(run, *, info=None, current=False):
    """Check the last completed two-image warmup from the current model startup."""
    info = read(run / "ready") if info is None else info
    expect("ready", info, mode="qwen4", admission=PROTOCOL)
    n = info.get("model_seqs")
    if type(n) is not int or not 1 <= n <= 16:
        raise CheckFailed("Invalid model width")
    batch = probe_batch(run, info, current)
    if current:
        images = [e.get("images") for e in batch if e["kind"] == "request"]
        if images != [1, 1, 1, 1, 2] or not all(type(n) is int for n in images):
            raise CheckFailed("Invalid serial image count")
    fields = {"parallel_request": ("wave", "batch", "slot", "images"),
              "parallel_probe": ("wave", "batch", "slot"),
              "parallel_warmup": ("wave", "batch", "hits")}
    if any(type(e.get(key)) is not int for e in batch for key in fields.get(e["kind"], ())):
        raise CheckFailed("Invalid parallel probe counters")
    serial = [e for e in batch if e["kind"] in ("probe", "history_probe")]
    expected = [("probe", size, right) for size in ("448x448", "1280x736") for right in (False, True)]
    expected.append(("history_probe", "1280x736", False))
    if ([(e["kind"], e["size"], e["right"]) for e in serial] != expected
            or not all(type(e["right"]) is bool and e["passed"] is True and e["complete"] is True
                       for e in serial)):
        raise CheckFailed("Visual probes incomplete or inaccurate (two-image setting required)")
    sizes = [2, n] if n > 1 else []
    if ([r["wave"] for r in batch if r["kind"] == "parallel_warmup"] != list(range(1, len(sizes) + 1))
            or any(r["wave"] not in range(1, len(sizes) + 1) for r in batch
                   if r["kind"].startswith("parallel_"))):
        raise CheckFailed("Missing or duplicated parallel warmup")
    for wave, size in enumerate(sizes, 1):
        checks = [e for e in batch if e["kind"] == "parallel_probe" and e["wave"] == wave]
        requests = [e for e in batch if e["kind"] == "parallel_request" and e["wave"] == wave]
        result, = [e for e in batch if e["kind"] == "parallel_warmup" and e["wave"] == wave]
        if current:
            for e in checks:
                history = wave == 2 and e["slot"] <= 2
                expect(f"wave {wave}", e, history=history, size="1280x736",
                       right=(e["slot"] % 2 == 0) != history)
        if (result["batch"] != size or result["hits"] != size
                or sorted(e["slot"] for e in checks) != list(range(1, size + 1))
                or sorted((e["slot"], e["batch"], e["images"]) for e in requests) !=
                [(slot, size, 2 if wave == 2 and slot <= 2 else 1) for slot in range(1, size + 1)]
                or not all(e["batch"] == size and e["passed"] is True and e["complete"] is True
                           for e in checks)):
            raise CheckFailed(f"Incomplete or inaccurate parallel wave {wave}")
    return sizes


def asr(run, online):
    info = read(run / "ears.ready")
    expect("ears.ready", info, pid=check_pid(run, "asr", "ears.ready"), admission=PROTOCOL,
           clients=online, audio_streams=online, asr_workers=1, device="npu:0", probe_drain=True,
           model="speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online",
           funasr="1.4.30", chunk=[0, 10, 5], silence_ms=200, speech_start=True,
           vad="silero", vad_device="cpu", silero_vad="6.3", vad_threshold=0.9, vad_start_frames=5)
    sock = run / "ears.sock"
    if sock.is_symlink() or not sock.is_socket():
        raise CheckFailed("Missing local ASR socket (ears.sock)")
    return dict(audio_streams=online, asr_workers=1, speech_start=True)


def team(run, *, asr_only=False, env=None):
    env = os.environ if env is None else env
    if ("CLIENTS" in env or env.get("PROFILE", "q4") != "q4" or
            not any(k in env for k in ("ONLINE_LIMIT", "MODEL_SEQS", "MODEL_WAIT_MS"))):
        raise CheckFailed("Use the q4 TEAM environment from the deployment guide. Unset CLIENTS.")
    online, width, wait = (int(env.get(k, default)) for k, default in
                           (("ONLINE_LIMIT", 8), ("MODEL_SEQS", 4), ("MODEL_WAIT_MS", 5000)))
    if not 1 <= width <= online <= 16 or not 1 <= wait <= 60000:
        raise CheckFailed("Invalid TEAM capacity or wait time")
    result = dict(ok=True, admission=PROTOCOL, **asr(run, online))
    if asr_only:
        return result
    info = read(run / "ready")
    expect("ready", info, pid=check_pid(run, "model", "ready"), port=19970, clients=online,
           online_limit=online, model_seqs=width, model_wait_ms=wait)
    instance = info.get("instance_id")
    if not isinstance(instance, str) or not re.fullmatch("[0-9a-f]{32}", instance):
        raise CheckFailed("Missing or invalid startup instance_id")
    waves = verify(run, info=info, current=True)
    state_path = run / "state.json"
    state = read(state_path)
    expect("state.json", state, instance_id=instance)
    if abs(time.time() - state_path.stat().st_mtime) >= 5:
        raise CheckFailed("Stale state.json. Check the live service before activation.")
    limits = {"online": online, "model_active": width, "model_waiters": online}
    if (any(type(state.get(k)) is not int or not 0 <= state[k] <= cap for k, cap in limits.items())
            or state["model_active"] + state["model_waiters"] > state["online"]):
        raise CheckFailed("Inconsistent counters in state.json")
    return dict(result, online_limit=online, model_seqs=width, model_wait_ms=wait,
                serial_passed=5, parallel_passed=waves, load={k: state[k] for k in limits})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=Path("runs/q4"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--asr-only", action="store_true", help="expect the documented TEAM ASR profile")
    mode.add_argument("--team", action="store_true", help="verify q4 ASR, model, warmup and load files")
    args = parser.parse_args()
    try:
        if args.asr_only or args.team:
            print(json.dumps(team(args.run, asr_only=args.asr_only)))
        else:
            print("Visual probes 5/5, parallel waves passed:", verify(args.run))
    except (ValueError, OSError, KeyError, TypeError, RecursionError) as exc:
        reason = str(exc) if isinstance(exc, CheckFailed) else type(exc).__name__
        print(json.dumps(dict(ok=False, error=reason)))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
