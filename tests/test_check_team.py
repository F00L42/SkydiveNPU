"""Verify the q4 host checks from local records without importing a model."""
import json
import os
from pathlib import Path
import sys
import time

import pytest

from deploy import check_team


ENV = {"PROFILE": "q4", "ONLINE_LIMIT": "8", "MODEL_SEQS": "4", "MODEL_WAIT_MS": "5000"}


def write(path, **fields):
    path.write_text(json.dumps(fields), encoding="utf-8")


def probes(width):
    for size in ("448x448", "1280x736"):
        for right in (False, True):
            yield dict(kind="request", images=1)
            yield dict(kind="probe", size=size, right=right, passed=True, complete=True)
    yield dict(kind="request", images=2)
    yield dict(kind="history_probe", size="1280x736", right=False, passed=True, complete=True)
    if width > 1:
        for wave, batch in enumerate((2, width), 1):
            for slot in range(1, batch + 1):
                common = dict(wave=wave, batch=batch, slot=slot)
                yield dict(kind="parallel_request", images=2 if wave == 2 and slot <= 2 else 1, **common)
                history = wave == 2 and slot <= 2
                yield dict(kind="parallel_probe", passed=True, complete=True,
                           history=history, size="1280x736", right=(slot % 2 == 0) != history, **common)
            yield dict(kind="parallel_warmup", batch=batch, hits=batch, wave=wave)


def emit(run, rows):
    path = run / "probes.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in rows), encoding="utf-8")
    amend(run / "ready", dict(probe_start=0, probe_end=path.stat().st_size))


@pytest.fixture
def run(tmp_path, monkeypatch):
    run = tmp_path / "q4"
    run.mkdir()
    (tmp_path / "asr.pid").write_text("42", encoding="ascii")
    (tmp_path / "model.pid").write_text("123", encoding="ascii")
    write(run / "ears.ready", pid=42, admission="request-fifo-v1", clients=8, audio_streams=8,
          asr_workers=1, device="npu:0", probe_drain=True,
          model="speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online",
          funasr="1.4.30", chunk=[0, 10, 5], silence_ms=200, speech_start=True,
          vad="silero", vad_device="cpu", silero_vad="6.3", vad_threshold=0.9, vad_start_frames=5)
    write(run / "ready", pid=123, admission="request-fifo-v1", mode="qwen4", port=19970, instance_id="a"*32,
          clients=8, online_limit=8, model_seqs=4, model_wait_ms=5000)
    emit(run, probes(4))
    write(run / "state.json", online=8, model_active=4, model_waiters=2, instance_id="a"*32, private="do-not-print")
    monkeypatch.setattr(Path, "is_socket", lambda p: p == run / "ears.sock")
    return run


def amend(path, changes):
    data = json.loads(path.read_text(encoding="utf-8"))
    write(path, **dict(data, **changes))


def test_asr_before_model_and_full_team_diagnostics(run):
    result = check_team.team(run, env=ENV)
    assert result["audio_streams"] == 8 and result["parallel_passed"] == [2, 4]
    assert result["serial_passed"] == 5 and result["load"] == dict(online=8, model_active=4, model_waiters=2)
    (run / "ready").unlink()
    (run / "state.json").unlink()
    assert check_team.team(run, asr_only=True, env=ENV)["ok"]
    with pytest.raises(ValueError, match="ready"):
        check_team.team(run, env=ENV)


@pytest.mark.parametrize("name,invalid", [
    ("ears.ready", {"pid": 55}), ("ears.ready", {"admission": "fifo-v2"}),
    ("ears.ready", {"probe_drain": False}),
    ("ears.ready", {"asr_workers": True}), ("ears.ready", {"device": "cpu"}),
    ("ears.ready", {"chunk": [0, 5, 2]}), ("ears.ready", {"silence_ms": 400}),
    ("ears.ready", {"vad_threshold": 0.5}), ("ears.ready", {"vad_start_frames": 3}),
    ("ears.ready", {"speech_start": 1}), ("ears.ready", {"audio_streams": 4}),
    ("ready", {"pid": 0}), ("ready", {"model_wait_ms": 10}), ("ready", {"online_limit": 2}),
    ("ready", {"mode": "replay"}), ("ready", {"model_seqs": 5}), ("ready", {"port": 19971}),
    ("state.json", {"online": 2}), ("state.json", {"model_active": 6}),
    ("state.json", {"model_waiters": -1}), ("state.json", {"model_waiters": True}),
    ("ready", {"instance_id": "a"*31}), ("state.json", {"instance_id": "b"*32}),
    ("ready", {"probe_start": True}), ("ready", {"probe_start": -1}),
    ("ready", {"probe_end": 0}),
])
def test_inconsistent_or_wrong_profile_is_blocked(run, name, invalid):
    amend(run / name, invalid)
    with pytest.raises(ValueError):
        check_team.team(run, env=ENV)


def test_socket_and_startup_timestamps(run, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(Path, "is_socket", lambda p: False)
        with pytest.raises(ValueError, match="socket"):
            check_team.team(run, env=ENV)
    old = time.time() - 15
    os.utime(run / "state.json", (old, old))
    with pytest.raises(ValueError, match="Stale state"):
        check_team.team(run, env=ENV)
    os.utime(run / "probes.jsonl", (old, old))
    with pytest.raises(ValueError, match="startup"):
        check_team.verify(run)
    os.utime(run / "ears.ready", (old, old))
    with pytest.raises(ValueError, match="Stale ears.ready"):
        check_team.team(run, env=ENV)


def test_reject_single_image_missing_or_extra_wave_even_when_hits_match(run):
    valid = list(probes(4))
    for altered in (valid[:-1], valid + valid[-1:], [dict(r, images=1) for r in valid],
                    [r for r in valid if r["kind"] != "parallel_request"],
                    [dict(r, complete="False") for r in valid]):
        emit(run, altered)
        with pytest.raises(ValueError):
            check_team.verify(run)
    # A completed current startup supersedes a failed one in the same log.
    emit(run, [dict(r, passed=False) for r in valid] + valid)
    assert check_team.verify(run) == [2, 4]


@pytest.mark.parametrize("env", [{}, dict(ENV, CLIENTS="4"), dict(ENV, PROFILE="graph"),
                                 dict(ENV, MODEL_SEQS="9"), dict(ENV, MODEL_WAIT_MS="0")])
def test_refuse_legacy_or_invalid_shell_profile(run, env):
    with pytest.raises(ValueError):
        check_team.team(run, env=env)


def test_cli_reports_no_arbitrary_strings(run, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["check_team.py", "--team", "--run", str(run)])
    monkeypatch.delenv("CLIENTS", raising=False)
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    assert check_team.main() == 0
    output = capsys.readouterr().out
    assert json.loads(output)["ok"] and "do-not-print" not in output
    (run.parent / "asr.pid").write_text("hidden-path", encoding="ascii")
    assert check_team.main() == 1
    output = capsys.readouterr().out
    assert not json.loads(output)["ok"] and "hidden-path" not in output




def test_previous_success_or_interrupted_lines_cannot_authorize_this_start(run):
    log, ready = run/"probes.jsonl", run/"ready"
    valid = log.read_bytes()
    log.write_bytes(valid + b'{"unfinished":' + valid)
    amend(ready, dict(probe_start=log.stat().st_size - len(valid), probe_end=log.stat().st_size))
    assert check_team.team(run, env=ENV)["serial_passed"] == 5
    log.write_bytes(valid + b'{"kind":"request","images":1}\n')
    amend(ready, dict(probe_start=len(valid), probe_end=log.stat().st_size))
    with pytest.raises(ValueError):
        check_team.team(run, env=ENV)
    emit(run, [*probes(4), *probes(4)])
    with pytest.raises(ValueError):
        check_team.team(run, env=ENV)


@pytest.mark.parametrize("kind,change", [
    ("request", {"images": True}), ("parallel_probe", {"slot": True}),
    ("parallel_request", {"images": True}), ("parallel_probe", {"history": True}),
    ("parallel_probe", {"right": True}), ("parallel_probe", {"size": "64x64"}),
    ("parallel_warmup", {"wave": True}),
])
def test_current_probe_shape_is_checked_against_the_turn(kind, change, run):
    rows = list(probes(4))
    next(e for e in rows if e["kind"] == kind).update(change)
    emit(run, rows)
    with pytest.raises(ValueError):
        check_team.team(run, env=ENV)
