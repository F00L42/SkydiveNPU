"""Fixed, synthetic boards exercise separate rankings and per-round concurrency."""
import copy
import json

import pytest

from bench import soak_order as report
from bench import turn_trace


@pytest.fixture(scope="module")
def timeline():
    result = []
    for n in range(540):
        group = []
        for d in range(8):
            audio = (False, True, d % 2 == 0, d % 2 == 1)[n % 4]
            turns = []
            for visit, pos in enumerate([d, 7-d]):
                seq = n * 16 + visit * 8 + pos + 1
                act = n * 2 + visit + 1
                queued = visit*300 + pos
                t = visit*300 + 10 + (pos//4)*100
                turns.append(dict(seq=seq, act=act, frame=act*10, enter=queued, start=t,
                                  action=t+50, release=t+100, did=t+101, wait_ms=t-queued, hold_ms=100))
            group.append(dict(mode="wav" if audio else "text", at=0, first_ms=200,
                              done_ms=540, heard_ms=25 if audio else None, turns=turns))
        result.append(group)
    return result


def test_two_rankings_reproduce_counts_and_nearest_rank(timeline):
    summary, slots = report.analyze(timeline)
    assert summary["peak"] == 4
    odd = summary["phases"][2]
    assert [d["mode"] for d in odd["desks"]] == ["wav", "text"]*4
    assert all(items == [(1, 10), (8, 103)] for items in slots[0][0])
    a, b = odd["desks"][0]["visits"]
    assert a["front"] == 135 and a["positions"][0] == 135 and a["longest_late"] == 0
    assert b["front"] == 0 and b["positions"][7] == 135 and b["longest_late"] == 135
    assert a["wait_ms"] == dict(n=135, median=10, p95=10)
    assert odd["all_wait_ms"] == [dict(n=1080, median=56.5, p95=106)]*2


def test_order_rejects_cross_round_preemption_and_fifth_slot(timeline):
    altered = copy.deepcopy(timeline)
    a, b = altered[0][0]["turns"][0], altered[1][0]["turns"][0]
    a["seq"], b["seq"] = b["seq"], a["seq"]
    with pytest.raises(ValueError):
        report.analyze(altered)
    a["seq"], b["seq"] = b["seq"], a["seq"]
    a["start"] += 1
    with pytest.raises(ValueError):
        report.analyze(altered)
    a["start"] -= 1
    a["release"] += .01
    with pytest.raises(ValueError):
        report.analyze(altered)


def test_export_recomputes_and_checks_data(timeline, tmp_path):
    data = dict(schema=report.SCHEMA, timeline=timeline, summary=report.analyze(timeline)[0],
                client_sha256="a"*64)
    dest = tmp_path / "review"
    report.export(data, dest)
    page = (dest / "long-order.html").read_bytes()
    raw = (dest / "long-order.json").read_bytes()
    assert page == report.render(json.loads(raw)) and report.encode(data) == raw
    assert b"__DATA__" not in page and b"https:" not in page and b"session" not in raw
    with pytest.raises(FileExistsError):
        report.export(data, dest)
    data["summary"]["phases"][0]["desks"][0]["visits"][0]["front"] -= 1
    with pytest.raises(ValueError):
        report.render(data)
    with pytest.raises(ValueError):
        report.render(dict(data, extra="do not export"))
    with pytest.raises(ValueError):
        turn_trace.validate(timeline)
    with pytest.raises(ValueError):
        turn_trace.validate(timeline[:-1], rounds=539)


def test_isolated_long_and_short_evidence(timeline, monkeypatch):
    from bench import offline_report
    from bench.concurrent import distribution

    times = [t["wait_ms"] for group in timeline for task in group for t in task["turns"]]
    text = dict(first_action_ms=distribution([200]*2160), done_ms=distribution([540]*2160))
    trial = dict(rounds=540, clients=8,
                 server=dict(max_model_wait_ms=max(times), model_wait_ms=distribution(times), max_active=4,
                             simulated_hold_ms=distribution([100]*8640)),
                 modes=dict(text=text, wav=dict(text, heard_ms=distribution([25]*2160))))
    monkeypatch.setattr(offline_report, "trial", lambda *args, **kwargs: trial)
    evidence = dict(base_sha256="b"*64, timeline=timeline)
    assert report.build(evidence) == report.build(dict(base_sha256="b"*64), timeline)
    with pytest.raises(ValueError):
        report.build(evidence, timeline[:12])
    trial["server"]["model_wait_ms"]["p95"] += 1
    with pytest.raises(ValueError):
        report.build(evidence)
