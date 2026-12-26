"""Session-local RGB decoder for the original FlashCUA FRAME stream."""
from dataclasses import dataclass
import math
import struct
import sys
import time
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "upstream" / "FlashCUA" / "live"
sys.path[:0] = [str(ROOT), str(LIVE)]
import wire  # noqa: E402


def now():
    return time.perf_counter() * 1000


def inflate(body, size):
    z = zlib.decompressobj()
    data = z.decompress(body, size + 1)
    if not z.eof or z.unused_data or len(data) != size:
        raise ValueError("invalid compressed size")
    return data


def delta(prev, body, width, height):
    magic, tile, flags, count = struct.unpack_from("<4sHHI", body)
    if magic != b"RTD1" or tile != 32 or flags not in (0, 1):
        raise ValueError("unsupported tile header")
    rows, cols = height // tile, width // tile
    end = 12 + (rows * cols + 7) // 8
    mask = np.unpackbits(np.frombuffer(body[12:end], np.uint8), bitorder="little")
    if len(body) < end or mask.sum() != count or mask[rows * cols:].any():
        raise ValueError("invalid tile map")
    size = count * tile**2 * 3
    data = inflate(body[end:], size) if flags else body[end:]
    if len(data) != size:
        raise ValueError("invalid tile data")
    if not count:
        return prev
    raw = bytearray(prev)
    tiles = np.frombuffer(raw, np.uint8).reshape(rows, tile, cols, tile, 3).swapaxes(1, 2)
    tiles[mask[:rows * cols].reshape(rows, cols).astype(bool)] = np.frombuffer(
        data, np.uint8).reshape(count, tile, tile, 3)
    return raw


@dataclass
class Picture:
    n: int
    t: float
    w: int
    h: int
    acted: int
    at: float
    pointer: tuple | None
    raw: bytes | bytearray
    view: int


class Decoder:
    """One previous frame suffices: RTD1 and empty updates require the latest base."""
    def __init__(self, link, record):
        self.link, self.record = link, record
        self.prev = None
        self.lost = False

    def parse(self, t, packet):
        n = 0
        try:
            n, taken, base, w, h, acted, x, y, body = wire.parse_frame(packet)
            prev = self.prev
            if prev is not None and n <= prev.n:
                return None
            if (not math.isfinite(taken) or not w or not h or w % 32 or h % 32
                    or w * h > 2560 * 1440 or n == wire.NONE):
                raise ValueError("invalid frame header")
            if (x, y) != (wire.OFF, wire.OFF) and max(x, y) > 999:
                raise ValueError("invalid pointer")
            key = body[:4] == b"KEY1"
            if key and base == wire.NONE:
                raw = inflate(body[4:], w * h * 3)
            else:
                if self.lost:
                    return None
                if key or not prev or (base, w, h) != (prev.n, prev.w, prev.h):
                    raise ValueError("missing base")
                raw = delta(prev.raw, body, w, h) if body else prev.raw
        except (ValueError, struct.error, zlib.error):
            self.lost = True
            self.record("resync", frame=n)
            self.link.send(wire.LOG, wire.ctrl(resync=n, why="missing base or invalid frame"))
            return None
        self.lost = False
        changed = prev is None or raw != prev.raw
        view = (prev.view if prev else 0) + int(changed)
        self.prev = Picture(n, taken, w, h, acted, t, None if x == wire.OFF else (x, y), raw, view)
        when = now()
        if len(body) > 20000:
            self.link.send(wire.LOG, wire.ctrl(seen=[n, t, when]))
        self.record("frame", frame=n, acted=acted, key=key, changed=changed,
                    bytes=len(body), decode_ms=round(when - t, 3))
        return self.prev
