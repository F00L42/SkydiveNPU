"""Check pooled samples and paired differences separately."""
import pytest

from bench import log_pairs as lab


def sample(ms):
    rows = []
    for n in lab.LENGTHS:
        for reading in (False, True):
            rows.append(dict(length=n, reading=reading, start=91, end=91 if reading else 123,
                             bottom_visible=0 if reading else 32, ms=[ms]*32,
                             mean_ms=ms, p95_ms=ms))
    return dict(tk="8.6", repeat=32, same_foreground=True, results=rows, reading_trials=4,
                reading_retained=4)


def pairs():
    return [[dict(side="old", data=sample(10)), dict(side="new", data=sample(6))],
            [dict(side="new", data=sample(11)), dict(side="old", data=sample(8))]]


def test_pooled_p95_is_not_mean_or_median_pair_difference():
    result = lab.summarize(pairs())
    assert len(result) == 8
    r = result["250-follow"]
    assert r["old"]["p95"] == 10 and r["new"]["p95"] == 11
    assert r["new"]["p50"] == 8.5 and r["new"]["n"] == 64
    assert r["median_delta_p95_ms"] == -.5 and r["slower"] == r["faster"] == 1
    assert result["1500-review"]["new"]["retained"] == 2
    assert r["new"]["bottom"] == 64


@pytest.mark.parametrize("fault", [
    lambda p: p.pop(), lambda p: p[1].reverse(),
    lambda p: p[0][1]["data"].update(same_foreground=False),
    lambda p: p[0][1]["data"].update(reading_retained=0),
    lambda p: p[0][1]["data"].update(tk="9.0"),
    lambda p: p[0][1]["data"]["results"].pop(),
    lambda p: p[0][1]["data"]["results"][0].update(p95_ms=1),
    lambda p: p[0][1]["data"]["results"][0].update(length=4096),
    lambda p: p[0][1]["data"]["results"][0].update(ms=[float("nan")]*32),
    lambda p: p[0][1]["data"]["results"][0].update(bottom_visible=33),
])
def test_unbalanced_or_incomplete_measurement_is_rejected(fault):
    reports = pairs()
    fault(reports)
    with pytest.raises(ValueError):
        lab.summarize(reports)
