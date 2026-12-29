import json
from pathlib import Path
import sys

import pytest

from bench import concurrent


@pytest.mark.parametrize("mixed", [False, True])
def test_portable_clients_share_barrier_with_separate_group_metrics(tmp_path, monkeypatch, mixed):
    packages = [tmp_path / name / "Skydive.exe" for name in ("first-site", "second-site")]
    for path in packages:
        path.parent.mkdir()
        path.touch()
    out = tmp_path / "trial"
    launches = []

    class Worker:
        def __init__(self, args, cwd):
            package, option, plan_path = args
            plan = json.loads(plan_path.read_text("utf8"))
            slot = plan["slot"]
            launches.append((package, cwd))
            assert option == "--bench-plan"
            assert Path(plan["go"]) == out / "go.json"
            assert plan["sync_rounds"] and plan["rounds"] == 2
            if mixed and slot % 2 == 0:
                assert "wav" not in plan
            else:
                assert Path(plan["wav"]) == tmp_path / f"{slot}.wav"
            dest = Path(plan["out"])
            dest.mkdir()
            rows, events = [], []
            for task in (1, 2):
                (dest / ("ready.json" if task == 1 else "ready-2.json")).touch()
                rows.append(dict(slot=slot, ok=True, start_at=100 * task, first_action_ms=400 + slot,
                                 first_action_from_start_ms=500, heard_ms=120, done_ms=600,
                                 stopped=False, wrong=0, clicks=1, heard_count=1, asr_match=True))
                # Numerically overlapping timestamps across the two machines
                # must never be used to claim a global degree of concurrency.
                start = 10 if slot == 4 else 1
                events.append(dict(kind="turn", task=task, start=start, first=start + slot,
                                   end=start + 6))
            result = dict(ok=True, status="done", rounds=rows)
            (dest / "events.jsonl").write_text("\n".join(map(json.dumps, events)), encoding="utf8")
            (dest / "result.json").write_text(json.dumps(result), encoding="utf8")

        def poll(self):
            return 0

        def wait(self, timeout):
            assert (out / "go.json").exists() and (out / "go-2.json").exists()
            return 0

    for i in range(1, 5):
        (tmp_path / f"{i}.wav").touch()
    monkeypatch.setattr(concurrent.subprocess, "Popen", Worker)
    monkeypatch.setattr(sys, "argv", [
        "bench.concurrent", "--exe", str(packages[0]),
        *(["--mixed"] if mixed else ["--second-exe", str(packages[1])]),
        "--clients", "4", "--rounds", "2", "--out", str(out), "--audio", str(tmp_path)])
    assert concurrent.main() == 0
    expected = [packages[0]] * 4 if mixed else packages * 2
    assert launches == [(p, p.parent) for p in expected]
    raw = (out / "summary.json").read_text("utf8")
    assert all(p.parent.name not in raw for p in packages)
    report = json.loads(raw)
    assert report["correct"] == report["expected"] == report["matched"] == 8
    if mixed:
        assert report["mode"] == "mixed" and "timing" not in report
        for group, median in [("wav", 402), ("text", 403)]:
            stats = report["by_mode"][group]
            assert stats["clients"] == 2 and stats["correct"] == 4
            assert stats["timing"]["first_action_ms"]["median"] == median
        return
    assert report["slot_instances"] == {"1": 1, "2": 2, "3": 1, "4": 2}
    assert "max_overlapping_turns" not in report
    assert report["instances"]["1"]["max_overlapping_turns"] == [2, 2]
    assert report["instances"]["2"]["max_overlapping_turns"] == [1, 1]
    assert report["instances"]["1"]["first_token_ms"]["median"] == 2
    assert report["instances"]["2"]["first_token_ms"]["median"] == 3
    assert report["first_token_ms"] == {"n": 8, "median": 2.5, "p95": 4}


@pytest.mark.parametrize("count,folder", [(1, "other"), (4, "base")])
def test_split_requires_two_packages_and_two_clients(tmp_path, count, folder):
    with pytest.raises(ValueError, match="separate package folders"):
        concurrent.run(tmp_path / "base" / "Skydive.exe", tmp_path / "trial",
                       count, 1, None, None, 30, tmp_path / folder / "Skydive.exe")
    assert not (tmp_path / "trial").exists()
