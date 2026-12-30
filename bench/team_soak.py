"""Sustain real Windows EXE connections to a temporary loopback team gateway.

Only synthetic boards and prerecorded PCM are used. Both models are fixtures.
Run with a trusted unconfigured Windows archive. Never use a user's profile.
"""
import argparse
from collections import Counter
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
import zipfile

from bench.concurrent import distribution, run, timings
from bench.parallel import voice_round
from bench.team_smoke import replay_transport, start
from deploy import diagnose, gateway, release


class Memory(C.Structure):
    _fields_ = [("size", W.DWORD), ("faults", W.DWORD)] + [
        (name, C.c_size_t) for name in ("peak_rss", "rss", "peak_paged", "paged",
                                       "peak_nonpaged", "nonpaged", "pagefile",
                                       "peak_commit", "private")]


def resources(pid):
    """Read counters of this test's own subprocess only. No process inventory."""
    k = C.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    k.OpenProcess.restype = W.HANDLE
    k.CloseHandle.argtypes = [W.HANDLE]
    k.K32GetProcessMemoryInfo.argtypes = [W.HANDLE, C.POINTER(Memory), W.DWORD]
    k.GetProcessHandleCount.argtypes = [W.HANDLE, C.POINTER(W.DWORD)]
    handle = k.OpenProcess(0x1000, False, pid)
    if not handle:
        raise C.WinError(C.get_last_error())
    try:
        m, h = Memory(), W.DWORD()
        m.size = C.sizeof(m)
        if not (k.K32GetProcessMemoryInfo(handle, C.byref(m), m.size)
                and k.GetProcessHandleCount(handle, C.byref(h))):
            raise C.WinError(C.get_last_error())
        return dict(private_mib=round(m.private/2**20, 2), rss_mib=round(m.rss/2**20, 2),
                    peak_rss_mib=round(m.peak_rss/2**20, 2), handles=h.value)
    finally:
        k.CloseHandle(handle)


def read(path):
    with path.open(encoding="utf-8") as stream:
        for row in stream:
            yield json.loads(row)


def server_report(path):
    counts = Counter()
    waits, holds, audio_queue, audio_work, frame_time = [], [], [], [], []
    pending, active, sessions, gone = {}, set(), set(), set()
    max_active = max_wait = violations = lifecycle_errors = backwards = previous = 0
    for r in read(path):
        k = r["kind"]
        counts[k] += 1
        if k == "connect":
            sessions.add(r["session"])
        elif k == "disconnect":
            gone.add(r["session"])
        elif k == "asr_chunk":
            audio_queue.append(r["queue_ms"])
            audio_work.append(r["run_ms"])
        elif k == "frame" and r["bytes"]:
            frame_time.append(r["decode_ms"])
        elif k.startswith("model_"):
            n = r["seq"]
            if k == "model_enter":
                lifecycle_errors += int(n in pending or n in active)
                pending[n] = True
            elif k == "model_recheck":
                lifecycle_errors += int(n not in pending)
                pending[n] = r["ready"]
            elif k == "model_acquire":
                # Skip only a request that the event stream marks ineligible.
                head = next((seq for seq, ready in pending.items() if ready), None)
                violations += int(head != n)
                backwards += int(n <= previous)
                previous = n
                pending.pop(n, None)
                active.add(n)
                waits.append(r["wait_ms"])
            elif k == "model_release":
                lifecycle_errors += int(n not in active)
                active.discard(n)
                holds.append(r["hold_ms"])
            elif k in ("model_timeout", "model_cancel"):
                pending.pop(n, None)
            lifecycle_errors += int(r["active"] != len(active) or r["waiting"] != len(pending))
            max_active = max(max_active, len(active))
            max_wait = max(max_wait, len(pending))
    return dict(events=dict(counts), clients=len(sessions), all_disconnected=gone == sessions,
                max_active=max_active, max_pending=max_wait, leaked=len(pending)+len(active),
                fifo_violations=violations, nonmonotonic_grants=backwards,
                lifecycle_errors=lifecycle_errors, model_wait_ms=distribution(waits),
                max_model_wait_ms=max(waits, default=None), simulated_hold_ms=distribution(holds),
                asr_queue_ms=distribution(audio_queue), simulated_asr_ms=distribution(audio_work),
                changed_packet_decode_ms=distribution(frame_time))


def client_report(folder, slot, rounds):
    data = json.loads((folder / "result.json").read_text(encoding="utf8"))
    rows = data["rounds"]
    clocks, kinds = [], Counter()
    for e in read(folder / "events.jsonl"):
        kinds[e["kind"]] += 1
        if e["kind"] == "step" and e.get("real"):
            clocks.append(e["done"])
    valid = 0
    for n, row in enumerate(rows, 1):
        wav = voice_round(slot, n)
        valid += int(row["ok"] and row["slot"] == slot and row["status"] == "done"
                     and row["mode"] == ("wav" if wav else "text")
                     and row["heard_count"] == int(wav) and row["asr_match"] is (True if wav else None)
                     and row["hits"] == row["clicks"] == 1 and row["wrong"] == 0)
    span = (clocks[-1] - clocks[0]) / 1000 if clocks else 0.
    ok = (data["ok"] and len(rows) == valid == len(clocks) == rounds
          and kinds["open"] == kinds["closed"] == 1 and not kinds["reject"])
    return dict(slot=slot, ok=ok, valid=valid, steps=len(clocks), span_s=round(span, 3),
                frame_worker=data.get("frame_worker") is True,
                frames=kinds["frame"], rejections=kinds["reject"], skips=kinds["skip"],
                by_mode={m: timings([r for r in rows if r["mode"] == m]) for m in ("text", "wav")})


def verify(server, slots, trial, goals):
    clients, rounds = goals["clients"], goals["rounds"]
    total = clients * rounds
    c = Counter(server["events"])
    return dict(
        all_tasks=trial["ok"] and trial["correct"] == trial["expected"] == total
                  and not trial["duplicate"] and not trial["wrong"] and not trial["missing"],
        speech=trial["matched"] == trial["transcripts"] == c["heard"] == total//2,
        exact_rounds=len(slots) == clients and all(p["ok"] for p in slots),
        sustained=all(p["steps"] >= goals["min_steps"] and p["span_s"] >= goals["min_minutes"]*60
                      for p in slots) and len(slots) == clients,
        connections=server["all_disconnected"] and server["clients"] == clients
                    and c["connect"] == c["disconnect"] == clients,
        ordered=server["fifo_violations"] == server["nonmonotonic_grants"] == 0,
        balanced=c["model_enter"] == c["model_acquire"] == c["model_release"] == c["action"]
                 == c["did"] == total*2 and server["lifecycle_errors"] == server["leaked"] == 0,
        capacity=server["max_active"] == min(clients, 4),
        no_failures=not any(c[k] for k in ("failed", "asr_busy", "asr_unavailable", "client_error",
                                           "model_timeout", "model_cancel", "receipt_timeout")),
    )


def paired_diagnoses(server, tasks, goals):
    """Validate an operator's view against both ends of the same real connection."""
    clients, rounds = goals["clients"], goals["rounds"]
    backend = diagnose.summarize(server, "server", ready=server.with_name("ready"))
    index = {s["trace"]: s for s in backend["sessions"]}
    if (backend["malformed_rows_in_file"] or len(index) != len(backend["sessions"])
            or len(index) != clients or None in index):
        raise ValueError("inconsistent server sessions")
    results = []
    for slot in range(1, clients + 1):
        report = diagnose.summarize(tasks / str(slot) / "events.jsonl", "client")
        client, = report["sessions"]
        peer = index.pop(client.pop("trace"), None)
        if not peer or not client["closed"] or not peer["closed"] or report["malformed_rows_in_file"]:
            raise ValueError("inconsistent client sessions")
        peer.pop("trace")
        if (client["counts"].get("real_steps") != rounds
                or peer["counts"].get("did") != 2 * rounds
                or peer["metrics"].get("model_wait_ms", {}).get("n") != 2 * rounds):
            raise ValueError("missing observations")
        for name, metric in (("say", "submit_to_input_ms"), ("heard", "voice_to_input_ms")):
            if (client["counts"].get(name) != peer["counts"].get(name)
                    or client["metrics"].get(metric, {}).get("n") != rounds // 2):
                raise ValueError("missing playback observations")
        results.append(dict(slot=slot, client=client, server=peer))
    return results


def execute(a):
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    goals = dict(clients=a.clients, rounds=a.rounds, min_steps=a.min_steps, min_minutes=a.min_minutes)
    details = dict(mode="packaged Windows x64, synthetic boards and prerecorded WAV, "
                        "fixture ASR and board policy, no NPU",
                   base_sha256=hashlib.sha256(a.client.read_bytes()).hexdigest(),
                   goals=goals, samples=[])
    # Registry, device credentials, client copies and key material stay under
    # a private temporary directory. Keep only counters and test reports.
    with ExitStack() as stack:
        local = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=out, prefix="local-")))
        folder, copies = local / "service", local / "copies"
        stack.enter_context(patch.dict(os.environ, LOCALAPPDATA=str(local / "profiles")))
        procs = {}
        transport = replay_transport(a.client, local)
        details["transport_sha256"] = release.digest(transport)
        registry, url = start(stack, folder, a.audio.resolve(), transport=transport, processes=procs)
        package = local / "private.zip"
        gateway.package(registry, a.client, url, folder / "invite", folder / "cert.pem", package)
        with zipfile.ZipFile(package) as z:
            for i in range(1, a.clients+1):
                z.extractall(copies / str(i))

        def sample(number, workers):
            if number not in (1, a.rounds) and number % 20:
                return
            block = dict(round=number, elapsed_s=round(time.monotonic()-started, 2),
                         processes={k: resources(pid) for k, pid in procs.items()},
                         clients=[resources(p.pid) for p in workers])
            details["samples"].append(block)
            with (out / "progress.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(block) + "\n")

        tasks = out / "tasks"
        try:
            details["trial"] = run(None, tasks, a.clients, a.rounds, a.audio, None, a.timeout,
                                   installations=copies, rotate=True, on_barrier=sample)
        finally:
            path = folder / "backend/events.jsonl"
            if path.exists():
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    # Wait for disconnects without materializing the event stream.
                    with path.open("rb") as f:
                        f.seek(max(0, path.stat().st_size - 65536))
                        if f.read().count(b'"kind": "disconnect"') >= a.clients:
                            break
                    time.sleep(.1)
                details["server"] = server_report(path)
            details["slots"] = [client_report(tasks / str(i), i, a.rounds)
                                for i in range(1, a.clients + 1)
                                if (tasks / str(i) / "result.json").is_file()]
            if "trial" in details and "server" in details:
                details["checks"] = verify(details["server"], details["slots"], details["trial"], goals)
                try:
                    details["paired"] = paired_diagnoses(path, tasks, goals)
                    if getattr(a, "check_exports", False):
                        from .check_exports import check
                        details["exports"] = check(local, tasks, a.client.resolve().parent / "deploy/diagnose.py",
                                                   details["paired"])
                    if getattr(a, "timeline", False):
                        from .turn_trace import collect
                        details["timeline"] = collect(path, tasks, rounds=a.rounds)
                except (OSError, ValueError, KeyError) as exc:
                    details["diagnosis_error"] = type(exc).__name__
                details["checks"]["paired"] = "paired" in details and "diagnosis_error" not in details
            details["elapsed_s"] = round(time.monotonic()-started, 3)
            details["passed"] = bool(details.get("checks")) and all(details["checks"].values())
            (out / "evidence.json").write_text(json.dumps(details, indent=2) + "\n", encoding="utf-8")
    print("PASS" if details["passed"] else "FAIL", details.get("checks", {}))
    return details["passed"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--client", type=Path, required=True)
    p.add_argument("--audio", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--clients", type=int, choices=range(1, 9), default=8)
    p.add_argument("--rounds", type=int, default=540)
    p.add_argument("--min-minutes", type=int, default=30)
    p.add_argument("--min-steps", type=int, default=500)
    p.add_argument("--timeout", type=int, default=25)
    p.add_argument("--timeline", action="store_true", help="pair an 8-client, 12- or 540-round board trace")
    p.add_argument("--check-exports", action="store_true",
                   help="also verify the operator CLIs and HTML pairing logic (requires full kit and Node.js)")
    a = p.parse_args()
    if sys.platform != "win32":
        p.error("Run on Windows with a trusted, unconfigured Skydive ZIP")
    if not 4 <= a.rounds <= 800 or a.rounds % 4 or not 1 <= a.min_steps <= a.rounds:
        p.error("Use 4..800 rounds in full cycles of four, with 1..rounds minimum steps")
    if a.min_minutes < 0 or not 1 <= a.timeout <= 600:
        p.error("Expected nonnegative minutes and 1..600 seconds of timeout per round")
    if a.timeline and (a.clients != 8 or a.rounds not in (12, 540)):
        p.error("Use --timeline only for an 8-client, 12- or 540-round check")
    return 0 if execute(a) else 1


if __name__ == "__main__":
    raise SystemExit(main())
