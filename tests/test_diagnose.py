"""Exercise the file-only utility on both sides without a desktop or a live server."""
import json
import math
from pathlib import Path
import subprocess
import sys

import pytest

from deploy import diagnose as diag

LIVE = "live" + "cafe" * 8
LOCAL = "1234" * 3
TRACE = diag.trace_id(diag.session_key(LIVE))
INSTANCE = "beef" * 8


def log(path, rows, who=LOCAL):
    with path.open("a", encoding="utf8") as f:
        for item in rows:
            row = {"session": who, "secret": "not-for-export", **item}
            print(json.dumps(row), file=f)
    return path


def test_correlation_strict_local_clocks_and_omissions(tmp_path):
    key = diag.session_key(LIVE)
    events = log(tmp_path / "desktop", [
        dict(kind="open", wall=10001, address="not-for-export"),
        dict(kind="admission", trace=key),
        dict(kind="handoff", external_ready=False, elapsed_ms=10),
        dict(kind="mic_opening"),
        dict(kind="mic", enabled=True, open_ms=215.4),
        dict(kind="mic", enabled=False),
        dict(kind="reject", code="not-for-export"),
        dict(kind="reject", code="focus"),
        dict(kind="say", task=1, t=5),  # superseded
        dict(kind="heard", task=2, t=25, received=23, last=20),
        dict(kind="step", did=True, real=False, task=2, done=26),
        dict(kind="step", did=True, real=True, task=2, done=60, captured=11, started=47, got=34),
        dict(kind="step", did=True, real=True, task=2, done=61, captured=10, started=52, got=49),
        dict(kind="say", task=3, t=80),
        dict(kind="typed", requested=83),  # never sent
        dict(kind="stop", requested=88, released=90, reason="not-for-export"),
        dict(kind="stop", requested=94, released=95, sent=97),
        dict(kind="retired", t=102),
        dict(kind="step", did=True, real=True, task=3, done=108),
        dict(kind="typed", requested=109),
        dict(kind="say", task=4, t=115),
        dict(kind="step", did=True, real=True, task=4, done=120),
        dict(kind="heard", task=5, last=None, received=135),
        dict(kind="step", did=True, real=True, task=5, done=140),
        dict(kind="closed", status="not-for-export"),
    ])
    client = diag.summarize(events, "client")
    row, = client["sessions"]
    assert row["trace"] == TRACE and row["closed"]
    assert row["counts"]["say"] == 3 and row["counts"]["say_with_input"] == 1
    assert row["counts"]["heard_with_input"] == 2
    assert row["counts"]["step"] == 6 and row["counts"]["real_steps"] == 5
    values = row["metrics"]
    assert values["stop_to_retired_ms"]["p95"] == 8
    assert values["stop_to_release_ms"] == dict(n=2, p50=1, p95=2, maximum=2)
    assert values["stop_to_ctrl_ms"] == dict(n=1, p50=3, p95=3, maximum=3)
    assert values["frame_to_input_ms"]["p95"] == 51
    assert values["dispatch_ms"]["p95"] == 13
    assert values["voice_to_input_ms"]["p95"] == 40
    assert values["heard_to_input_ms"]["p95"] == 35
    assert values["voice_to_heard_ms"]["p95"] == 3
    assert values["say_to_input_ms"]["p95"] == 5
    assert values["submit_to_input_ms"]["p95"] == 11
    assert values["submit_to_say_ms"]["p95"] == 6
    assert values["focus_handoff_ms"]["n"] == 1
    assert row["counts"]["mic_opening"] == 1
    assert values["mic_open_ms"] == dict(n=1, p50=215.4, p95=215.4, maximum=215.4)
    assert "mic_open_ms" not in row["unavailable"]
    assert row["counts"]["reject_focus"] == row["counts"]["handoff_not_ready"] == 1
    assert row["unavailable"]["voice_to_input_ms"] == 1
    assert all(field not in json.dumps(client) for field in (LIVE, LOCAL, key, "not-for-export", "10001"))


def test_same_trace_instance_selection_excludes_old_connections(tmp_path):
    file = log(tmp_path / "server", [
        dict(kind="connect", instance_id=INSTANCE),
        dict(kind="model_acquire", wait_ms=17),
        dict(kind="model_release", hold_ms=100),
        dict(kind="model_timeout", wait_ms=5010),
        dict(kind="asr_chunk", final=True, queue_ms=10, run_ms=55, deliver_ms=3),
        dict(kind="request", ttft_ms=88, tokens=1, tpot_ms=None, secret="not-for-export"),
        dict(kind="frame", bytes=0, decode_ms=.1),
        dict(kind="frame", bytes=200, decode_ms=2),
        dict(kind="disconnect"),
    ], LIVE)
    for sid, boot in [("live" + "a" * 32, None), ("live" + "b" * 32, "a"*32)]:
        log(file, [dict(kind="connect", instance_id=boot),
                   dict(kind="model_acquire", wait_ms=500)], sid)
    ready = tmp_path / "ready"
    ready.write_text(json.dumps(dict(instance_id=INSTANCE)))
    assert len(diag.summarize(file, "server")["sessions"]) == 3
    for filt in (dict(ready=ready), dict(trace=TRACE), dict(trace=TRACE, ready=ready)):
        report = diag.summarize(file, "server", **filt)
        row, = report["sessions"]
        assert row["trace"] == TRACE and row["closed"]
        assert row["counts"]["asr_final"] == 1
        assert row["metrics"]["model_wait_ms"]["maximum"] == 17
        assert row["metrics"]["rx_decode_ms"]["n"] == 2
        assert row["metrics"]["changed_rx_decode_ms"]["n"] == 1
        assert row["metrics"]["changed_bytes"]["p50"] == 200
        assert row["metrics"]["timeout_wait_ms"]["p95"] == 5010
        assert row["metrics"]["asr_run_ms"]["p95"] == 55
        assert row["metrics"]["ttft_ms"]["p95"] == 88
        assert row["unavailable"]["tpot_ms"] == 1 and "tpot_ms" not in row["metrics"]
        assert all(x not in json.dumps(report) for x in (INSTANCE, LIVE, "not-for-export"))
    with pytest.raises(ValueError):
        diag.summarize(file, "server", trace="0"*16)
    ready.write_text("{}")
    with pytest.raises(ValueError):
        diag.summarize(file, "server", ready=ready)


def test_missing_history_malformed_fields_and_oversized_line(tmp_path):
    file = log(tmp_path / "events", [
        dict(kind="not-for-export"),
        dict(kind="admission", trace="not-for-export"),
        dict(kind="frame", bytes=1, capture_ms=math.inf, encode_ms=True),
        dict(kind="frame", bytes=-4, capture_ms="not-for-export", encode_ms=2),
        dict(kind="stop", released=1, requested=2),
        dict(kind="pong", rtt=math.nan),
        dict(kind="heard", last=-5, received=8),
        dict(kind=["not-for-export"]),
    ])
    with file.open("ab") as f:
        f.write(b"\xff\n" + b"z"* (diag.BOUND * 3) + b"\n{}\nnull\n")
    log(file, [dict(kind="say")])
    report = diag.summarize(file, "client")
    assert report["malformed_rows_in_file"] == 5
    row, = report["sessions"]
    assert row["trace"] is None and not row["closed"]
    assert row["counts"]["say"] == 1 and row["metrics"]["encode_ms"]["n"] == 1
    assert row["unavailable"]["capture_ms"] == 2 and "rtt_ms" not in row["metrics"]
    assert {"voice_to_heard_ms", "stop_to_release_ms"} <= row["unavailable"].keys()
    assert "not-for-export" not in json.dumps(report, allow_nan=False)
    assert diag.session_key("not-for-export") is None
    assert diag.quantiles(range(1, 101))["p95"] == 95


def test_standalone_isolated_cli_preserves_source_and_destination(tmp_path):
    file = log(tmp_path / "events.jsonl", [dict(kind="open")])
    out = tmp_path / "summary.json"
    before = file.read_bytes()
    args = [sys.executable, "-I", "-S", str(Path(diag.__file__).resolve()), "--client", str(file)]
    child = subprocess.run([*args, "--out", str(out)], capture_output=True, check=True, cwd=tmp_path)
    assert b"sessions 1" in child.stdout and b"not-for-export" not in out.read_bytes()
    assert not json.loads(out.read_bytes())["sessions"][0]["closed"]
    out.write_text("keep")
    for name in (out, file):
        assert diag.main(args[4:] + ["--out", str(name)]) == 1
    assert out.read_text() == "keep" and file.read_bytes() == before


def test_portable_requires_one_local_run_name(tmp_path):
    name = "20260101-120101-" + LOCAL
    valid = tmp_path.resolve() / "runs" / name
    valid.mkdir(parents=True)
    file = log(valid / "events.jsonl", [dict(kind="open")])
    for bad in ("..", "runs/" + name, name + "/.", str(valid), "/runs", "--check", name[:-1]+"f"):
        assert diag.portable(tmp_path, bad) == 1
    assert not (valid / "diagnosis.json").exists()
    assert diag.portable(tmp_path.resolve(), name) == 0
    assert diag.portable(tmp_path.resolve(), name) == 1
    assert json.loads((valid / "diagnosis.json").read_bytes()) == diag.summarize(file, "client")


def test_report_overlapping_reply_outcomes_without_any_text():
    c, s = diag.Stats("client", None), diag.Stats("server", None)
    c.add("unpaired_reply", {"phrase": "private"})
    c.add("reject", {"code": "stale", "superseded": True})
    c.add("reject", {"code": "stale", "superseded": "private"})
    s.add("terminal_reobserve", {"turn": "private"})
    assert dict(c.counts) == dict(unpaired_reply=1, superseded=1, reject_stale=2, reject=2)
    assert dict(s.counts) == dict(terminal_reobserve=1)
