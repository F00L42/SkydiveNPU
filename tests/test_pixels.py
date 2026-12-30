"""Pixel equivalence, including odd origins, edges, padding and a reused buffer."""
from dataclasses import replace

from mss.screenshot import ScreenShot
import numpy as np
import pytest

from bench.pixel_cost import original, original_encode
from client import pixels
from client.desktop import View
from client.guard import InputGuard


@pytest.mark.parametrize("size", [(32, 32), (128, 96), (320, 160), (1280, 736), (1920, 1088)])
def test_wire_identical_across_boundaries(size):
    w, h = size
    rng = np.random.default_rng(819)
    prev = np.zeros((h, w, 3), dtype=np.uint8)
    assert pixels.encode(prev, None) == original_encode(prev, None)
    assert pixels.encode(prev.copy(), prev) == b""
    for n in range(6):
        cur = prev.copy()
        if n == 0:
            cur[-1, -1, -1] = 1
        elif n == 1:
            cur[::32, ::32, 1] = 128
        elif n == 2:
            cur[31::32, 31::32, 2] ^= 1
        elif n == 3:
            cur[:32, :32] = rng.integers(0, 256, size=(32, 32, 3), dtype=np.uint8)
        elif n == 4:
            cur[::5, 2::7, 1] ^= 2
        else:
            cur[:] = 255
        assert pixels.encode(cur, prev) == original_encode(cur, prev)
        prev = cur
    assert pixels.encode(cur[::-1], None) == original_encode(cur[::-1], None)
    assert pixels.encode(cur[::-1], prev) == original_encode(cur[::-1], prev)


@pytest.mark.parametrize("physical,output", [
    ((320, 240), (128, 96)), ((192, 108), (128, 96)), ((384, 216), (128, 96)),
    ((256, 192), (128, 96)), ((385, 193), (128, 96)), ((255, 300), (160, 128)),
    ((128, 96), (128, 96)), ((64, 59), (128, 96)), ((120, 171), (64, 96)),
    ((480, 270), (256, 160)), ((640, 512), (288, 160)), ((576, 323), (128, 96)),
])
def test_sparse_resize_is_bit_exact_and_never_mutates_previous(physical, output):
    w, h = physical
    view = View((-700, -120, w, h), output, 1, 144)
    rng = np.random.default_rng(w)
    raw = rng.integers(0, 256, size=(h, w, 4), dtype=np.uint8)
    c = pixels.Converter()
    coords = [(0, 0), (w-1, h-1), (w-1, 0), (0, h-1), (w//2, h//2)]
    coords.extend(zip(rng.integers(0, w, 16), rng.integers(0, h, 16)))
    previous = None
    for x, y in coords:
        raw[y:y+3, x:x+5] ^= 255
        shot = ScreenShot.from_size(bytearray(raw), w, h)
        current = c.convert(shot, view)
        assert not current.flags.writeable
        if previous is not None:
            assert previous.tobytes() == expected
        expected = original(shot, view).tobytes()
        assert current.tobytes() == expected
        previous = current
    assert c.convert(ScreenShot.from_size(bytearray(raw), w, h), view) is current
    assert c.convert(ScreenShot.from_size(bytearray(raw), w, h), replace(view, generation=2)) is not current
    c.clear()
    assert c.rgb is None and c.raw is None and c.view is None


def test_mutable_capture_and_oversize(monkeypatch):
    c = pixels.Converter()
    view = View((0, 0, 160, 120), (128, 96), 1)
    shot = ScreenShot.from_size(bytearray(160*120*4), 160, 120)
    previous = c.convert(shot, view)
    shot.raw[0] = 255
    assert not previous.any()
    assert c.convert(shot, view).tobytes() == original(shot, view).tobytes()
    monkeypatch.setattr(pixels, "RAW_LIMIT", 1024)
    c.clear()
    c.convert(shot, view)
    assert c.raw is None and c.rgb is None


def test_same_frame_guard_reuses_only_immutable_thumbnail():
    guard = InputGuard()
    frame = np.zeros((96, 128, 3), np.uint8)
    guard.observe(0, frame)
    for n in range(1, 300):
        guard.observe(n, frame, unchanged=True)
    assert len(guard.samples) == 96 and guard.samples[298] is guard.samples[299]
    frame[0, 0] = 255
    guard.observe(300, frame)
    assert guard.samples[300][0, 0, 0] == 255 and not guard.samples[299].any()
