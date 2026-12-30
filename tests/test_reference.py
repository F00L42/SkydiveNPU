import struct
import sys
import zlib
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1] / "upstream" / "FlashCUA"
# Keep local packages ahead of the upstream live/client.py and server.py,
# even when this test module is the first in a targeted test run.
sys.path[:0] = [str(ROOT.parents[1]), str(ROOT / "live"), str(ROOT / "ril")]
import wire
from frame_codec import delta_frame
from ril import Reader, problem


@pytest.mark.parametrize("w,h", [(1024, 576), (1280, 736), (1920, 1088)])
@pytest.mark.parametrize("change", ["none", "corners", "full"])
def test_lossless_delta(w, h, change):
    prev = np.zeros((h, w, 3), dtype=np.uint8)
    cur = prev.copy()
    if change == "corners":
        cur[0, 0], cur[-1, -1] = 255, 127
    elif change == "full":
        cur[:] = 100
    _, data, share = delta_frame(cur, prev, "2", "1")
    packet = wire.frame(2, 1.5, 1, w, h, 0, data)
    n, t, base, width, height, acted, x, y, body = wire.parse_frame(packet)
    assert (n, t, base, width, height, acted) == (2, 1.5, 1, w, h, 0)
    magic, tile, flags, count = struct.unpack_from("<4sHHI", body)
    assert (magic, tile) == (b"RTD1", 32)
    size = w * h // tile**2
    assert count == {"none": 0, "corners": 2, "full": size}[change]
    assert share == count / size
    end = 12 + (size + 7) // 8
    mask = np.unpackbits(np.frombuffer(body[12:end], np.uint8), bitorder="little")[:size]
    pixels = zlib.decompress(body[end:]) if flags else body[end:]
    restored = prev.copy()
    tiles = restored.reshape(h//tile, tile, w//tile, tile, 3).swapaxes(1, 2)
    tiles[mask.reshape(h//tile, w//tile).astype(bool)] = np.frombuffer(
        pixels, np.uint8).reshape(count, tile, tile, 3)
    np.testing.assert_array_equal(restored, cur)


def test_stream():
    reader = Reader()
    assert reader.feed("«click!12,") == []
    assert reader.feed("34»") == [("event", "click", ["12", "34"], [])]
    msg = '«type!"你好"»'
    assert wire.parse_tokens(wire.tokens([(3, 2, True, msg.encode())])) == [(3, 2, True, msg)]
    assert reader.feed(msg) == [("text", "你好")]


def test_upstream_coordinate_gap():
    # Characterize the pinned parser. Never pass unchecked coordinates to Windows.
    step, = Reader().feed("«click!1000,-1»")
    assert problem(step) is None
