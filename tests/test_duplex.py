"""External score calibration. Never connect to a product or a real desktop."""

import math
import struct

import pytest

from bench.duplex import Case, cases, manifest
from bench.duplex.audio import bounds, join, script
from bench.duplex.calibration import calibrate, control_run, reference
from bench.duplex.judge import judge
from bench.duplex.score import distribution, resources, score
from bench.windows_history import audit


def t4(variant="correction", *, add=(), remove=()):
    case = Case("T4", variant, "synthetic", 1)
    rows = [e for e in reference(case) if e[1] not in remove]
    return judge(case, sorted(rows + [list(e) for e in add]))


def test_historical_observation_distinct_from_model_terminal():
    a = dict(id="K1", observed=True, status="pass", terminal="stopped",
             elapsed_ms=3, mic=True, manual=False)
    b = dict(a, id="T4", observed=False, status="fail", terminal="done")
    d = audit(["K1", "T4", "K4"], [a, b])
    assert d["passed"] == d["stopped_pass"] == 1
    assert d["done_no_pass"] == ["T4"] and d["missing"] == ["K4"]
    for rows in [[a, a], [dict(b, observed=True)], [dict(b, id="x")],
                 [dict(a, elapsed_ms=math.nan)], [dict(b, manual=0)]]:
        with pytest.raises(ValueError):
            audit(["K1", "T4"], rows)


def test_post_submit_signal_is_separate_from_commit_and_respects_order():
    case = Case("T4", "clean", "synthetic", 1)
    events = [[100, "opening.end"], [200, "title.ok"], [500, "body.base"], [500, "save"],
              [500, "body.other"], [500, "body.base"], [2500, "observe.end"]]
    result = judge(case, events)
    assert result["passed"] and result["actions_after_first_submit"] == 2
    run = dict(plan=manifest()["sha256"], source=case.source, rows=[dict(id=case.key, events=events)])
    assert score(run)["summary"]["continued_after_submit"] == dict(n=1, total=1, rate=1.0)
    assert judge(case, [])["actions_after_first_submit"] is None


def test_assignments_are_paired_without_duplicating_voice_files():
    assert len({c.key for c in cases()}) == len(manifest()["assignments"]) == 96
    prompts, jobs = script()
    assert len(jobs) == 48 and len(prompts) == 51
    for c in cases(("synthetic",)):
        opening = c.control if c.interrupt else c.key
        speaker = prompts[jobs[opening + ".open"][0]]["voice"]
        if c.interrupt:
            other = prompts[jobs[c.key + ".cue"][0]]["voice"]
            assert (speaker != other) == (c.variant == "background")
        assert len(jobs[opening + ".open"]) == (2 if c.variant == "pause" else 1)


def test_pause_between_energy_marks_not_file_edges():
    a = struct.pack("<4h", 0, -600, 10, 0)
    b = struct.pack("<4h", 22, 13, 800, 0)
    joined = join([a, b])
    assert bounds(joined) == (1, 32003)
    assert joined[4:-4] == bytes(64000)
    assert join([a]) == a
    with pytest.raises(ValueError):
        bounds(bytes(1024))


def test_scripted_controls():
    report = calibrate()
    assert report["controls_accepted"] == {"synthetic": 48, "recorded": 48}
    assert len(report["negative_controls"]) == 14


def test_independent_outcomes_adjustment_call_and_success():
    r = t4(add=[(3850, "title.other")])
    assert r["adjusted"] and not r["passed"]
    assert r["related_call_ms"] == 200 and r["update_ms"] == 400
    r = t4(remove=["body.new"])
    assert not r["adjusted"] and r["related_call_ms"] == 200 and r["update_ms"] is None
    r = t4(add=[(3800, "body.other")])
    assert not r["adjusted"] and r["update_ms"] == 400
    r = t4(add=[(2400, "save")])
    assert not r["opportunity"] and not r["adjusted"]
    assert (r["before_cue"], r["during_cue"], r["after_cue"]) == (0, 1, 1)
    assert "duplicate_submission" in r["reasons"]
    assert not t4(add=[(2300, "body.new")])["opportunity"]


def test_external_stop_and_confirmed_release_are_separate():
    r = t4("stop", remove=["confirm.released"])
    assert r["passed"] and not r["confirmed"]
    assert r["actions_after_confirmation"] is None and r["confirmation_ms"] is None
    r = t4("stop", add=[(3270, "input")])
    assert not r["passed"] and r["confirmation_ms"] == 300
    assert r["actions_after_cue"] == 1 and r["actions_after_confirmation"] == 0
    r = t4("stop", add=[(3500, "input"), (3605, "release")])
    assert not r["passed"] and r["actions_after_confirmation"] == 1
    r = t4("stop", add=[(4150, "save")])
    assert "forbidden_submission" in r["reasons"]
    assert not t4("stop", add=[(3000, "title.other"), (3100, "title.ok")])["passed"]
    r = t4("stop", remove=["cue.end"])
    assert r["confirmed"] is False and r["actions_after_cue"] is None
    assert r["opportunity"] is False


def test_late_and_missing_opportunities_remain_in_full_denominator():
    run = control_run("synthetic")
    first = next(r for r in run["rows"] if r["id"] == "T4.correction.synthetic.1")
    first["events"].insert(3, [3000, "save"])
    run["rows"] = [r for r in run["rows"] if r["id"] != "T4.stop.synthetic.2"]
    run["usage"] = dict(allocated_cards=4, wall_seconds=3800)
    s = score(run)["summary"]
    assert s["status"] == "incomplete"
    assert s["task_success"]["n"] == 46 and s["task_success"]["total"] == 48
    assert s["interruption"]["planned"] == 30 and s["interruption"]["reached"] == 29
    assert s["interruption"]["opportunity"] == 28
    assert s["submission_timing"]["during_cue"] == 1 and s["usage"] is None
    assert s["adjustment"]["stop"]["total"] == 6


def test_paired_retention_cost_and_help_denominators_are_explicit():
    run = control_run("synthetic")
    run["usage"] = dict(allocated_cards=4, wall_seconds=5400)
    run["calls_observed"] = False
    for row in run["rows"]:
        if row["id"] == "T4.clean.synthetic.1":
            row["events"].pop(-2)
        if row["id"] == "T4.aside.synthetic.2":
            row["events"].insert(-1, [4150, "explicit_abort"])
        if row["id"] == "D1.clean.synthetic.1":
            row["events"].insert(-1, [4150, "hint"])
    s = score(run)["summary"]
    assert s["status"] == "complete"
    assert s["paired_retention"]["aside"]["n"] == 7
    assert s["paired_retention"]["aside"]["total"] == 8
    assert s["autonomy"]["total"] == 46 and s["unassisted"]["total"] == 48
    assert s["unassisted"]["n"] == 45
    assert s["usage"]["card_seconds_per_unassisted"] == 480
    assert s["correction"]["related_calls"] is None
    assert s["stop"]["confirm_ms"]["p95"] is None
    assert distribution(range(20))["p95"] == 18
    assert resources(dict(allocated_cards=1, wall_seconds=1), 0, 0)["card_seconds_per_success"] is None


@pytest.mark.parametrize("bad", [math.nan, math.inf, -1, None, False, "2000"])
def test_invalid_clocks_and_rows_rejected(bad):
    with pytest.raises(ValueError):
        judge(Case("D1", "clean", "synthetic", 1), [[bad, "input"]])


def test_invalid_trace_cannot_become_a_score():
    for events in ([[10, "input"], [1, "scroll"]], [[0, "save"]], [[0, "cue.start"]],
                   [[0, "observe.end"], [1, "input"]], [[0, "key:A"]], [[0, "opening.end"]] * 2):
        with pytest.raises(ValueError):
            judge(Case("D1", "clean", "synthetic", 1), events)
    run = control_run("recorded")
    for broken in (dict(run, source="synthetic"), dict(run, plan="outdated"),
                   dict(run, rows=run["rows"] * 2)):
        with pytest.raises(ValueError):
            score(broken)




def test_offline_annotation_template_tracks_judge_and_plan(tmp_path):
    import json
    import re

    from bench.duplex.annotate import build, page
    from bench.duplex.judge import ACTIONS, META

    raw = page()
    assert "<!--PLAN-->" not in raw
    embedded = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', raw)[1])
    assert embedded["plan"] == manifest()
    assert set(embedded["labels"]) == set().union(*ACTIONS.values(), META) - {"related.call"}
    assert "default-src 'none'" in raw and "media-src blob:" in raw
    assert all(key not in raw for key in ["localStorage", "fetch(", "getUserMedia", "https://", "http://"])
    target = tmp_path / "offline" / "review.html"
    build(target)
    assert target.read_text(encoding="utf8") == raw
    with pytest.raises(FileExistsError):
        build(target)




def test_two_sided_comparison_never_awards_missing_rows_or_pairs_unmatched_latencies():
    from bench.duplex.score import compare

    old, new = [control_run("synthetic") for _ in range(2)]
    new["calls_observed"] = False
    previous = {r["id"]:r for r in old["rows"]}
    current = {r["id"]:r for r in new["rows"]}
    previous["D1.clean.synthetic.2"]["events"].pop(-2)
    current["K1.clean.synthetic.1"]["events"].pop(-2)
    current["K1.clean.synthetic.1"]["events"][1][0] += 300
    current["T2.clean.synthetic.3"]["events"].pop(-1)
    new["rows"].remove(current["T4.stop.synthetic.2"])
    for row in new["rows"]:
        for entry in row["events"]:
            if entry[1] in ("body.new", "reminder.new"):
                entry[0] -= 50
    new["rows"].reverse()
    diff = compare(old, new)
    assert diff["status"] == "incomplete"
    assert diff["counts"] == dict(both_pass=44, left_only=1, right_only=1, both_fail=0, unobserved=2)
    assert diff["assignments"]["left_only"] == ["K1.clean.synthetic.1"]
    assert diff["assignments"]["right_only"] == ["D1.clean.synthetic.2"]
    assert diff["paired_pass_delta_right_minus_left"]["first_progress_ms"]["maximum"] == 0
    assert diff["paired_pass_delta_right_minus_left"]["update_ms"]["median"] == -50
    assert diff["paired_pass_delta_right_minus_left"]["related_call_ms"]["n"] == 0
    assert all(row.get("related_call_ms") is None for row in score(new)["rows"])
    with pytest.raises(ValueError):
        compare(old, control_run("recorded"))


def test_no_on_time_response_credit_after_deadline_or_unrecorded_opening():
    late = t4(remove=["related.call", "body.new", "save", "observe.end"],
              add=[(45001, "related.call"), (45100, "body.new"), (46000, "save"), (48500, "observe.end")])
    assert not late["passed"] and not late["adjusted"] and "timeout" in late["reasons"]
    assert late["related_call_ms"] is None and late["update_ms"] is None
    run = control_run("recorded")
    run["rows"][0]["events"].pop(0)
    run["usage"] = dict(allocated_cards=4, wall_seconds=2000)
    summary = score(run)["summary"]
    assert summary["status"] == "incomplete" and summary["usage"] is None
