"""Endurance tests use in-memory frames, a fake target pipe and no SendInput."""
from collections import deque
import json
import queue
import threading

import numpy as np
import pytest

from bench import endurance as e
from client.desktop import View


class Desk:
    size, hwnd = (128, 96), 7

    def capture(self):
        return np.zeros((96, 128, 3), np.uint8), View((0, 0, 128, 96), self.size, self.hwnd)

    def pointer(self):
        return 42, 55

    def close(self):
        pass


class Link:
    def __init__(self):
        self.messages = []
        self.closed = False
        self.backlog = 0

    def waiting(self):
        return self.backlog

    def send(self, kind, data):
        assert not self.closed
        self.messages.append((kind, data))

    def close(self):
        self.closed = True

    def of(self, kind):
        return [p for k, p in self.messages if k == kind]


class Pipe(deque):
    def poll(self, *args):
        return bool(self)

    def recv(self):
        return self.popleft()


PLAN = dict(mic=False, round_size=2, minutes=30, steps=500, stall_seconds=30)


@pytest.fixture
def make(tmp_path, monkeypatch):
    def fake(hands, step, view, units):
        if step[1] != "click":
            return
        s = hands.s
        hit = s.results.popleft()
        s.pipe.append(dict(kind="click", x=42, y=55, at=e.ms(), target=s.hits+1,
                           round=s.number, hit=hit, first=True))
        if hit:
            last = s.hits + 1 == s.plan["round_size"]
            s.pipe.append(dict(kind="round_end" if last else "paint", target=s.hits+2,
                               at=e.ms(), round=s.number))

    monkeypatch.setattr(e.Hands, "perform", fake)

    def start(number=1, total=0, origin=None, plan=PLAN, issue=True):
        s = e.Run("loopback", Desk(), tmp_path, plan, Pipe(), threading.Event(),
                  number, total, origin, {"at": e.ms()-5})
        s.link = Link()
        s.results = deque()
        s.units = (127, 95)
        s._commands()
        assert s._capture()
        assert s.row["fresh"] and not s.link.of(e.wire.SAY)
        if issue:
            s.first_frame -= 1000
            s._commands()
            assert s._capture()
            assert len(s.link.of(e.wire.SAY)) == 1
        return s
    return start


def packet(action, frame=1, text="«click!42,55»"):
    return e.wire.TOKENS, e.wire.tokens([(action, frame, True, text.encode())]), e.ms()


def test_real_parser_reordered_duplicate_clicks_wait_for_missing_first(make):
    s = make()
    s.results.extend([False, True])
    s._message(packet(2))
    assert s.steps == s.acted == 0 and not s.row["clicks"]
    s._message(packet(1))
    s._message(packet(1))
    assert [r["action"] for r in s.row["clicks"]] == [1, 2]
    assert s.steps == s.acted == 2 and s.hits == 1
    assert s.row["injected"] == 3 and s.row["duplicates"] >= 3
    assert s._capture() and s.row["acked"] == 2


def test_new_round_after_dropped_link_starts_with_whole_frame_and_no_command(make):
    s = make(plan={**PLAN, "round_size": 1})
    s.results.append(True)
    s._message(packet(1))
    assert s._capture()
    s._commands()
    assert s.result == "injected_disconnect" and s.link.closed
    t = make(number=2, issue=False)
    assert t.id != s.id and not t.active
    frame = e.wire.parse_frame(t.link.of(e.wire.FRAME)[0])
    assert frame[0] == frame[5] == 0 and frame[2] == e.wire.NONE
    assert bytes(frame[-1]).startswith(b"KEY1")
    t.first_frame -= 250
    t._commands()
    assert not t.pending and not t.link.of(e.wire.SAY)
    # An unsolicited old command in an idle session must be blocked.
    t._message(packet(1, frame=0))
    t._commands()
    assert not t.steps and t.failure == "dirty_session"


def test_backlog_does_not_enqueue_duplicate_instructions(make):
    s = make(issue=False)
    s.first_frame -= 1000
    s.link.backlog = 1
    for _ in range(3):
        s._commands()
        assert not s._capture()
    s.link.backlog = 0
    assert s._capture()
    assert len(s.link.of(e.wire.SAY)) == 1


@pytest.mark.parametrize("kind", ["physical_escape", "stopped", "server_error", "words", "mic_error", "paused"])
def test_abort_is_terminal(make, kind):
    s = make()
    if kind == "physical_escape":
        s.abort.set()
    elif kind == "stopped":
        s.stop()
    else:
        s.notice(kind)
    s._commands()
    s._message(packet(1))
    assert not s.steps and s.failure
    assert s.result == "stopped"
    assert sum(json.loads(data).get("stop", False) for data in s.link.of(e.wire.CTRL)) == 1


def test_no_keypress_and_no_duplicate_physical_click(make):
    s = make()
    s._message(packet(1, text="«key!win,r»"))
    assert s.failure == "non_click_instruction" and s.steps == 0
    t = make()
    t.results.append(True)
    t._message(packet(1, text="«click!42,55»«click!42,55»"))
    assert t.failure == "duplicate_click" and t.steps == 1
    assert t.row["duplicate_attempts"] == 1


def test_goal_needs_real_hit_and_acted_feedback_then_releases(make):
    s = make(total=499, origin=e.ms()-1801000)
    s._message(packet(1, text="«noop!»"))
    assert not s.finish and not s.steps
    s.results.append(True)
    s._message(packet(2))
    s._commands()
    assert not s.result
    assert s._capture()
    s._commands()
    row = s.outcome(s.result)
    assert row["status"] == "goal" and row["explicit_stop"] and row["released"]
    assert row["steps"] == 1 and row["acked"] == 2
    assert row["delayed"] == 1 and row["duplicate_attempts"] == 0


def test_no_progress_watchdog_also_guards_initial_backpressure(make):
    s = make(issue=False)
    s.started = e.ms() - 31_000
    s._commands()
    assert s.failure == "no_progress" and s.result == "stopped"
    assert not s.link.of(e.wire.SAY)


def test_unexpected_disconnect_is_terminal_and_never_says_again(make):
    s = make()
    s.close()
    assert s.play() == "disconnected"
    assert len(s.link.of(e.wire.SAY)) == 1
    assert not s.row["clicks"]


def test_full_client_loop_without_network_or_desktop(make, tmp_path, monkeypatch):
    class Transport(Link):
        def __init__(self):
            super().__init__()
            self.inbox = queue.Queue()

        def send(self, kind, data):
            super().send(kind, data)
            if kind == e.wire.CTRL:
                request = json.loads(data)
                if "ping" in request:
                    msg = e.wire.ctrl(pong=request["ping"], at=e.ms(), units=[127, 95])
                    self.inbox.put((e.wire.LOG, msg))
            elif kind == e.wire.SAY:
                frame = e.wire.parse_frame(self.of(e.wire.FRAME)[-1])[0]
                self.inbox.put(packet(1, frame)[:2])

        def recv(self, wait):
            try:
                return self.inbox.get(timeout=wait/1000)
            except queue.Empty:
                return None

    connection = Transport()
    monkeypatch.setenv("LIVE_KEY", "synthetic-only")
    monkeypatch.setattr(e.wire.Net, "__init__", lambda *a: None)
    monkeypatch.setattr(e.wire.Net, "connect", lambda *a: connection)
    s = e.Run("127.0.0.1:9", Desk(), tmp_path, {**PLAN, "stall_seconds": 2},
              Pipe(), threading.Event(), 1, 499, e.ms()-1801000, {"at": e.ms()})
    s.results = deque([True])
    row = s.outcome(s.run())
    assert row["status"] == "goal" and row["fresh"] and row["idle_checked"]
    assert row["acked"] == row["steps"] == row["injected"] == 1
    assert len(connection.of(e.wire.SAY)) == 1 and connection.closed
    assert "synthetic-only" not in (tmp_path / "events.jsonl").read_text("utf8")


def test_score_rejects_short_runs_unacknowledged_and_duplicates(make):
    s = make()
    row = s.outcome("goal")
    row.update(start=100, explicit_stop=True, steps=500, acked=500)
    for i in range(1, 501):
        row["clicks"].append(dict(action=i, hit=True, at=100+i*3600, first=True, interval_ms=i))
    score = e.summary([row], PLAN, "goal")
    assert score["endurance_thresholds"] and score["p95_ms"] == 475
    assert not e.summary([row], PLAN, "disconnected")["requested_run_complete"]
    assert not e.summary([{**row, "start": 101}], PLAN, "goal")["endurance_thresholds"]
    assert not e.summary([{**row, "acked": 499}], PLAN, "goal")["endurance_thresholds"]
    row["clicks"][-1]["action"] = 499
    score = e.summary([row], PLAN, "goal")
    assert score["duplicate_inputs"] == 1 and not score["requested_run_complete"]


def test_cli_records_failure_without_leaking_exception(monkeypatch, tmp_path):
    def fail(*args):
        raise OSError("sensitive")
    monkeypatch.setattr(e, "execute", fail)
    dest = tmp_path / "report"
    assert e.main(["--out", str(dest)]) == 1
    assert e.main(["--score", str(dest)]) == 1
    assert "sensitive" not in (dest/"summary.json").read_text()
