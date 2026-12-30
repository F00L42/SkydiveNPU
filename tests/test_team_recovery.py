import json

import pytest

from bench.team_recovery import events, health, map_sessions, target
from deploy.diagnose import session_key


def test_target_requires_both_groups_and_no_release():
    entered = [dict(kind="model_enter", session=i) for i in (5, 8, 3, 2, 4, 6, 1, 7)]
    granted = [dict(kind="model_acquire", session=i) for i in (5, 8, 3, 2)]
    rows = entered + granted
    assert target(rows[:-1], "queued") is None
    assert target(rows, "active") == 2
    assert target(rows, "queued") == 7
    rows.append(dict(kind="model_release", session=5))
    assert target(rows, "active") is None


def test_session_mapping_is_by_trace_and_requires_unique_owners(tmp_path):
    ids = ["live"+format(i, "032x") for i in range(8)]
    paths = []
    for i, k in enumerate(ids, 1):
        p = tmp_path/str(i)/"events.jsonl"
        p.parent.mkdir()
        paths.append(p)
        assert map_sessions(tmp_path, ids) is None
        p.write_bytes((json.dumps(dict(kind="admission", trace=session_key(k)))+"\n{").encode())
        assert len(events(p)) == 1
    assert map_sessions(tmp_path, list(reversed(ids))) == dict(zip(ids, range(8)))
    paths[-1].write_bytes(paths[0].read_bytes())
    with pytest.raises(RuntimeError, match="Ambiguous"):
        map_sessions(tmp_path, ids)


def test_all_healthy_peers_must_finish():
    sample = dict(ok=False, correct=7, duplicate=0, wrong=0, exit_codes=[0]*7+[1])
    health(sample, 7)
    with pytest.raises(RuntimeError):
        health(sample, 4)
    for key, bad in (("ok", True), ("correct", 6), ("duplicate", 1), ("wrong", 1),
                     ("exit_codes", [0]*6+[1]*2)):
        with pytest.raises(RuntimeError):
            health(dict(sample, **{key:bad}), 7)


@pytest.mark.parametrize("field,bad", [("notices", 0), ("notices", 2), ("after_action", 1),
                                       ("after_did", 1), ("after_acquire", 1), ("peers_ok", 6)])
def test_disconnected_client_does_no_more_work(field, bad):
    from bench.team_recovery import immediate_cleanup

    sample = dict(notices=1, after_acquire=0, after_action=0, after_did=0, peers_ok=7)
    cases = [dict(sample, status="active", released_ms=14),
             dict(sample, status="queued", cancelled=1),
             dict(sample, status="revoked")]
    assert immediate_cleanup(cases)
    assert not immediate_cleanup(cases[:-1])
    assert not immediate_cleanup([dict(cases[0], released_ms=None), *cases[1:]])
    assert not immediate_cleanup([cases[0], dict(cases[1], cancelled=0), cases[2]])
    for row in cases:
        before = row[field]
        row[field] = bad
        assert not immediate_cleanup(cases)
        row[field] = before
