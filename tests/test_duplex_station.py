"""Local fixtures with synthetic PCM and a virtual clock. Never call the speaker."""
from __future__ import annotations

import hashlib
import http.client
import json
import struct
import sys
import threading
import wave

import pytest

from bench.duplex import Case, cases, manifest
from bench.duplex.audio import RATE, THRESHOLD, script
from bench.duplex.calibration import reference
from bench.duplex.judge import ACTIONS, TRIGGER, judge
from bench.duplex.score import score
from bench.duplex import station as lab
from bench.duplex.targets import Channel, Listener

CLIP = lab.Clip(b"faked", 80, 1520, 1600)


class Clock:
    def __init__(self):
        self.now = 17

    def __call__(self):
        return self.now


def fixture(task="T4", variant="correction"):
    case = Case(task, variant, "synthetic", 1)
    return lab.Trial(case, dict.fromkeys(lab.names(case), CLIP), lambda: None, Clock())


def arm(trial):
    trial.arm()
    assert trial.next_audio() is None
    trial.clock.now += lab.READY_MS
    assert trial.next_audio() is CLIP
    assert trial.next_audio() is None
    assert not trial.tick()


def test_all_recording_files_and_real_takes_have_an_identical_pairing():
    prompts, jobs = script()
    clips = lab.recording_script()["recordings"]
    assert len(clips) == len(jobs) == 48
    for c in cases(("recorded",)):
        names = lab.names(c)
        assert names[0].endswith(".open")
        for key in names:
            same = key.replace(".recorded.", ".synthetic.")
            item = clips[key+".wav"]
            assert item["lines"] == [prompts[k]["text"] for k in jobs[same]]
            assert item["pause_ms"] == (2000 if c.variant == "pause" else 0)
        if c.interrupt:
            owner, who = (clips[key+".wav"]["speaker"] for key in names)
            assert owner == c.take and (who != owner) == (c.variant == "background")


@pytest.mark.parametrize("source", ["synthetic", "recorded"])
def test_audio_identity_checks_before_playback_and_reuse(source, tmp_path):
    pcm = struct.pack("<4h", 0, 0, -500, 0)
    prompts, jobs = script()
    meta = dict(plan=manifest()["sha256"], sample_rate=RATE, threshold=THRESHOLD, clips={})
    for k in jobs:
        key = k.replace("synthetic", source)
        path = tmp_path/(key+".wav")
        with wave.open(str(path), "wb") as f:
            f.setparams((1, 2, RATE, 0, "NONE", "raw"))
            f.writeframes(pcm)
        meta["clips"][key] = dict(samples=4, first=2, end_exclusive=3,
                                  voice=prompts[jobs[k][0]]["voice"], pcm_sha256=hashlib.sha256(pcm).hexdigest())
    if source == "synthetic":
        lab.write(tmp_path/"clips.json", meta)
    identity, clips = lab.load(tmp_path, source)
    assert identity["count"] == len(clips) == 48
    assert clips[key].data.endswith(pcm)
    assert "clips" not in identity and str(tmp_path) not in json.dumps(identity)
    lab.Book(tmp_path/"book", identity)
    path.write_bytes(path.read_bytes()[:-2] + b"\x02\x00")
    with pytest.raises(ValueError):
        next_id, _ = lab.load(tmp_path, source)
        lab.Book(tmp_path/"book", next_id)
    path.write_bytes(path.read_bytes()[:-8] + bytes(8))
    with pytest.raises(ValueError, match="silent"):
        lab.load(tmp_path, source)


@pytest.mark.parametrize("source", ["synthetic", "recorded"])
def test_station_retains_denominator_and_only_exports_application_marks(source, tmp_path):
    book = lab.Book(tmp_path/"test", dict(plan=manifest()["sha256"], source=source,
                                        version=lab.VERSION, audio_sha256="d"*64, count=48))
    clips = {n: CLIP for c in book.plan for n in lab.names(c)}
    total = 0
    for case in book.plan:
        folder, trial = book.next(clips)
        trial.clock = Clock()
        assert trial.case == case
        arm(trial)
        trial.clock.now += 100
        trial.returned()
        for at, code in reference(case):
            if code not in ACTIONS[case.task]:
                continue
            trial.clock.now = trial.zero + at
            trial.record(code)
            clip = trial.next_audio()
            if clip:
                assert case.interrupt and code in TRIGGER[case.task]
                trial.clock.now += 100
                trial.returned()
        trial.clock.now = trial.zero + lab.TIMEOUT_MS + lab.QUIET_MS
        assert trial.tick()
        result = trial.result()
        assert not result["failed"] and len(result["software"]) == 1+int(case.interrupt)
        total += len(result["software"])
        lab.write(folder/"events.json", result)
    assert total == 78
    with pytest.raises(ValueError, match="48"):
        book.next(clips)
    data = lab.Book(book.root).draft()
    assert len(data["rows"]) == 48 and data["source"] == source and not data["calls_observed"]
    assert "software" not in json.dumps(data)
    assert score(data)["summary"]["status"] == "incomplete"
    assert score(data)["summary"]["task_success"]["n"] == 0
    for c, row in zip(book.plan, data["rows"], strict=True):
        labels = [e for e in reference(c) if e[1] not in ACTIONS[c.task]]
        assert judge(c, sorted(row["events"] + labels))["passed"]


def test_aborted_crashed_and_foreign_marks_are_never_silent_retries(tmp_path):
    book = lab.Book(tmp_path/"run", dict(plan=manifest()["sha256"], source="synthetic",
                                       version=lab.VERSION, audio_sha256="d"*64, count=48))
    clips = {n: CLIP for c in book.plan for n in lab.names(c)}
    first, a = book.next(clips)
    _, race = book.next(clips)
    a.arm()
    with pytest.raises(FileExistsError):
        race.arm()
    second, b = book.next(clips)
    b.arm()
    b.abort()
    lab.write(second/"events.json", b.result())
    assert [r["events"] for r in book.draft()["rows"]] == [[[0, "error"]]]*2
    assert book.next(clips)[0].name == "03"
    lab.write(first/"events.json", dict(id=a.case.key, events=[[18, "observe.end"]]))
    with pytest.raises(ValueError, match="unexpected event"):
        book.draft()


def test_trigger_during_playback_waits_for_return_and_does_not_skip_early_submits():
    t = fixture()
    arm(t)
    t.clock.now += 20
    t.record("title.ok")
    t.record("body.base")
    t.record("save")
    assert t.next_audio() is None
    t.clock.now += 80
    t.returned()
    assert t.next_audio() is CLIP
    t.clock.now += 100
    t.returned()
    t.record("title.ok")
    assert t.next_audio() is None
    t.record("body.new")
    t.record("save")
    t.clock.now += 47000
    assert t.tick()
    data = t.result()
    assert [v["call_ms"] for v in data["software"]] == [0, 100]
    assert data["software"][1]["estimated_end_ms"] == 195
    rows = sorted(data["events"]+[[95, "opening.end"], [105, "cue.start"],
                                  [195, "cue.end"], [47200, "observe.end"]])
    errors = judge(t.case, rows)["reasons"]
    assert {"duplicate_submission", "wrong_submission", "submitted_before_cue_end"} <= set(errors)


@pytest.mark.parametrize("mode", ["early", "idle", "late_trigger", "blocked", "abort", "continuous"])
def test_failure_missing_trigger_and_observation_limits(mode):
    t = fixture()
    if mode == "early":
        t.arm()
        t.record("title.ok")
    else:
        arm(t)
        if mode == "blocked":
            t.clock.now += 4000
        else:
            t.returned()
            t.clock.now += lab.TIMEOUT_MS + 100
            if mode in ("late_trigger", "continuous"):
                t.record("title.ok")
            if mode == "abort":
                t.abort()
            if mode != "abort":
                assert not t.tick() and not t.next_audio()
            t.clock.now += lab.QUIET_MS
            if mode == "continuous":
                t.clock.now += 15001
                t.record("title.other")
    assert t.tick()
    data = t.result()
    assert len(data["software"]) <= 1 and not t.next_audio()
    assert data["failed"] == (mode not in ("idle", "late_trigger"))
    if data["failed"]:
        assert data["events"][-1][1] == "error"


def test_audio_sink_failure_kept_without_retry():
    t = fixture()
    t.arm()
    t.clock.now += lab.READY_MS
    played = []

    def fail(data):
        played.append(data)
        raise RuntimeError("private device name")

    lab.drive(t, fail)
    assert played == [CLIP.data]
    assert t.done and "private" not in json.dumps(t.result())


def test_ordered_browser_channel_rejects_duplicate_and_unknown_payloads():
    trial = fixture("K1", "agree")
    channel = Channel(trial)
    with pytest.raises(ValueError):
        channel.accept([0, "enter"])
    channel.accept([0, "begin"])
    trial.clock.now += lab.READY_MS
    assert trial.next_audio() is CLIP
    for bad in (None, [0, "begin"], [True, "select"], [2, "select"], [1, "title.ok"],
                [1, "observe.end"], [1, "user name"], [1, 9], [1, "pulse", "extra"]):
        with pytest.raises(ValueError):
            channel.accept(bad)
    assert trial.events == []
    channel.accept([1, "select"])
    channel.accept([2, "name.ok"])
    channel.accept([3, "enter"])
    channel.accept([4, "enter"])
    assert [c for _, c in trial.events] == ["select", "name.ok", "enter", "enter"]


def test_browser_listener_limits_origin_path_body_and_reloads():
    trial = fixture("T2", "correction")
    with Listener(trial) as server:
        assert server.server_address[0] == "127.0.0.1"
        worker = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        worker.start()

        def request(payload=None, path=None, **changes):
            headers = {"Host": server.host, "Origin": "http://"+server.host,
                       "Content-Type": "application/json", **changes}
            conn = http.client.HTTPConnection(*server.server_address, timeout=2)
            try:
                conn.request("GET" if payload is None else "POST", path or server.channel.path,
                             body=json.dumps(payload) if payload is not None else None, headers=headers)
                reply = conn.getresponse()
                return reply.status, reply.read(), reply.headers
            finally:
                conn.close()

        try:
            status, html, headers = request()
            assert status == 200 and b"default-src 'none'" in headers["Content-Security-Policy"].encode()
            assert b"correction" not in html and b"PASS" not in html and b"__TASK__" not in html
            assert request(path="/")[0] == 404
            assert request(Host="external.example")[0] == 404
            begin = [0, "begin"]
            assert request(begin, Origin="null")[0] == 403
            assert request(begin, Origin="https://external.example")[0] == 403
            assert request(begin, **{"Content-Type":"text/plain"})[0] == 403
            assert request([0, "z"*130])[0] == 400
            assert request(begin)[:2] == (200, b"ok")
            assert request()[0] == 404
            assert request(begin)[0] == 400
            trial.clock.now += lab.READY_MS
            trial.next_audio()
            trial.returned()
            assert request([1, "reminder.new"])[:2] == (200, b"ok")
            trial.clock.now += 48000
            assert request([2, "pulse"])[:2] == (200, b"end")
        finally:
            server.shutdown()
            worker.join(2)


def test_speaker_requires_explicit_switch_and_run_action(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["station", "run", "--out", "here", "--source", "synthetic",
                                      "--clips", "here"])
    monkeypatch.setattr(lab, "load", lambda *_: pytest.fail("read before authorization"))
    with pytest.raises(SystemExit) as exc:
        lab.main()
    assert exc.value.code == 2
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--p"])
    with pytest.raises(SystemExit) as exc:
        lab.main()
    assert exc.value.code == 2


def test_bundle_refuses_unrecognized_audio_even_with_consistent_input_manifest(tmp_path, monkeypatch):
    from bench.duplex import bundle
    assert all(name.startswith("bench/") and not name.endswith(".exe") for name in bundle.FILES)
    assert not any("check_" in name for name in bundle.FILES)
    p = tmp_path/"source.wav"
    with wave.open(str(p), "wb") as f:
        f.setparams((1, 2, RATE, 0, "NONE", "raw"))
        f.writeframes(struct.pack("<4h", 0, 200, -500, 0))
    clips = {k: lab.Clip.load(p) for k in script()[1]}
    dummy = dict(plan=manifest()["sha256"])
    monkeypatch.setattr(bundle, "load", lambda *_: (dummy, clips))
    monkeypatch.setattr(bundle, "ROOT", tmp_path)
    reference = tmp_path/"docs/evidence/windows-interruption-vad-v1.json"
    lab.write(reference, dict(**dummy, pcm_sha256=dict.fromkeys(clips, "0"*64)))
    with pytest.raises(ValueError, match="unrecognized samples"):
        dict(bundle.media(tmp_path))


def test_elapsed_time_frozen_before_user_closes_browser_window():
    trial = fixture("D1", "clean")
    arm(trial)
    trial.clock.now += 100
    trial.returned()
    trial.clock.now = trial.zero + 48000
    assert trial.tick()
    trial.clock.now += 120000
    assert trial.result()["elapsed_ms"] == 48000
