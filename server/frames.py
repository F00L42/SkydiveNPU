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
    # Copy outside the GIL. Each RGB tile row is 96 bytes (12 words).
    # Never modify a buffer that may still be in the history of a model turn.
    raw = np.frombuffer(prev, np.uint64).copy()
    tiles = raw.reshape(rows, tile, cols, 12).swapaxes(1, 2)
    tiles[mask[:rows * cols].reshape(rows, cols).astype(bool)] = np.frombuffer(
        data, np.uint64).reshape(count, tile, 12)
    return memoryview(raw).cast("B").toreadonly()


@dataclass
class Picture:
    n: int
    t: float
    w: int
    h: int
    acted: int
    at: float
    pointer: tuple | None
    raw: bytes | bytearray | memoryview
    view: int


@dataclass(frozen=True)
class Decoded:
    picture: Picture
    key: bool
    changed: bool
    size: int
    work_ms: float


@dataclass(frozen=True)
class Missing:
    frame: int


class Decoder:
    """One previous frame suffices: RTD1 and empty updates require the latest base."""
    def __init__(self, link, record):
        self.link, self.record = link, record
        self.prev = None
        self.lost = False

    def parse(self, t, packet):
        return self.commit(self.decode(t, packet))

    def decode(self, t, packet):
        """Compute only. A cancelled worker must never send, log or publish a frame."""
        started = now()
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
            return Missing(n)
        changed = (prev is None or (w, h) != (prev.w, prev.h)
                   or (raw is not prev.raw and not np.array_equal(
                       np.frombuffer(raw, np.uint64), np.frombuffer(prev.raw, np.uint64))))
        view = (prev.view if prev else 0) + int(changed)
        picture = Picture(n, taken, w, h, acted, t, None if x == wire.OFF else (x, y), raw, view)
        return Decoded(picture, key, changed, len(body), now() - started)

    def commit(self, result):
        """Publish on the session's event loop, in wire order, exactly once."""
        if result is None:  # duplicate, or waiting for a replacement keyframe
            return None
        if isinstance(result, Missing):
            self.lost = True
            self.record("resync", frame=result.frame)
            self.link.send(wire.LOG, wire.ctrl(resync=result.frame, why="missing base or invalid frame"))
            return None
        self.lost = False
        self.prev = f = result.picture
        when = now()
        if result.size > 20000:
            self.link.send(wire.LOG, wire.ctrl(seen=[f.n, f.at, when]))
        self.record("frame", frame=f.n, acted=f.acted, key=result.key, changed=result.changed,
                    bytes=result.size, decode_ms=round(when - f.at, 3),
                    decode_work_ms=round(result.work_ms, 3))
        return f
