"""Recompute published timing and acceptance checks using only redacted fixtures."""
import json
from pathlib import Path

import pytest

from bench.aim import summary as aim_summary
from bench.report import rows, summary
from bench.windows.judge import fingerprint
from bench.windows import summarize
from server.asr.score import score

EVIDENCE = Path(__file__).resolve().parents[1] / "docs" / "evidence"


def read(name):
    return json.loads((EVIDENCE / name).read_text("utf-8-sig"))


def test_frozen_windows_fixtures_still_match():
    assert fingerprint() == read("windows-20-v1.json")["fixtures"]
    for run, passed in (("graph", 14), ("mtp", 12), ("eager", 12)):
        result = summarize(rows(EVIDENCE / f"windows-{run}.jsonl"))
        assert result["attempted"] == 20 and result["passed"] == passed
        assert not result["meets_17_of_20"]


@pytest.mark.parametrize("run", ["graph", "mtp"])
def test_aim_evidence_keeps_failed_rounds_and_warmup(run):
    raw = rows(EVIDENCE / f"aim-{run}-rounds.jsonl")
    summary = aim_summary(raw)
    assert summary == read(f"aim-{run}.json")
    assert len(raw) == 6 and not summary["meets_client_conditions"]
    assert summary["intervals"] == (150 if run == "graph" else 127)


def test_nearest_rank_and_receipt():
    assert summary(range(1, 21))["p95"] == 19
    sample = rows(EVIDENCE / "receipt.jsonl")
    assert sample[0]["key"] and sample[0]["acted"] == 0
    did = next(e for e in sample if e["kind"] == "did")
    assert sample[-1]["acted"] == did["action"] == 1
    assert sample[-1]["changed"] and did["at"] <= sample[-1]["at"]
    assert {e["session"] for e in sample} == {read("graph.json")["server"]}


def test_aim_timeout_was_distinct_actions_not_duplicate_delivery():
    rounds = rows(EVIDENCE / "aim-mtp-rounds.jsonl")
    failed, = [r for r in rounds if r["status"] == "target_timeout"]
    assert failed["round"] == 3
    retries = [c for c in failed["clicks"] if c["target"] == 8]
    assert {(c["x"], c["y"]) for c in retries} == {(764, 348)}
    assert len({c["action"] for c in retries}) == len({c["frame"] for c in retries}) == len(retries) == 7


@pytest.mark.parametrize("name,passed", [
    ("mtp-probes", True), ("graph-probes", True),
    ("prefill-graph", False), ("prefill-graph-mtp", False),
])
def test_visual_readiness_reports_failed_graph_variants(name, passed):
    sample = rows(EVIDENCE / f"{name}.jsonl")
    probes = [e for e in sample if e["kind"] in {"probe", "history_probe"}]
    assert [(e["size"], e["right"]) for e in probes] == [
        ("448x448", False), ("448x448", True),
        ("1280x736", False), ("1280x736", True), ("1280x736", False),
    ]
    assert probes[-1]["kind"] == "history_probe"
    assert all(p["passed"] is passed for p in probes)


@pytest.mark.parametrize("prefix", ["synthetic", "synthetic-90"])
def test_synthetic_scores_match_corpus_without_mic_claims(prefix):
    cases = rows(EVIDENCE / f"{prefix}-scores.jsonl")
    answers = [dict(id=c["id"], transcript=c["transcript"], source="synthetic",
                    intent=c["actual_intent"], slot=c["actual_slot"]) for c in cases]
    _, result = score(answers)
    assert result == read(f"{prefix}.json")
    assert result["voice_stop"]["measured"] == 0


def test_long_mtp_recomputes_click_intervals_and_preserves_failed_last_round():
    from bench.endurance import summary as endurance_summary

    plan = read("long-mtp-plan.json")
    rounds = rows(EVIDENCE / "long-mtp-rounds.jsonl")
    result = endurance_summary(rounds, plan, rounds[-1]["status"])
    assert result == read("long-mtp.json")
    assert (plan["minutes"], plan["steps"], plan["round_size"]) == (30, 500, 30)
    assert rounds[0]["status"] == "injected_disconnect" and result["recovery_checked"]
    assert len({r["session"] for r in rounds}) == len(rounds) == 8

    # Rebuild timing from the window clock. A miss costs time on the same
    # target, but neither advances the anchor nor creates another sample.
    intervals, actions = [], set()
    for r in rounds:
        anchor, target, first = r["start"], 1, True
        for c in r["clicks"]:
            assert (c["session"], c["round"], c["target"]) == (r["session"], r["round"], target)
            assert c["first"] is first and 0 < c["action"] <= r["acked"]
            actions.add((c["session"], c["action"]))
            assert c["interval_ms"] == c["at"] - anchor > 0
            first = c["hit"]
            if first:
                intervals.append(c["at"] - anchor)
                target += 1
                anchor = c["at"]
        assert target - 1 == (28 if r is rounds[-1] else plan["round_size"])
    timing = summary(intervals)
    assert timing["mean"] == round(result["mean_ms"], 3)
    assert timing["p95"] == round(result["p95_ms"], 3)
    assert result["duration_s"] == round((anchor - rounds[0]["start"]) / 1000, 3) < 1800
    assert len(actions) == result["steps"] == 242
    assert len(intervals) == result["hits"] == 238 < plan["steps"]
    assert (result["misses"], result["first_hits"]) == (4, 234)
    assert result["duplicate_packets"] > 0 and result["duplicate_inputs"] == 0
    assert result["status"] == "words" and result["explicit_stop"]
    assert not result["silent_mic"] and not result["requested_run_complete"]
    assert not result["endurance_thresholds"]
