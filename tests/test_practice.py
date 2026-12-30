import json
from pathlib import Path
import subprocess
import sys

import pytest

from deploy import practice

SCRIPT = Path(practice.__file__).resolve()


def trial(mode, codes, passed=True):
    return dict(mode=mode, overflow=False, scripted=False, passed=passed,
                duration_ms=len(codes)*10, events=[[i * 10, code] for i, code in enumerate(codes)])


def complete():
    return dict(schema=practice.SCHEMA, trials=[
        trial("select", ["a", "blur", "b", "number.ok", "final.ok"]),
        trial("pointer", ["single", "double.click", "double.click", "double", "drag", "land"]),
        trial("text", ["edit", "ime", "edit", "save.ok", "final.ok"]),
        trial("aim", ["hit"] * 30),
    ])


def test_independent_replay_and_nearest_rank():
    data = complete()
    aim = data["trials"][-1]
    aim["events"][-2][0] += 2
    aim["events"][-1][0] += 5
    result = practice.summarize(data)
    assert not result["operator_verified"] and not result["scripted"]["attempts"]
    rows = result["unmarked"]
    assert rows["all_modes_all_passed"] and rows["passed"] == rows["attempts"] == 4
    assert rows["trials"][0]["blurs"] == 1
    assert rows["trials"][-1]["hit_gap_p95_ms"] == 12
    assert rows["trials"][-1]["first_hits"] == 30


def test_no_filtering_retries_and_missing_targets():
    data = complete()
    data["trials"].extend([
        trial("pointer", [], False),
        trial("text", ["edit", "save.ok", "edit", "final.ok"], False),
        trial("select", ["b", "a", "b", "number.ok", "final.ok"], False),
        trial("aim", ["miss", "miss", "hit", "hit", "miss"], False),
        trial("aim", ["hit"] * 30 + ["extra"], False),
    ])
    data["trials"][3]["scripted"] = True
    result = practice.summarize(data)
    assert result["scripted"]["passed"] == 1
    rows = result["unmarked"]
    assert rows["passed"] == 3 and rows["attempts"] == 8 and not rows["all_modes_all_passed"]
    aim = rows["trials"][-2]
    assert (aim["targets"], aim["first_hits"], aim["hits"], aim["misses"]) == (30, 1, 2, 3)
    assert aim["index"] == 8 and rows["trials"][-1]["extra"] == 1


@pytest.mark.parametrize("change", [
    lambda t: t.update(raw="never collect"),
    lambda t: t.update(mode=[]),
    lambda t: t.update(scripted=1),
    lambda t: t.update(duration_ms=0),
    lambda t: t.update(overflow=True),
    lambda t: t.update(passed=False),
    lambda t: t.update(events=[[0, "save.ok"]]),
    lambda t: t["events"].append([50, "blur"]),
    lambda t: t["events"].pop(),
    lambda t: t["events"].__setitem__(2, [0, "b"]),
    lambda t: t["events"].__setitem__(0, [True, "a"]),
    lambda t: t["events"].insert(0, [0, "a"]),
    lambda t: t["events"].insert(0, [0, {"key": "blur"}]),
    lambda t: t["events"].insert(0, [0, "blur", 3]),
    lambda t: t["events"].extend([[50, "blur"]] * practice.MAX_EVENTS),
])
def test_no_malformed_fields_or_false_positive(change):
    data = complete()
    change(data["trials"][0])
    with pytest.raises(ValueError, match="trial 1"):
        practice.summarize(data)


@pytest.mark.parametrize("steps", [["extra"], ["hit"] * 31, ["hit"] * 30 + ["miss"]])
def test_impossible_targets(steps):
    with pytest.raises(ValueError):
        practice.replay(trial("aim", steps, False))


def test_overflow_fails_closed():
    t = trial("pointer", ["single", "double.click", "double.click", "double", "drag", "land"] +
              ["blur"] * (practice.MAX_EVENTS - 6), False)
    t["overflow"] = True
    assert practice.replay(t)["overflow"]
    t["passed"] = True
    with pytest.raises(ValueError):
        practice.replay(t)


def test_reject_empty_or_duplicate_keys(tmp_path):
    with pytest.raises(ValueError):
        practice.summarize(dict(schema=practice.SCHEMA, trials=[]))
    path = tmp_path / "bad.json"
    path.write_text('{"schema":"a","schema":"a"}')
    with pytest.raises(ValueError):
        practice.read(path)


def test_portable_cli_and_no_echo(tmp_path):
    path = tmp_path / "check.json"
    data = complete()

    def run(*flags):
        path.write_text(json.dumps(data), encoding="utf-8-sig")
        return subprocess.run([sys.executable, "-I", "-S", str(SCRIPT), str(path), *flags],
                              capture_output=True, timeout=10)

    ok = run("--require-complete")
    assert ok.returncode == 0 and json.loads(ok.stdout)["unmarked"]["attempts"] == 4
    data["trials"].pop()
    assert run().returncode == 0 and run("--require-complete").returncode == 1
    data = complete()
    data["trials"][0]["scripted"] = True
    assert run("--require-complete").returncode == 1
    data["raw"] = "do-not-echo"
    result = run()
    assert result.returncode == 2 and b"do-not-echo" not in result.stdout + result.stderr
