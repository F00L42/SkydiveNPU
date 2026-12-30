"""Pair each click and terminal step in an 8 x 12 or 8 x 540 board trial.

Server positions are offsets from the first instruction accepted in that
round. Client durations come from the board's own clock. Never subtract
times across machines, publish a session key or copy raw event dictionaries.
"""
from collections import defaultdict
import json
import math

from deploy.diagnose import session_key
from .concurrent import distribution


CLIENTS, ROUNDS, SOAK = 8, 12, 540
TIMES = ("enter", "start", "action", "release", "did")


def check(condition):
    if not condition:
        raise ValueError("Inconsistent synthetic board timeline")


def events(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


def index(rows):
    result = defaultdict(list)
    for row in rows:
        result[row["kind"]].append(row)
    return result


def valid(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value < 1_000_000


def validate(data, *, rounds=ROUNDS):
    """Validate fixed denominators, timing, rotation and export fields on re-read."""
    check(type(rounds) is int and rounds in (ROUNDS, SOAK))
    check(type(data) is list and len(data) == rounds)
    seen = []
    previous = [0] * CLIENTS
    for number, group in enumerate(data, 1):
        check(type(group) is list and len(group) == CLIENTS)
        for slot, task in enumerate(group, 1):
            check(set(task) == {"at", "mode", "first_ms", "done_ms", "heard_ms", "turns"})
            audio = (False, True, slot % 2 == 1, slot % 2 == 0)[(number - 1) % 4]
            check(task["mode"] == ("wav" if audio else "text"))
            check(all(valid(task[k]) for k in ("at", "first_ms", "done_ms")))
            check(task["first_ms"] <= task["done_ms"])
            if audio:
                check(valid(task["heard_ms"]) and task["heard_ms"] <= task["first_ms"])
            else:
                check(task["heard_ms"] is None)
            turns = task["turns"]
            check(type(turns) is list and len(turns) == 2)
            last = task["at"]
            for i, turn in enumerate(turns):
                check(set(turn) == {"seq", "act", "frame", "wait_ms", "hold_ms", *TIMES})
                check(all(type(turn[k]) is int and 1 <= turn[k] < 1_000_000
                          for k in ("seq", "act", "frame")))
                check(turn["act"] == 2 * number - 1 + i and turn["frame"] > previous[slot - 1])
                previous[slot - 1] = turn["frame"]
                check(valid(turn["wait_ms"]) and valid(turn["hold_ms"]))
                values = [turn[k] for k in TIMES]
                check(all(map(valid, values)) and values == sorted(values) and last <= values[0])
                last = values[-1]
                seen.append(turn["seq"])
        check(min(item["at"] for item in group) == 0)
    check(sorted(seen) == list(range(1, 2 * rounds * CLIENTS + 1)))
    return data


def compare(data, trial, *, rounds=ROUNDS):
    """The individual examples must reproduce the aggregate shown above them."""
    tasks = [task for group in validate(data, rounds=rounds) for task in group]
    turns = [turn for task in tasks for turn in task["turns"]]
    server = trial["server"]
    check(trial["rounds"] == rounds and trial["clients"] == CLIENTS)
    check(max(t["wait_ms"] for t in turns) == server["max_model_wait_ms"])
    for src, dst in (("wait_ms", "model_wait_ms"), ("hold_ms", "simulated_hold_ms")):
        check(distribution(t[src] for t in turns) == server[dst])
    for mode in ("text", "wav"):
        group = [t for t in tasks if t["mode"] == mode]
        for src, dst in (("first_ms", "first_action_ms"), ("done_ms", "done_ms"), ("heard_ms", "heard_ms")):
            check(distribution(t[src] for t in group) == trial["modes"][mode].get(dst))


def join(slot, client, peer, results, *, rounds=ROUNDS):
    instructions = [r for r in peer if r["kind"] in ("say", "heard")]
    backend = index(peer)
    expected = 2 * rounds
    check(len(results) == len(instructions) == rounds and len(client["step"]) == expected)
    for k in ("model_enter", "model_acquire", "action", "model_release", "did"):
        check(len(backend[k]) == expected)
    frames = {r["frame"]: r["acted"] for r in backend["frame"]}
    sent = {r["n"]: r["acted"] for r in client["frame"]}
    tasks = []
    for n, (cmd, result) in enumerate(zip(instructions, results)):
        mode = "wav" if cmd["kind"] == "heard" else "text"
        check(result["slot"] == slot and result["mode"] == mode and result["ok"] is True
              and result["clicks"] == result["hits"] == 1)
        turns = []
        for j, expected_name in enumerate(("click", "done")):
            i = 2 * n + j
            step = client["step"][i]
            queued, grant, action, release, did = (
                backend[k][i] for k in ("model_enter", "model_acquire", "action", "model_release", "did"))
            frame = grant["frame"]
            check(grant["seq"] == queued["seq"] == release["seq"])
            check(i + 1 == action["action"] == did["action"] == step["act"])
            check(frame == action["frame"] == step["frame"] and frames[frame] == sent[frame] == i)
            check(step["name"] == expected_name and step["did"] is True and step["real"] is (j == 0))
            turns.append(dict(seq=grant["seq"], act=i + 1, frame=frame,
                              wait_ms=grant["wait_ms"], hold_ms=release["hold_ms"],
                              enter=queued["at"], start=grant["at"], action=action["at"],
                              release=release["at"], did=did["at"]))
        tasks.append(dict(at=cmd["at"], mode=mode, first_ms=result["first_action_ms"],
                          done_ms=result["done_ms"], heard_ms=result["heard_ms"], turns=turns))
    return tasks


def collect(path, folder, *, rounds=ROUNDS):
    peers = defaultdict(list)
    for row in events(path):
        key = session_key(row["session"])
        check(key is not None)
        peers[key].append(row)
    columns = []
    for slot in range(1, CLIENTS + 1):
        local = folder / str(slot)
        client = index(events(local / "events.jsonl"))
        admission, = client["admission"]
        key = admission["trace"]
        check(key in peers)
        results = json.loads((local / "result.json").read_bytes())["rounds"]
        columns.append(join(slot, client, peers.pop(key), results, rounds=rounds))
    check(not peers)
    groups = [list(items) for items in zip(*columns)]
    for group in groups:
        zero = min(t["at"] for t in group)
        for task in group:
            task["at"] = round(task["at"] - zero, 3)
            for turn in task["turns"]:
                for k in TIMES:
                    turn[k] = round(turn[k] - zero, 3)
    return validate(groups, rounds=rounds)
