"""Only synthetic events. No Windows installation or user log needed."""
import json

import pytest

from bench import turn_trace as timeline
from deploy.diagnose import session_key


def write(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


@pytest.fixture
def pair(tmp_path):
    events = []
    for slot in range(1, 9):
        session = "live" + f"{slot:032x}"
        trace = session_key(session)
        client = [dict(kind="admission", trace=trace)]
        answers, server = [], []
        for n in range(12):
            audio = (False, True, slot % 2 == 1, slot % 2 == 0)[n % 4]
            answers.append(dict(mode="wav" if audio else "text", slot=slot, ok=True,
                                first_action_ms=155, done_ms=255, heard_ms=30 if audio else None,
                                hits=1, clicks=1, other="never publish this"))
            t = 90_000_000 + 10_000 * n + slot * 300
            server.append(dict(kind="heard" if audio else "say", at=t))
            for j in range(2):
                seq = n * 16 + (slot - 1) * 2 + j + 1
                act = 2*n + j + 1
                frame = 4*act
                server.extend([dict(kind="frame", frame=frame, acted=act-1, at=t),
                               dict(kind="model_enter", seq=seq, at=t+10),
                               dict(kind="model_acquire", seq=seq, at=t+20, wait_ms=10, frame=frame),
                               dict(kind="action", action=act, frame=frame, at=t+63),
                               dict(kind="model_release", seq=seq, at=t+64, hold_ms=44),
                               dict(kind="did", action=act, at=t+70)])
                t += 100
                client.extend([dict(kind="frame", n=frame, acted=act-1),
                               dict(kind="step", name="done" if j else "click", did=True,
                                    real=j == 0, act=act, frame=frame)])
        events.extend(dict(r, session=session, raw="private extra") for r in server)
        directory = tmp_path / str(slot)
        directory.mkdir()
        write(directory / "events.jsonl", client)
        (directory / "result.json").write_text(json.dumps({"rounds": answers}), encoding="utf8")
    path = tmp_path / "backend.jsonl"
    write(path, events)
    return path, tmp_path


def test_timeline_has_all_samples_and_no_original_values(pair):
    data = timeline.collect(*pair)
    assert len(data) == 12 and all(len(g) == 8 for g in data)
    output = json.dumps(data)
    for word in ("session", "trace", "private", "extra", "publish", "9000000", "raw"):
        assert word not in output
    assert data[0][0]["at"] == 0 and data[2][7]["at"] == 2100
    assert data[2][0]["mode"] == "wav" and data[2][1]["mode"] == "text"
    assert data[0][0]["turns"][1] == dict(seq=2, act=2, frame=8, enter=110, start=120,
                                         action=163, release=164, did=170, wait_ms=10, hold_ms=44)
    metric = lambda n, k: {"n": n, "median": k, "p95": k}
    text = dict(first_action_ms=metric(48, 155), done_ms=metric(48, 255))
    trial = dict(clients=8, rounds=12, modes=dict(text=text, wav=dict(text, heard_ms=metric(48, 30))),
                 server=dict(max_model_wait_ms=10, model_wait_ms=metric(192, 10),
                             simulated_hold_ms=metric(192, 44)))
    timeline.compare(data, trial)
    trial["server"]["model_wait_ms"]["n"] -= 1
    with pytest.raises(ValueError):
        timeline.compare(data, trial)


@pytest.mark.parametrize("delta", [dict(raw="remove me"), dict(wait_ms=True), dict(enter=-1),
                                   dict(frame=4), dict(seq=1), dict(act=1), dict(release=200),
                                   dict(start=float("nan"))])
def test_reject_unexpected_data_or_broken_order(pair, delta):
    data = timeline.collect(*pair)
    data[0][0]["turns"][1].update(delta)
    with pytest.raises(ValueError):
        timeline.validate(data)


@pytest.mark.parametrize("event,fields", [
    ("admission", dict(trace="unknown")), ("frame", dict(acted=1)),
    ("step", dict(act=2)), ("step", dict(frame=999)), ("step", dict(did=False)),
])
def test_refuse_mismatched_client_log(pair, event, fields):
    path = pair[1] / "1/events.jsonl"
    rows = list(timeline.events(path))
    next(r for r in rows if r["kind"] == event).update(fields)
    write(path, rows)
    with pytest.raises(ValueError):
        timeline.collect(*pair)
