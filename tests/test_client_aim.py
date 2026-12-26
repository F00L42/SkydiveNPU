"""Offline observation and scoring only. No Edge, microphone or SendInput calls."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bench.aim import AimSession, Judge, LIMIT, board, summary, visual
from client.desktop import Interrupted

CLIP = Path(__file__).resolve().parents[1] / "upstream/FlashCUA/docs/aim-trainer.gif"
# Manually frozen event boundaries on the FlashCUA side of the pinned clip.
# Timestamps and press locations are synthetic. The pixels are from the archive.
CHANGES = (1, 7, 12, 16, 20, 24, 28, 32, 36, 47, 52, 56, 60, 64, 68, 72,
           76, 80, 84, 88, 92, 96, 100, 104, 108, 112, 116, 120, 124, 128, 132)


def frames(until=140):
    with Image.open(CLIP) as im:
        for n in range(until + 1):
            im.seek(n)
            yield n, np.asarray(im.convert("RGB"))[50:250, 6:506]


def test_all_thirty_counter_transitions_and_retry():
    judge = Judge(1)
    for n, frame in frames():
        if n in CHANGES:
            if n == 7:
                judge.click(15, 40, 230, n, n-1)
            judge.click(12, 34, n*50 - 10, n, n-1)
        judge.observe(frame, n*50)
        judge.tick(n*50)
    row = judge.result()
    assert row["status"] == "complete"
    assert row["intervals_ms"] == [50*(b-a) for a, b in zip(CHANGES, CHANGES[1:])]
    assert row["first"] == 29
    assert row["clicks"][0]["target"] == 0 and row["clicks"][-1]["target"] == 30
    assert row["clicks"][1]["target"] == row["clicks"][2]["target"] == 1
    assert "confirmed_ms" not in row["clicks"][1]


def test_unknown_screen_and_unattributed_transition_fail_closed():
    assert board(np.zeros((736, 1280, 3), np.uint8)) is None
    j = Judge(1)
    for n, image in frames(1):
        j.observe(image, n*50)
    assert j.status == "unattributed_transition"
    assert not j.intervals


def test_blank_click_does_not_receive_credit_for_independent_progress():
    j = Judge(1)
    (_, start), (_, play) = frames(1)
    j.observe(start, 0)
    j.click(20, 50, 40, 1, 0, start, (20, 50))
    j.observe(play, 90)
    assert j.status == "unconfirmed_click_location"


def test_first_clock_is_start_press_and_target_timeout_is_preserved():
    j = Judge(1)
    (_, start), (_, play) = frames(1)
    assert visual(start, board(start))[0] == "start"
    j.observe(start, 0)
    j.click(250, 100, 47, 1, 0, start, (250, 100))
    j.observe(play, 90)
    j.tick(47 + LIMIT)
    assert j.status is None
    j.tick(47 + LIMIT + 1)
    assert j.status == "target_timeout"
    assert len(j.clicks) == 1 and not j.intervals


def test_thresholds_exclude_warmup_nearest_rank_and_failures():
    rows = [dict(round=i, status="complete", intervals_ms=[500]*30, first=30, mic_active=True)
            for i in range(6)]
    rows[0].update(first=0, intervals_ms=[9000]*30)
    rows[1]["first"] = 27
    rows[1]["intervals_ms"][:7] = [1100]*7
    result = summary(rows)
    assert result["complete"] and result["meets_click_thresholds"]
    assert result["p95_ms"] == 500 and result["mean_ms"] == 528
    assert result["first_hits"] == 147 and result["intervals"] == 150
    rows[2]["heard"] = True
    assert not summary(rows)["silent_mic_client"]
    rows[1]["intervals_ms"][7] = 1100
    assert not summary(rows)["meets_click_thresholds"]
    rows[1]["intervals_ms"][7] = 500
    rows[1]["first"] = 26
    assert not summary(rows)["meets_click_thresholds"]
    rows[1].update(first=30, status="target_timeout", intervals_ms=[])
    assert not summary(rows)["complete"]
    assert not summary(rows[:-1])["meets_click_thresholds"]
    with pytest.raises(ValueError):
        summary([rows[0], rows[2]])


def test_safety_gate_rejects_nonclick_and_post_result_actions():
    j = Judge(1)
    session = AimSession("127.0.0.1:9000", object(), judge=j)
    with pytest.raises(Interrupted):
        session.hands.perform(("event", "key", ["enter"], []), None, (1279, 735))
    assert j.status == "non_click_instruction"
    j.status = "complete"
    with pytest.raises(Interrupted):
        session.hands.perform(("event", "click", ["1", "2"], []), None, (1279, 735))
    assert not j.clicks
