"""Lossless shortcuts for Windows BGRX capture and FlashCUA's RTD1 format."""
import math
import struct
import zlib

import numpy as np
from PIL import Image, __version__ as pillow_version

from .reference import delta_frame, wire


# At most one 4K BGRX snapshot, owned by one active Desk. Huge virtual desktops
# still work, without retaining a second high-resolution desktop in memory.
RAW_LIMIT = 32 * 1024 * 1024


def _axis(first, end, src, dst):
    """Map a changed interval to output pixels and their bilinear support.

    A binary scale permits a shifted, integer-aligned origin without changing
    rounding. Other ratios keep the original origin and integer-aligned end,
    so each sample center uses the same index and scale as a full resize.
    """
    step = dst // math.gcd(src, dst)
    lo = 0 if step & (step - 1) else max(0, first * dst // src - 2) // step * step
    hi = min(dst, ((end * dst + src - 1) // src + 2 + step - 1) // step * step)
    start, stop = lo * src // dst, hi * src // dst
    halo = (src + dst - 1) // dst + 1
    a, b = max(0, start - halo), min(src, stop + halo)
    return lo, hi, a, b, start - a, stop - a


def _patch(raw, previous, rgb, size, content):
    """Resize just the dirty rectangle, with a halo for neighbouring pixels."""
    w, h = size
    left, top, cw, ch = content
    if pillow_version != "13.0.0" or (w, h) == (cw, ch) or w < cw or h < ch:
        return None
    stride = 1 if w % 2 else 2
    dtype = np.uint32 if stride == 1 else np.uint64
    changed = (np.frombuffer(previous, dtype) != np.frombuffer(raw, dtype)).reshape(h, -1)
    rows = np.flatnonzero(changed.any(axis=1))
    if not rows.size:
        return rgb
    first, end = int(rows[0]), int(rows[-1]) + 1
    cols = np.flatnonzero(changed[first:end].any(axis=0))
    x, right, sx, sr, x0, x1 = _axis(int(cols[0]) * stride, (int(cols[-1]) + 1) * stride, w, cw)
    y, bottom, sy, sb, y0, y1 = _axis(first, end, h, ch)
    width, height = right - x, bottom - y
    if width * height * 2 >= cw * ch:
        return None
    pixels = memoryview(raw)[(sy * w + sx) * 4:]
    region = Image.frombuffer("RGB", (sr - sx, sb - sy), pixels, "raw", "BGRX", w * 4, 1)
    # Pillow 13's ImagingResampleInner chooses pass order from the *image*
    # dimensions. A narrow crop can reverse it and change 8-bit rounding by
    # one. Explicitly reproduce the order of the original full-screen pass.
    bilinear = Image.Resampling.BILINEAR
    if h - ch > 2 * (w - cw):
        region = region.resize((region.width, height), bilinear, box=(0, y0, region.width, y1))
        patch = region.resize((width, height), bilinear, box=(x0, 0, x1, height))
    else:
        region = region.resize((width, region.height), bilinear, box=(x0, 0, x1, region.height))
        patch = region.resize((width, height), bilinear, box=(0, y0, width, y1))
    # Previous frames are immutable. The guard and encoder still see a
    # complete RGB image, with exactly the same letterbox as a full resize.
    updated = rgb.copy()
    updated[top + y:top + bottom, left + x:left + right] = np.asarray(patch)
    updated.flags.writeable = False
    return updated


class Converter:
    """Reuse *conversion*, never a capture, timestamp, cursor or action receipt."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.view = self.raw = self.rgb = None

    def convert(self, snapshot, view):
        # The pinned MSS GDI backend returns a new bytearray per grab. Do not
        # trust a backend that recycles and mutates its capture buffer in place.
        raw = snapshot.raw
        if view == self.view and raw is not self.raw:
            if raw == self.raw:
                return self.rgb
            patch = _patch(raw, self.raw, self.rgb, snapshot.size, view.content)
            if patch is not None:
                self.raw, self.rgb = raw, patch
                return patch

        # Pillow accepts the bytearray directly. snapshot.bgra copies the
        # entire physical desktop a second time before converting it.
        image = Image.frombuffer("RGB", snapshot.size, raw, "raw", "BGRX", 0, 1)
        left, top, cw, ch = view.content
        if image.size != (cw, ch):
            image = image.resize((cw, ch), Image.Resampling.BILINEAR)
        if image.size != view.size:
            frame = Image.new("RGB", view.size)
            frame.paste(image, (left, top))
            image = frame
        rgb = np.asarray(image)
        if len(raw) <= RAW_LIMIT:
            self.view, self.raw, self.rgb = view, raw, rgb
        else:
            self.clear()
        return rgb


def encode(cur, prev):
    """Return the original KEY1, RTD1 or empty FRAME body, byte for byte.

    Adjacent RGB triples do not need to be inspected separately. A 32-pixel
    tile row holds exactly 12 64-bit words. Compare all bits and reduce down
    the tile before reducing across it. The wire mask is still little-endian
    row-major and the original compression threshold and level are unchanged.
    """
    if prev is None:
        return wire.whole(cur if cur.flags.c_contiguous else cur.tobytes())
    if cur is prev and not cur.flags.writeable:
        return b""
    h, w, _ = cur.shape
    if not (cur.flags.c_contiguous and prev.flags.c_contiguous):
        _, data, share = delta_frame(cur, prev, "1", "0")
        return data if share else b""

    different = cur.ravel().view(np.uint64) != prev.ravel().view(np.uint64)
    if not different.any():
        return b""
    rows, cols = h // 32, w // 32
    mask = different.reshape(rows, 32, cols, 12).any(axis=1).any(axis=2)
    tiles = cur.reshape(rows, 32, cols, 32, 3).swapaxes(1, 2)
    selected = np.ascontiguousarray(tiles[mask])
    # Every non-empty tile is already larger than FlashCUA's 2048 B cutoff.
    packed = zlib.compress(selected, 1)
    compressed = len(packed) < .9 * selected.nbytes
    header = struct.pack("<4sHHI", b"RTD1", 32, compressed, len(selected))
    bits = np.packbits(mask, bitorder="little").tobytes()
    return header + bits + (packed if compressed else selected.tobytes())
