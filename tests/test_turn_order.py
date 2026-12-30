"""Windows result ownership under reordered cumulative programs and LOG.turn."""
import asyncio
import io
import json
from unittest.mock import Mock

import pytest

from bench.turn_order import ENDINGS, trial
from client import desktop, escape, session
from client.guard import MAX_AGE_MS
from client.reference import wire
from tests.test_client import FakeHands, Link, Screen
from tests.test_server_model import model  # noqa: F401 -- scripted CPU engine fixture


@pytest.fixture
def client(monkeypatch):
    clock = [10000.]
    monkeypatch.setattr(session, "ms", lambda: clock[0])
    monkeypatch.setattr(escape, "_last_input", float("-inf"))
    monkeypatch.setattr(desktop.Hands, "_send", lambda *_: pytest.fail("OS input forbidden"))
    c = session.Session("offline", Screen(), notify=Mock())
    c.clock, c.events, c.link, c.units = clock, io.StringIO(), Link(), (127, 95)
    c.active = True
    assert c._capture()
    return c


def log(c, **fields):
    c._message((wire.LOG, wire.ctrl(**fields), session.ms()))


def correction(c):
    log(c, heard="private correction", last=9750., end=9950.)


def finish(c, n=1, *, final=True, text="done!", frame=0):
    c.on_act(n, frame, final, "«" + text + "»", session.ms())


def delivered(c):
    return [args.args[0] for args in c.notify.call_args_list
            if args.args[0] in ("result", "drawing", "guarded", "reject")]


@pytest.mark.parametrize("program", ["point!63,47", "mark!35,21,58,65", "arrow!63,47,20,35",
                                     'note!63,47,"tag"', *[name+'!"finished"' for name in ENDINGS]])
@pytest.mark.parametrize("change", ["after_capture", "post_prefix", "before_final"])
def test_last_window_check_catches_switch_without_new_frame(client, program, change):
    c = client
    c.desk.check = Mock(side_effect=desktop.FocusChanged())
    if change == "post_prefix":
        c.on_act(1, 0, False, "«" + program[:2], session.ms())
    if change == "before_final":
        finish(c, text=program, final=False)
    finish(c, text=program)
    assert c.active and c.acted == 1
    assert delivered(c) == ["reject"]
    err, = c.link.ctrl()
    code = "stale" if program.split("!")[0] in ENDINGS else "focus"
    assert err["error"].startswith(code + ":")
    c.desk.check.assert_called_once()
    assert not any("did" in row for row in c.link.ctrl())
    assert not c.hands.keys and not c.hands.buttons


@pytest.mark.parametrize("why", ["age", "window", "image", "patch"])
def test_older_marks_can_be_cleared_but_not_drawn_on_unrelated_content(client, why):
    c = client
    if why == "image":
        c.desk.pixels[:] = 255
    elif why == "patch":
        c.desk.pixels[44:51, 60:67] = 255
    elif why == "age":
        c.clock[0] += MAX_AGE_MS + 1
    elif why == "window":
        v = c.desk.view
        c.desk.view = desktop.View(v.box, v.size, 42, generation=1)
    assert c._capture()
    finish(c, text="point!63,47")
    assert delivered(c) == ["reject"]
    finish(c, 2, text="clear!")
    assert delivered(c) == ["reject", "drawing"]


@pytest.mark.parametrize("change", ["esc", "stop", "disconnect", "inactive", "changed", "current"])
def test_final_bit_is_required_and_cancellation_outranks_held_reply(client, change):
    c = client
    c.hands.drop = Mock()
    finish(c, final=False)
    finish(c, final=False)
    c.hands.drop.assert_called_once()
    assert not c.link.ctrl() and not delivered(c)
    if change == "esc":
        c.suspend()
    elif change == "stop":
        c.stop()
    elif change == "disconnect":
        c.close()
    elif change == "inactive":
        c.desk.check = Mock(side_effect=desktop.DesktopInactive())
    elif change == "changed":
        c.desk.check = Mock(side_effect=desktop.FocusChanged())
    finish(c)
    if change == "current":
        assert delivered(c) == ["result"] and not c.active
        assert [r["did"] for r in c.link.ctrl()] == [1]
    else:
        assert "result" not in delivered(c)
        assert not any("did" in row for row in c.link.ctrl())
    if change == "inactive":
        assert c.suspended.is_set()


@pytest.mark.parametrize("status", ENDINGS)
@pytest.mark.parametrize("relative", ["earlier", "later", "missing", "wrong", "malformed", "late"])
def test_only_corresponding_turn_can_close_an_overlapping_request(client, relative, status):
    c = client
    correction(c)
    matched = dict(n=1, heard=[[452., 9800.], [585., 9950.]], text="private content")
    if relative == "earlier":
        log(c, turn=matched)
    finish(c, text=status+"!")
    finish(c, text=status+"!")
    if relative != "earlier":
        assert not delivered(c) and c.acted == 0 and not c.link.ctrl()
    if relative == "later":
        log(c, turn=matched)
    elif relative == "malformed":
        log(c, turn=dict(n=1, heard=[[1, True], "private"]))
    elif relative == "wrong":
        log(c, turn=dict(n=1, heard=[[2., 9900.]]))
    if relative in ("malformed", "late", "missing"):
        c.clock[0] += session.REPLY_WAIT_MS - 1
        c._retry_reply()
        assert c.active and not c.link.ctrl()
        c.clock[0] += 1
        c._retry_reply()
        if relative == "late":
            log(c, turn=matched)
    if relative in ("earlier", "later"):
        assert delivered(c) == ["result"] and not c.active
        assert [r["did"] for r in c.link.ctrl()] == [1]
    else:
        assert c.active and c.acted == 1
        assert c.link.ctrl()[0]["error"].startswith("stale:")
        assert not any("did" in r or "stop" in r for r in c.link.ctrl())
        if relative == "wrong":
            assert not delivered(c) and c.guard.count == 0
            log(c, turn=dict(n=2, heard=[[3., 9950.]]))
        assert c._capture()
        finish(c, 2, frame=1)
        assert delivered(c)[-1] == "result" and not c.active
    assert "private" not in c.events.getvalue()


@pytest.mark.parametrize("fifo", [False, True])
def test_overlapping_text_uses_original_say_clock_without_synthesizing_speech(client, fifo):
    c = client
    c.request_fifo = fifo
    c.say("private text")
    c._commands()
    c.clock[0] += 500
    assert c._capture()
    if fifo:
        sent = next(row["stamp"] for row in c.link.ctrl() if "say" in row)
    else:
        sent = next(wire.parse_say(data)[0] for k, data in c.link.rows if k == wire.SAY)
    finish(c, frame=1)
    assert not delivered(c)
    log(c, turn=dict(n=1, heard=[[0, sent]]))
    assert delivered(c) == ["result"] and not c.active
    assert "private" not in c.events.getvalue()


def test_partial_final_never_runs_trailing_actions(client):
    c = client
    c.hands = FakeHands()
    c.on_act(1, 0, False, "«done!»", session.ms())
    c.on_act(1, 0, True, "«done!»«click!1,2»", session.ms())
    assert c.hands.steps == [("event", "done", [], [])]
    assert not c.active and c.acted == 1


def test_aged_input_and_esc_take_priority_while_pending(client):
    c = client
    correction(c)
    finish(c)
    c.suspend()
    log(c, turn=dict(n=1, heard=[[0., 9950.]]))
    c._commands()
    assert c.suspended.is_set() and not c.active and not delivered(c)
    assert not any("did" in r for r in c.link.ctrl())
    assert sum(bool(r.get("stop")) for r in c.link.ctrl()) == 1


@pytest.mark.parametrize("delivery", ["normal", "coalesced", "log-first"])
@pytest.mark.parametrize("edge", ["prefill", "partial", "complete", "final", "reported"])
def test_real_scheduler_and_stream_preserve_followup(model, tmp_path, delivery, edge):
    row = asyncio.run(trial(model, tmp_path, "team", "done", edge, delivery, 2))
    assert row["ok"], json.dumps(row)
    assert row["counts"]["model_acquire"] == (2 if edge == "prefill" else 3)


@pytest.mark.parametrize("mode", ["heard", "say"])
def test_unambiguous_later_frame_does_not_need_a_turn_log(client, mode):
    c = client
    if mode == "heard":
        correction(c)
    else:
        c.say("correction")
        c._commands()
        assert c._capture()
    assert c.replies.waiting is not None
    assert c._capture()
    finish(c, frame=c.n - 1)
    assert delivered(c) == ["result"] and c.acted == 1 and not c.active
    assert not any("error" in r for r in c.link.ctrl())
