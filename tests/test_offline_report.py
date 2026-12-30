"""Offline reporting must fail closed on partial, mismatched or private inputs."""
import hashlib
import json
from pathlib import Path
import zipfile

import pytest

from bench import offline_report as evidence, windows_offline as suite
from bench.team_smoke import replay_transport
from deploy import release


def test_whole_protocol_uses_only_the_requested_local_package(tmp_path):
    root = tmp_path/"中文 空格"
    kit = tmp_path/"team"
    stages = list(suite.plan(root, kit))
    cases = dict(stages)
    assert len(cases) == len(stages) == 25
    assert list(cases)[:2] == ["board-audio", "vad-audio"]
    assert list(cases)[-1] == "soak"
    for name, step in stages:
        assert not any(arg.startswith(("http:", "https:")) for arg in step)
        assert str(root) in " ".join(step)
        if name in ("smoke", "soak", "demo") or name.startswith("matrix-"):
            assert step[step.index("--client")+1] == str(kit/evidence.WINDOWS)
    assert [k for k in cases if k.startswith("matrix-")] == [
        "matrix-1", "matrix-2", "matrix-4", "matrix-6", "matrix-8"]
    assert cases["soak"][cases["soak"].index("--rounds")+1] == "540"
    assert cases["soak"][cases["soak"].index("--min-steps")+1] == "500"
    assert cases["soak"][cases["soak"].index("--min-minutes")+1] == "30"
    assert [name for name, command in stages if "--timeline" in command] == ["matrix-8"]
    assert "--random-check" in cases["pixels"]
    assert cases["speed"][cases["speed"].index("--repeat")+1] == "32"
    assert "--paired" in cases["frames"] and cases["frames"][cases["frames"].index("--repeat")+1] == "24"
    assert "--timeout-case" in cases["cancel"]
    assert "--baseline" in cases["reply-old"] and "--baseline" not in cases["reply-new"]
    assert "--native" in cases["ui-release"]
    assert "--dense" in cases["ui-release"]
    assert len(list(suite.plan(root, kit, root/"board", root/"vad"))) == 23


def test_failed_stage_never_exports_a_successful_report(tmp_path, monkeypatch):
    from types import SimpleNamespace

    root = tmp_path/"trial"
    monkeypatch.setattr(suite, "sys", SimpleNamespace(platform="win32", version_info=(3, 12),
                                                      executable="virtual python"))
    monkeypatch.setattr(suite, "source_check", lambda kit: {})
    seen = []

    def run(args, **kwargs):
        assert "LIVENET_LIB" not in kwargs["env"] and "SKYDIVE_CONFIG" not in kwargs["env"]
        assert kwargs["cwd"] == suite.ROOT
        if args[1] == "-c":
            assert kwargs["env"]["PYTHONPATH"] == str(tmp_path)
            return SimpleNamespace(returncode=0)
        seen.append(args)
        assert "PYTHONPATH" not in kwargs["env"]
        return SimpleNamespace(returncode=3 if len(seen) == 2 else 0)

    monkeypatch.setenv("LIVENET_LIB", "not-the-target")
    monkeypatch.setenv("SKYDIVE_CONFIG", "private")
    monkeypatch.setattr(suite.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="vad-audio"):
        suite.execute(root, tmp_path, asr_deps=[tmp_path])
    assert len(seen) == 2 and not (root/"summary").exists()
    assert [json.loads(line)["exit"] for line in (root/"progress.jsonl").read_text().splitlines()] == [0, 3]
    with pytest.raises(FileExistsError):
        suite.execute(root, tmp_path)


def test_extracts_only_the_one_transport_to_new_temp_path(tmp_path):
    data = bytearray(256)
    data[:2] = b"MZ"
    data[60] = 64
    data[64:70] = b"PE\0\0d\x86"
    data[88:90] = b"\x0b\x02"
    package = tmp_path/"test.zip"
    with zipfile.ZipFile(package, "x") as z:
        z.writestr(release.TRANSPORT, data)
        z.writestr("other", b"private")
    dest = replay_transport(package, tmp_path)
    assert dest.read_bytes() == data and not (tmp_path/"other").exists()
    with pytest.raises(FileExistsError):
        replay_transport(package, tmp_path)
    with zipfile.ZipFile(package, "a") as z, pytest.warns(UserWarning):
        z.writestr(release.TRANSPORT, data)
    with pytest.raises(ValueError, match="one Windows"):
        replay_transport(package, tmp_path)


@pytest.mark.parametrize("value", [True, float("nan"), float("inf"), -1, "secret", [1], None])
def test_only_finite_numeric_measurements(value):
    assert evidence.numbers(dict(n=1, private="canary"), "n") == {"n": 1}
    with pytest.raises(ValueError):
        evidence.numbers({"n": value}, "n")


def test_matrix_sample_count_and_process_lifetime():
    with pytest.raises(ValueError):
        evidence.sample(dict(n=3, median=1, p95=2), 4)
    with pytest.raises(ValueError):
        evidence.cancellations(dict(trials=[]))
    m = dict(private_mib=10, rss_mib=12, handles=100, hostname="PRIVATE")
    rows = [dict(round=i, elapsed_s=1.2*i, clients=[m, m],
                 processes={"deploy.gateway":m, "bench.team_replay":m}) for i in (1, 20, 40)]
    samples = evidence.resources(rows, 2, 40)
    assert samples[-1]["clients_total"]["handles"] == 200 and "PRIVATE" not in json.dumps(samples)
    with pytest.raises(ValueError, match="missing process"):
        evidence.resources([rows[0], rows[-1]], 2, 40)
    with pytest.raises(ValueError, match="sampling"):
        evidence.resources(rows, 3, 40)


def test_partial_or_inconsistent_manifest(tmp_path):
    kit = tmp_path
    with zipfile.ZipFile(kit/evidence.WINDOWS, "x") as z:
        z.writestr(release.TRANSPORT, b"local")
    (kit/evidence.ARCHIVE).write_bytes(b"arm64")
    lines = [evidence.digest(kit/k)+"  "+k+"\n" for k in (evidence.WINDOWS, evidence.ARCHIVE)]
    manifest = kit/"KIT-SHA256SUMS"
    manifest.write_text("".join(lines))
    assert evidence.packages(kit)["livenet.dll"] == hashlib.sha256(b"local").hexdigest()
    for damaged in (lines[0], lines[0]*2 + lines[1], "".join(lines)[1:]):
        manifest.write_text(damaged)
        with pytest.raises(ValueError):
            evidence.packages(kit)


@pytest.mark.parametrize("version", ["old", "new"])
def test_driver_stall_evidence_catches_late_response_and_late_start(version):
    def row():
        stats = dict(n=24, median=164, p95=175, worst=178)
        return dict(held_ms=stats, response_ms=stats.copy(),
                    driver_starts=24 if version == "old" else 0,
                    responded_while_blocked=0 if version == "old" else 24,
                    device_name="not for export")

    cases = {k: row() for k in ("open-pause", "start-pause", "reset-pause", "open-text")}
    data = dict(repeat=24, stall_ms=160, results=cases)
    assert "device_name" not in json.dumps(evidence.microphone(data, version))
    cases["open-pause"]["driver_starts"] = 1
    with pytest.raises(ValueError, match="after cancellation"):
        evidence.microphone(data, version)
    cases["open-pause"] = row()
    cases["reset-pause"]["responded_while_blocked"] = 23
    with pytest.raises(ValueError, match="stall response"):
        evidence.microphone(data, version)


def test_rebuild_is_local_reproducible_and_no_script_breakout(tmp_path):
    data = dict(schema="windows-offline-v1", test="</script><script>unexpected()")
    pictures = Path(__file__).resolve().parents[1]/"docs/evidence/ui"
    page = evidence.render(data, pictures)
    assert "/*OFFLINE_DATA*/" not in page and page.count("</script>") == 1
    assert 'default-src \'none\'' in page and "innerHTML" not in page
    assert page.count("data:image/png;base64,") == 24 and r"\u003c/script" in page
    out = tmp_path/"summary"
    evidence.export(out, data, pictures=pictures)
    assert (out/"report.html").read_text("utf-8") == page
    with pytest.raises(FileExistsError):
        evidence.export(out, data, pictures=pictures)
    with pytest.raises(FileNotFoundError):
        evidence.export(tmp_path/"incomplete", data, runs=tmp_path, pictures=pictures)
    assert not (tmp_path/"incomplete").exists()


def test_reject_replay_mismatch_before_publishing(monkeypatch, tmp_path):
    monkeypatch.setattr(evidence, "packages", lambda _: {evidence.WINDOWS:"client", "livenet.dll":"same"})
    for name in ("screen_metrics", "cost", "voice", "cancellations"):
        monkeypatch.setattr(evidence, name, lambda *a: {})
    for value in ({}, {"transport_sha256":"other"}):
        monkeypatch.setattr(evidence, "read", lambda path: value)
        with pytest.raises(ValueError, match="replay transport"):
            evidence.collect(tmp_path)


def test_active_capture_report_rejects_unpaired_input_and_late_frames():
    import copy

    cases = {f"{op}-{event}" for op in ("capture", "encode", "resize", "compress")
             for event in ("stop", "pause", "takeover")}
    valid = dict(n=24, median=.2, p95=.3, worst=.4, hidden="private")
    row = dict(responded_while_blocked=0, interrupted_during_operation=24, published_before_stop=0,
               drop_ms=valid, stop_ms=valid, held_ms=valid, title="private")
    a = dict(mean=.4, p50=.2, p95=.3, path="private")

    def latency(n):
        return dict(n=n, median_paired_ms=-.1, serial=a, worker=a, device="private")

    data = dict(repeat=24, stall_ms=160,
                inline={k:dict(row) for k in cases},
                worker={k:dict(row, responded_while_blocked=24) for k in cases},
                delivery=dict(repeat=5, exact_payload_rgb_guard_receipts=True,
                              rows=[dict(group=k, checked=n+m, cold=latency(n), steady=latency(m))
                                    for k, n, m in [("1280x736", 15, 585),
                                                    ("idle-4k", 5, 115), ("caret-4k", 5, 115)]]))
    assert "private" not in json.dumps(evidence.frames(data))
    for key, value in (("responded_while_blocked", 23), ("published_before_stop", 1),
                       ("interrupted_during_operation", 22)):
        damaged = copy.deepcopy(data)
        damaged["worker"]["compress-stop"][key] = value
        with pytest.raises(ValueError, match="missed interruption"):
            evidence.frames(damaged)
    data["delivery"]["rows"][1]["steady"]["n"] = 114
    with pytest.raises(ValueError, match="incomplete delivery"):
        evidence.frames(data)


def test_local_and_delivered_operator_guides_must_match(tmp_path, monkeypatch):
    from deploy import kit, transfer

    monkeypatch.setattr(transfer, "check", lambda path: True)
    guide = "docs/Offline_Upgrade.md"
    monkeypatch.setattr(kit, "SUPPORT", [guide])
    (tmp_path/"docs").mkdir()
    (tmp_path/guide).write_text("stale copy")
    with pytest.raises(ValueError, match="Offline_Upgrade"):
        suite.source_check(tmp_path)


@pytest.mark.parametrize("fault", ["missing", "repeated", "source", "private_count", "extra_stop",
                                   "unpaired", "mislabel", "late", "lease"])
def test_reply_export_keeps_denominator_and_rechecks_each_case(fault):
    from bench.turn_order import cases

    def fixture(old):
        rows = []
        for track, ending, edge, delivery, utterances in cases():
            c = dict(heard=utterances, click=1, new=1, late_old=int(old))
            rows.append(dict(track=track, ending=ending, edge=edge, delivery=delivery,
                             utterances=utterances, counts=c, complete=True, matched=True,
                             settled=True, ok=not old, text="not for publication"))
        return dict(rows=rows, client=evidence.BASE if old else "working",
                    server=evidence.BASE if old else "working",
                    total=240, schema="windows-reply-order-v1", stops=0, passed=0 if old else 240,
                    clicked_once=240, new_once=240, late_old=240 if old else 0, matched=240, settled=240)

    data = {"reply-old": fixture(True), "reply-new": fixture(False),
            "reply-old-client": dict(fixture(True), server="working"),
            "reply-old-server": dict(fixture(True), client="working")}
    result = evidence.replies(data.__getitem__)
    assert "publication" not in json.dumps(result)
    assert result["new"]["team"]["partial"]["passed"] == 24
    new = data["reply-new"]
    r = new["rows"][2]
    if fault == "missing":
        new["rows"].pop()
    if fault == "repeated":
        new["rows"][3] = r
    if fault == "source":
        new["client"] = evidence.BASE
    if fault == "private_count":
        r["counts"]["title"] = "not for publication"
    if fault == "extra_stop":
        r["counts"]["stop"] = 1
    if fault == "unpaired":
        r["matched"] = False
    if fault == "mislabel":
        r["counts"]["click"] = 2
    if fault == "late":
        new["late_old"] = 1
    if fault == "lease":
        r["settled"] = False
    with pytest.raises(ValueError):
        evidence.replies(data.__getitem__)



@pytest.mark.parametrize("fault",["valid","missing","late","incorrect","negative","reduced"])
def test_speed_evidence_limits(fault):
    names = ("click","double","triple","drag","drag_stop","drag_takeover","shortcut","text")
    modes = ("deliberate","balanced","fast")
    values = {mode:{k:dict(n=32,median=3.5,p95=4.,worst=5.,raw="private") for k in names} for mode in modes}
    data = dict(schema="windows-action-speed-v1",repeat=32,units="ms",exact_events=True,
                synthetic=True,samples=values)
    if fault == "valid":
        report = evidence.speed(data)
        assert len(report)==3 and all(len(row)==8 for row in report.values())
        assert "raw" not in str(report)
        assert len(evidence.pictures_for(dict(speed=report)))==27
        return
    if fault == "missing":
        del values["fast"]["text"]
    if fault == "negative":
        values["fast"]["click"]["median"] = -1
    if fault == "late":
        values["balanced"]["shortcut"]["worst"] = float("inf")
    if fault == "incorrect":
        data["exact_events"] = False
    if fault == "reduced":
        values["balanced"]["drag"]["n"] = 31
    with pytest.raises((ValueError,KeyError)):
        evidence.speed(data)
