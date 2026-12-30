"""Cancel at each gesture boundary. No desktop target or OS input is ever used."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from bench import action_speed, gesture_cost
from client import desktop, pacing, session
from client.reference import Reader


def steps():
    yield ("text", "中🙂\n文\t测试 " * 29)
    for s in ("key!ctrl,enter","click!30,24","double!30,24","triple!30,24",
              "drag!30,24,414,228","move!30,24","right!30,24"):
        yield Reader().feed("«"+s+"»")[0]


def trace(step,mode,stop_at=0,takeover=False):
    holds = []
    ended = False
    captured = []
    h = desktop.Hands(gesture_cost.Cursor())
    h.timing = pacing.TIMINGS[mode]
    h.armed_at = 1

    def record(*batch):
        group = []
        for item in batch:
            if item.kind == 1:
                k = item.body.key
                if ended:
                    assert k.flags & 2
                group.append(("key",k.vk,k.scan,k.flags))
            else:
                m = item.body.mouse
                if ended:
                    assert m.flags in (4,16,64)
                if m.flags == 0xC001:
                    left,top,w,height = gesture_cost.BOX
                    h.desk.xy = left+m.x*w//65536, top+m.y*height//65536
                group.append(("mouse",m.flags,m.x,m.y))
        captured.append(group)

    def hold(delay):
        nonlocal ended
        holds.append(delay)
        if stop_at and len(holds) == stop_at:
            ended = True
            if not takeover:
                h.cancel.set()

    h._send, h._hold = record, hold
    fake = SimpleNamespace(MapVirtualKeyW=lambda vk,_:vk)
    with patch.object(desktop,"user",fake,create=True), \
            patch.object(desktop,"virtual_screen",lambda:gesture_cost.BOX), \
            patch.object(desktop.escape,"last_input",lambda:2 if takeover and ended else 0):
        try:
            h.perform(step,h.desk.view,h.desk.units)
        except (desktop.Interrupted,desktop.Takeover) as exc:
            assert ended and isinstance(exc, desktop.Takeover if takeover else desktop.Interrupted)
        assert not h.buttons and not h.keys
    assert ended == bool(stop_at)
    return captured,holds


@pytest.mark.parametrize("step",list(steps()))
def test_same_events_no_late_input_or_stuck_keys(step):
    baseline,_ = trace(step,"balanced")
    assert baseline
    for mode in pacing.TIMINGS:
        events,holds = trace(step,mode)
        assert events == baseline
        for index in range(1,len(holds)+1):
            for takeover in (True,False):
                trace(step,mode,index,takeover)


@pytest.mark.parametrize("n",[1,2,5,6,7,12,16,25,31,50,802,4096])
def test_unicode_typing_has_a_bounded_extra_cost(n):
    step = ("text","🍑"*n)
    e, waits = trace(step,"deliberate")
    assert 0 < len(waits) <= 5 if n>1 else not waits
    assert sum(waits) <= .0401
    assert len(e) == n and all(len(batch)==4 for batch in e)
    assert trace(step,"balanced") == trace(step,"fast") == (e,[])


def test_keyboard_is_safe_on_focus_change():
    h = action_speed.Keys(pacing.TIMINGS["deliberate"])
    h._hold = Mock(side_effect=lambda _:setattr(h.desk,"check",Mock(side_effect=desktop.FocusChanged())))
    with pytest.raises(desktop.FocusChanged):
        h.perform(("text","甲乙丙"),h.desk.view,h.desk.units)
    assert len(h.events) == 1 and h.events[0][0] == (0,ord("甲"),4)
    assert not h.keys


def test_setting_local_to_session_and_independent_of_selection(monkeypatch):
    monkeypatch.setenv("SKYDIVE_SETTLE_MS","310")
    s = session.Session("offline",gesture_cost.Cursor())
    other = session.Session("offline",gesture_cost.Cursor())
    s.log = Mock()
    s.ctrl = Mock()
    s.pace("fast")
    assert s.commands.empty()
    assert s.hands.timing == other.hands.timing == pacing.Timing(.005,.035,.004,.010,0)
    s.action_speed("fast")
    assert s.changed.is_set() and s.hands.timing == other.hands.timing
    s._commands()
    assert s.hands.timing == pacing.TIMINGS["fast"]
    assert other.hands.timing == pacing.TIMINGS["balanced"]
    assert s.settle_ms == 310
    s.ctrl.assert_not_called()
    s.action_speed("deliberate")
    s._commands()
    assert s.hands.timing == pacing.TIMINGS["deliberate"]
    with pytest.raises(ValueError):
        s.action_speed("slow")
    s.desk.hwnd = 1
    s.action_speed("balanced")
    assert s.commands.empty() and s.hands.timing == pacing.TIMINGS["deliberate"]


def test_measurement_is_complete():
    data = action_speed.measure(1)
    assert data["exact_events"] and data["synthetic"]
    assert list(data["samples"]) == list(pacing.TIMINGS)
    for cases in data["samples"].values():
        assert len(cases) == len(action_speed.EVENTS) == 8
        for item in cases.values():
            assert item["n"] == 1 and item["median"] >= 0
