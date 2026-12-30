"""Offline, allowlisted session statistics. Runs with Python 3.9+ -I -S."""
import argparse
from array import array
from collections import Counter, defaultdict, deque
import hashlib
import json
import math
from pathlib import Path
import re
import sys


CLIENT = set("""
open admission ready queued admitted frame skip pong typed say heard heard_ignored handoff capture_cleanup
model_queue step carried result reject duplicate buffered paused suspended stop unpaired_reply
retired resync resumed closed server_error error mic_opening mic mic_error asr_error release_error
""".split())
SERVER = set("""
connect gateway_disconnect say heard frame asr_chunk asr_busy asr_unavailable request model_enter
model_recheck model_acquire model_release model_timeout model_cancel did client_error
idle_timeout resync receipt_resync receipt_timeout failed disconnect terminal_reobserve
""".split())
FIELDS = {
    "client": {
        "ready": {"elapsed": "units_wait_ms"}, "admitted": {"waited_ms": "admitted_ms"},
        "handoff": {"elapsed_ms": "focus_handoff_ms"},
        "frame": {"capture_ms": "capture_ms", "encode_ms": "encode_ms", "bytes": "frame_bytes"},
        "pong": {"rtt": "rtt_ms"},
        "mic": {"open_ms": "mic_open_ms"},
    },
    "server": {
        "frame": {"decode_ms": "rx_decode_ms", "decode_work_ms": "decode_work_ms", "bytes": "frame_bytes"},
        "model_acquire": {"wait_ms": "model_wait_ms"},
        "model_release": {"hold_ms": "model_hold_ms"},
        "model_timeout": {"wait_ms": "timeout_wait_ms"},
        "asr_chunk": {k + "_ms": "asr_" + k + "_ms" for k in ("queue", "run", "deliver")},
        "request": {k: k for k in ("preprocess_ms", "queue_ms", "prefill_ms", "ttft_ms", "tpot_ms",
                                   "decode_ms", "prompt_tokens", "vision_tokens", "tokens", "images")},
    },
}
BOUND = 65536


def session_key(session):
    if isinstance(session, str) and re.fullmatch(r"live[0-9a-f]{32}", session):
        return hashlib.sha256(session.encode("ascii")).hexdigest()[:32]


def trace_id(key):
    if isinstance(key, str) and re.fullmatch(r"[0-9a-f]{32}", key):
        return hashlib.sha256(key.encode("ascii")).hexdigest()[:16]


def valid(x):
    return type(x) in (int, float) and 0 <= x < 2**53


def quantiles(values):
    ordered = sorted(values)
    n = len(ordered)
    return dict(n=n, p50=round(ordered[(n - 1) // 2], 3),
                p95=round(ordered[math.ceil(.95 * n) - 1], 3), maximum=round(ordered[-1], 3))


class Stats:
    def __init__(self, side, trace):
        self.side, self.trace = side, trace
        self.counts, self.missing = Counter(), Counter()
        self.values = defaultdict(lambda: array("d"))
        self.command = self.stop = None
        self.submissions = deque()

    def measure(self, name, end, start=0):
        if valid(start) and valid(end) and end >= start:
            self.values[name].append(end - start)
        else:
            self.missing[name] += 1

    def add(self, k, row):
        if k not in (CLIENT if self.side == "client" else SERVER):
            return
        self.counts[k] += 1
        if k == "mic" and row.get("enabled") is not True:
            return
        for field, name in FIELDS[self.side].get(k, {}).items():
            self.measure(name, row.get(field))
        changed = k == "frame" and valid(row.get("bytes")) and row["bytes"] > 0
        if changed:
            self.measure("changed_bytes", row["bytes"])
        if self.side == "server":
            if changed:
                self.measure("changed_rx_decode_ms", row.get("decode_ms"))
            if k == "asr_chunk" and row.get("final") is True:
                self.counts["asr_final"] += 1
            return
        if k == "admission":
            self.trace = trace_id(row.get("trace"))
        elif k == "handoff" and row.get("external_ready") is False:
            self.counts["handoff_not_ready"] += 1
        elif k == "reject":
            reason = row.get("code")
            if reason == "stale" and row.get("superseded") is True:
                self.counts["superseded"] += 1
            if reason in ("focus", "stale", "blocked", "invalid", "repeat", "user"):
                self.counts["reject_" + reason] += 1
        elif k == "frame":
            if changed:
                self.measure("changed_capture_ms", row.get("capture_ms"))
                self.measure("changed_encode_ms", row.get("encode_ms"))
            if row.get("same_pixels") is True:
                self.counts["same_pixels"] += 1
            if row.get("reused_rgb") is True:
                self.counts["reused_rgb"] += 1
        elif k == "typed":
            self.submissions.append(row.get("requested"))
        elif k in ("say", "heard"):
            # A correction supersedes the previous instruction. This is
            # temporal proximity, never evidence of following the correction.
            origin = row.get("last")
            if k == "heard":
                self.measure("voice_to_heard_ms", row.get("received"), row.get("last"))
            else:
                origin = self.submissions.popleft() if self.submissions else None
                self.measure("submit_to_say_ms", row.get("t"), origin)
            self.command = k, row.get("task"), row.get("t"), origin
        elif k == "step" and row.get("real") is True and row.get("did") is True:
            self.counts["real_steps"] += 1
            self.measure("frame_to_input_ms", row.get("done"), row.get("captured"))
            self.measure("dispatch_ms", row.get("started"), row.get("got"))
            if self.command:
                mode, task, at, origin = self.command
                self.command = None
                if type(task) is int and type(row.get("task")) is int and row["task"] == task:
                    self.counts[mode + "_with_input"] += 1
                    self.measure(mode + "_to_input_ms", row.get("done"), at)
                    metric = "voice_to_input_ms" if mode == "heard" else "submit_to_input_ms"
                    self.measure(metric, row.get("done"), origin)
        elif k == "retired" and self.stop is not None:
            self.measure("stop_to_retired_ms", row.get("t"), self.stop)
            self.stop = None
        elif k == "stop":
            self.command = None
            self.submissions.clear()
            self.stop = row.get("requested")
            self.measure("stop_to_release_ms", row.get("released"), self.stop)
            if "sent" in row:
                self.measure("stop_to_ctrl_ms", row.get("sent"), self.stop)
        elif k in ("result", "closed"):
            self.command = None

    def result(self):
        first, last = ("open", "closed") if self.side == "client" else ("connect", "disconnect")
        return dict(trace=self.trace, closed=self.counts[first] == self.counts[last] == 1,
                    counts=dict(self.counts), unavailable=dict(self.missing),
                    metrics={key: quantiles(values) for key, values in sorted(self.values.items())})


def read_rows(f):
    while line := f.readline(BOUND + 1):
        if len(line) > BOUND:
            while line and not line.endswith(b"\n"):
                line = f.readline(BOUND + 1)
            yield None
            continue
        try:
            row = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            row = None
        yield row if isinstance(row, dict) else None


def summarize(events, side, *, ready=None, trace=None):
    if side not in ("client", "server") or (side == "client" and (ready or trace)):
        raise ValueError("unexpected selection")
    if trace is not None and not re.fullmatch("[0-9a-f]{16}", trace):
        raise ValueError("invalid trace")
    instance = None
    if ready is not None:
        with Path(ready).open("rb") as f:
            obj = json.loads(f.read(BOUND + 1).decode("utf-8"))
        instance = obj.get("instance_id") if isinstance(obj, dict) else None
        if not isinstance(instance, str) or not re.fullmatch("[0-9a-f]{32}", instance):
            raise ValueError("missing server instance")
    groups = {}
    invalid = 0
    with Path(events).open("rb") as f:
        for r in read_rows(f):
            if not r or not isinstance(r.get("kind"), str) or not isinstance(r.get("session"), str):
                invalid += 1
                continue
            sid, kind = r["session"], r["kind"]
            if side == "client":
                if not re.fullmatch("[0-9a-f]{12}", sid):
                    invalid += 1
                    continue
                token = None
            else:
                if not re.fullmatch("live[0-9a-f]{32}", sid):
                    invalid += 1
                    continue
                if instance and sid not in groups and (kind != "connect" or r.get("instance_id") != instance):
                    continue
                if sid not in groups:
                    token = trace_id(session_key(sid))
                    if trace and token != trace:
                        continue
            if sid not in groups:
                groups[sid] = Stats(side, token)
            groups[sid].add(kind, r)
    if not groups:
        raise ValueError("no matching session")
    return dict(schema=1, side=side, instance_filtered=bool(instance), trace_filtered=bool(trace),
                malformed_rows_in_file=invalid, sessions=[stats.result() for stats in groups.values()])


def write(report, dest):
    text = json.dumps(report, indent=2, allow_nan=False) + "\n"
    with Path(dest).open("x", encoding="utf-8") as f:
        f.write(text)


def portable(root, name):
    """The GUI launcher accepts only a run directory name, never a command line path."""
    if not re.fullmatch("[0-9]{8}-[0-9]{6}-[0-9a-f]{12}", name):
        return 1
    folder = root / "runs" / name
    try:
        events = folder / "events.jsonl"
        if events.resolve(strict=True) != events or not events.is_file():
            return 1
        write(summarize(events, "client"), folder / "diagnosis.json")
        return 0
    except (OSError, RuntimeError, ValueError):
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--server", type=Path, metavar="EVENTS")
    mode.add_argument("--client", type=Path, metavar="EVENTS")
    parser.add_argument("--ready", type=Path, help="only sessions from this server instance")
    parser.add_argument("--trace", help="only the session from this client summary")
    parser.add_argument("--out", required=True, type=Path, help="new JSON file, never overwritten")
    a = parser.parse_args(argv)
    try:
        report = summarize(a.server or a.client, "server" if a.server else "client",
                           ready=a.ready, trace=a.trace)
        write(report, a.out)
    except (OSError, ValueError, RecursionError) as error:
        print("No report written. Check file, filters and new destination.", type(error).__name__, file=sys.stderr)
        return 1
    print("sessions", len(report["sessions"]), "malformed", report["malformed_rows_in_file"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
