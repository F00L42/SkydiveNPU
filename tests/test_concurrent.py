import json

from bench.concurrent import distribution, overlap, summary


def row(slot, *, ok=True):
    return dict(slot=slot, ok=ok, status="done", start_at=100. + slot / 100.,
                first_action_ms=300 + slot, first_action_from_start_ms=1200 + slot,
                asr_match=ok, heard_count=1, clicks=1, wrong=0, stopped=False,
                heard_ms=200, done_ms=750)


def test_latency_nearest_rank_p95_and_no_timed_actions():
    assert distribution([None]) is None
    assert distribution([None, *range(1, 21)]) == {"n": 20, "median": 10.5, "p95": 19}


def test_failure_and_unreported_round_remain_in_denominator():
    reports = [dict(rounds=[row(1), row(1)]), dict(rounds=[dict(row(2, ok=False), clicks=2, wrong=1)])]
    result = summary(reports, 2, 2, None)
    assert (result["expected"], result["complete"], result["correct"]) == (4, 3, 2)
    assert result["wrong"] == result["duplicate"] == 1
    assert (result["transcripts"], result["matched"]) == (3, 2)
    assert result["max_start_skew_ms"] == 10
    assert result["timing"]["first_action_ms"]["n"] == 2


def test_only_designated_slot_can_be_excluded_for_stop():
    reports = [dict(rounds=[dict(row(1), stopped=True, first_action_ms=None)]),
               dict(rounds=[row(2)])]
    result = summary(reports, 2, 1, 400)
    assert result["expected"] == result["correct"] == result["stopped"] == 1
    assert result["timing"]["first_action_ms"]["median"] == 302


def test_overlap_uses_common_server_clock_and_excludes_subsequent_turns(tmp_path):
    for i in range(1, 4):
        root = tmp_path / str(i)
        root.mkdir()
        events = [dict(kind="turn", task=1, start=i, first=i + 1, end=i + 2),
                  dict(kind="turn", task=1, start=6, first=10, end=14)]
        (root / "events.jsonl").write_text("\n".join(map(json.dumps, events)))
    result = overlap(tmp_path)
    assert result["max_overlapping_turns"] == [2]
    assert result["first_token_ms"] == {"n": 3, "median": 1, "p95": 1}
