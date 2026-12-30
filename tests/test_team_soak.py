"""Offline checks for the packaged-client evidence and failure denominators."""
import json

from bench import team_soak as soak
from bench.concurrent import summary
from bench.parallel import voice_round


def write(path, rows):
    path.write_text("".join(json.dumps(e) + "\n" for e in rows), encoding="utf-8")
    return path


def test_rotation_distributes_speech_and_text_evenly():
    for clients in (1, 2, 4, 6, 8):
        counts = []
        for number in range(1, 5):
            counts.append(sum(voice_round(i, number) for i in range(1, clients + 1)))
        assert counts == [0, clients, (clients + 1) // 2, clients // 2]
        assert sum(voice_round(i, number) for i in range(1, clients + 1)
                   for number in range(1, 541)) == 270 * clients


def test_controls_are_not_counted_as_spoken_stops_or_completed_tasks():
    common = dict(start_at=0., ok=True, heard_count=0, clicks=1, wrong=0, asr_match=None)
    rows = [dict(rounds=[dict(common, slot=1, stopped=True, stop_ack_ms=20, steps_after_stop=0)]),
            dict(rounds=[dict(common, slot=2, stopped=False, first_action_ms=1)])]
    r = summary(rows, 2, 1, 400)
    assert r["correct"] == r["expected"] == r["stopped"] == 1
    assert r["transcripts"] == r["matched"] == r["steps_after_stop"] == 0
    assert r["stop_ack_ms"] == dict(n=1, median=20, p95=20)
    assert r["timing"]["first_action_ms"]["n"] == 1
    r = summary([rows[0]], 2, 1, 400)
    assert r["expected"] == r["missing"] == 1 and r["correct"] == 0


def event(name, seq, a, w, **extra):
    return dict(kind="model_" + name, seq=seq, active=a, waiting=w, **extra)


def test_fifo_order_and_eligibility_are_audited_separately(tmp_path):
    rows = [event("enter", 1, 0, 1), event("enter", 2, 0, 2),
            event("acquire", 2, 1, 1, wait_ms=3), event("release", 2, 0, 1, hold_ms=12),
            event("acquire", 1, 1, 0, wait_ms=8), event("release", 1, 0, 0, hold_ms=13)]
    p = tmp_path / "fixture.jsonl"
    r = soak.server_report(write(p, rows))
    assert r["fifo_violations"] == r["nonmonotonic_grants"] == 1
    assert r["leaked"] == r["lifecycle_errors"] == 0
    rows.insert(2, event("recheck", 1, 0, 2, ready=False))
    rows.insert(5, event("recheck", 1, 0, 1, ready=True))
    r = soak.server_report(write(p, rows))
    assert r["fifo_violations"] == 0 and r["nonmonotonic_grants"] == 1
    assert r["max_model_wait_ms"] == 8 and r["simulated_hold_ms"]["median"] == 12.5
    rows[4]["waiting"] = 2
    r = soak.server_report(write(p, rows[:-1]))
    assert r["leaked"] == r["lifecycle_errors"] == 1


def test_client_report_counts_real_observations_only(tmp_path):
    rows = []
    events = [dict(kind="open")]
    for number in range(1, 5):
        wav = voice_round(1, number)
        rows.append(dict(slot=1, ok=True, status="done", hits=1, clicks=1, wrong=0,
                         heard_count=int(wav), asr_match=True if wav else None, mode="wav" if wav else "text",
                         first_action_ms=100 if wav else 200))
        for real in (True, False):
            events.append(dict(kind="step", real=real, done=number*1000))
    events.append(dict(kind="closed"))
    write(tmp_path / "events.jsonl", events)
    result = tmp_path / "result.json"
    result.write_text(json.dumps(dict(ok=True, rounds=rows)))
    r = soak.client_report(tmp_path, 1, 4)
    assert r["ok"] and r["steps"] == r["valid"] == 4 and r["span_s"] == 3
    assert r["frame_worker"] is False
    result.write_text(json.dumps(dict(ok=True, rounds=rows, frame_worker=True)))
    assert soak.client_report(tmp_path, 1, 4)["frame_worker"] is True
    assert r["by_mode"]["wav"]["first_action_ms"]["median"] == 100
    assert not soak.client_report(tmp_path, 2, 4)["ok"]
    assert not soak.client_report(tmp_path, 1, 5)["ok"]
    rows[0]["wrong"] = 1
    result.write_text(json.dumps(dict(ok=True, rounds=rows)))
    assert not soak.client_report(tmp_path, 1, 4)["ok"]


def test_every_client_must_meet_both_duration_and_step_floor():
    c = dict(connect=2, disconnect=2, heard=4, action=16, did=16, model_enter=16,
             model_acquire=16, model_release=16)
    server = dict(events=c, all_disconnected=True, clients=2, fifo_violations=0, nonmonotonic_grants=0,
                  lifecycle_errors=0, leaked=0, max_active=2)
    trial = dict(ok=True, correct=8, expected=8, duplicate=0, wrong=0, missing=0, matched=4, transcripts=4)
    slots = [dict(slot=i, ok=True, steps=4, span_s=60.) for i in (1, 2)]
    goals = dict(clients=2, rounds=4, min_steps=4, min_minutes=1)
    assert all(soak.verify(server, slots, trial, goals).values())
    slots[1]["span_s"] = 59.99
    assert not soak.verify(server, slots, trial, goals)["sustained"]
    slots[1].update(span_s=61, steps=3)
    assert not soak.verify(server, slots, trial, goals)["sustained"]
    c.update(model_cancel=1, did=15)
    failed = soak.verify(server, slots, trial, goals)
    assert not failed["balanced"] and not failed["no_failures"]




def test_diagnoses_both_ends_without_copying_trace_into_saved_evidence(tmp_path):
    import pytest

    server = tmp_path / "events.jsonl"
    (tmp_path / "ready").write_text(json.dumps(dict(instance_id="a"*32)))
    sid = "live" + "04ba"*8
    key = soak.diagnose.session_key(sid)
    orders = ("say", "heard", "heard", "say")
    backend = [dict(kind="connect", instance_id="a"*32)]
    desk = [dict(kind="open"), dict(kind="admission", trace=key)]
    for task, kind in enumerate(orders, 1):
        backend += [dict(kind=kind)] + [dict(kind="model_acquire", wait_ms=5), dict(kind="did")]*2
        if kind == "say":
            desk.append(dict(kind="typed", requested=1))
        desk.extend((dict(kind=kind, last=1, t=10, task=task, received=9),
                     dict(kind="step", real=True, did=True, done=50, task=task)))
    write(server, [dict(session=sid, **r) for r in backend+[dict(kind="disconnect")]])
    (tmp_path / "1").mkdir()
    file = tmp_path / "1/events.jsonl"
    goals = dict(clients=1, rounds=4)
    for trace in ("0000"*8, key):
        desk[1]["trace"] = trace
        write(file, [dict(session="0123"*3, **r) for r in desk+[dict(kind="closed")]])
        if trace != key:
            with pytest.raises(ValueError):
                soak.paired_diagnoses(server, tmp_path, goals)
        else:
            results = soak.paired_diagnoses(server, tmp_path, goals)
            assert len(results) == 1 and "trace" not in json.dumps(results)
            assert results[0]["client"]["counts"]["say_with_input"] == 2
            assert results[0]["server"]["metrics"]["model_wait_ms"]["n"] == 8


def test_operator_export_filters_and_overwrite_refusal(tmp_path, monkeypatch):
    from pathlib import Path
    from bench import check_exports as exports

    # Use the portable entry point in-process for this test. The standalone
    # --check-exports run starts all EXEs from their temporary installations.
    backend = tmp_path / "service/backend"
    backend.mkdir(parents=True)
    instance = "a" * 32
    (backend / "ready").write_text(json.dumps(dict(instance_id=instance)))
    events = backend / "events.jsonl"
    sessions, pairs = [], []
    tasks = tmp_path / "tasks"
    for slot in range(1, 4):
        sid = f"live{slot:032x}"
        key = soak.diagnose.session_key(sid)
        sessions.extend([dict(session=sid, kind="connect", instance_id=instance),
                         dict(session=sid, kind="disconnect")])
        desktop = tasks / str(slot)
        desktop.mkdir(parents=True)
        events_file = write(desktop / "events.jsonl", [
            dict(session=f"{slot:012x}", kind=name, trace=key)
            for name in ("open", "admission", "closed")])
        front, = soak.diagnose.summarize(events_file, "client")["sessions"]
        front.pop("trace")
        pairs.append(dict(slot=slot, client=front))
    write(events, sessions)
    for pair, peer in zip(pairs, soak.diagnose.summarize(events, "server")["sessions"], strict=True):
        peer.pop("trace")
        pair["server"] = peer
    launch = exports.launch
    observed = []

    def in_process(args, cwd, expected=0):
        if "--diagnose" in args:
            assert args[0] == cwd / "Skydive.exe"
            assert soak.diagnose.portable(cwd.resolve(), args[2]) == expected
        else:
            launch(args, cwd, expected)

    def reader(front, full, singles, work):
        observed.append([f["sessions"][0]["trace"] for f in front])
        assert len(set(observed[0])) == 3
        assert [s["sessions"][0] for s in singles] == full["sessions"]

    monkeypatch.setattr(exports, "launch", in_process)
    monkeypatch.setattr(exports, "check_reader", reader)
    result = exports.check(tmp_path, tasks, Path(soak.diagnose.__file__).resolve(), pairs)
    assert len(observed) == 1
    assert result == dict(clients=3, server_all=1, scoped=3, historical=3, rejected_overwrite=4,
                          rejected_selector=2, reader_pairs_per_order=3, orders=2)
