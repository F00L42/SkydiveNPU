"""Negative controls and a short run with the real model session and scheduler."""
import asyncio
import sys
from types import SimpleNamespace as NS

from PIL import Image
import pytest

from bench import shared_engine as lab


@pytest.fixture
def model(monkeypatch):
    for name, module in lab.engine_modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    from server import model as session_model
    return session_model


@pytest.mark.parametrize("effort", ["off", "low"])
def test_all_seats_change_instructions_without_crossing(effort, tmp_path, model):
    row = asyncio.run(lab.run(model, tmp_path, 1, effort))
    assert row["peak"] == row["queued"] == row["redo"] == 4
    assert row["request"] == row["checked_prompts"] == row["closed"] == 28
    assert row["terminal"] == row["early_frame_rejected"] == row["completed"] == 8
    for name in row:
        bad = dict(row, **{name: -1})
        with pytest.raises(ValueError):
            lab.validate(bad, 1)


@pytest.mark.parametrize("ids", ([2, 7], [1, 2, 7], [1, 7, 7], [1, 8]))
def test_client_and_turn_markers_cannot_be_missing_or_copied(ids):
    lab.check_text([1, 5, 7], 1, [1, 2], [7])
    with pytest.raises(ValueError):
        lab.check_text(ids, 1, [1, 2], [7])


def test_switch_uses_native_source_and_ordinary_history_uses_thumbnail():
    current, old = (8, 9, 10), (3, 2, 1)
    s = NS(name="test", latest=NS(ident="test-2"))
    images = [Image.new("RGB", lab.SHAPE, old), Image.new("RGB", lab.SHAPE, current)]
    names = ["test-1", "test-2"]
    prompt = {"multi_modal_data": {"image": images}, "multi_modal_uuids": {"image": names}}
    lab.verify_images(prompt, s, current, old, True)
    with pytest.raises(ValueError, match="size"):
        lab.verify_images(prompt, s, current, old, False)
    images[0] = images[0].resize(lab.SMALL)
    lab.verify_images(prompt, s, current, old, False)
    names[1] = "other-2"
    with pytest.raises(ValueError, match="foreign"):
        lab.verify_images(prompt, s, current, old, False)
    names[1] = "test-2"
    images[0].putpixel((0, 0), current)
    with pytest.raises(ValueError, match="wrong desktop"):
        lab.verify_images(prompt, s, current, old, False)


def test_count_distinct_rgb_storage_across_frame_copies():
    source = NS(w=1280, h=736, raw=bytearray(3))
    previous = NS(w=448, h=256, raw=bytearray(3))
    rows = [NS(frame=source, small=NS(**vars(source))), NS(frame=None, small=previous)]
    assert lab.buffers(NS(turns=rows)) == (1, 1)
    source.raw = None
    assert lab.buffers(NS(turns=rows)) == (1, 1)
    rows[0].small = None
    assert lab.buffers(NS(turns=rows)) == (0, 1)


def test_retiring_only_at_task_boundaries_clears_instructions(tmp_path, model):
    row = asyncio.run(lab.run(model, tmp_path, 2, "off", 1))
    assert row["retired"] == 8 and row["first_trim"] == 0
    assert row["history_rows"] == 3 and row["small_history"] == 24
    with pytest.raises(ValueError):
        lab.validate(row, 2, 0)


def test_only_an_observed_cut_may_omit_the_prior_picture():
    s = NS(n=7, ctx=NS(cut=1, turns=[object()]))
    seat = NS(history=(1, 2, 3), session=s, pressure=6)
    with pytest.raises(ValueError, match="unexplained"):
        lab.history_trimmed(seat)
    seat.pressure = 7
    assert lab.history_trimmed(seat)
    s.ctx.cut = 0
    assert not lab.history_trimmed(seat)
    s.ctx.cut = 1
    seat.history = None
    assert not lab.history_trimmed(seat)
