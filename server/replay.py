"""Explicit test-only policies. They share the real framing and audio transport."""
import asyncio
import math

import numpy as np

from .frames import wire


def target(frame, color, units):
    pixels = np.frombuffer(frame.raw, np.uint8).reshape(frame.h, frame.w, 3)
    mask = pixels[:, :, 0] == color[0]
    mask &= pixels[:, :, 1] == color[1]
    mask &= pixels[:, :, 2] == color[2]
    y, x = mask.nonzero()
    if len(x) < 12:
        return None
    # A filled, reasonably compact disc. Never click a midpoint between two targets.
    width, height = int(np.ptp(x)) + 1, int(np.ptp(y)) + 1
    if not .6 <= width / height <= 1.6 or len(x) < .44 * width * height:
        return None
    return (round(float(x.mean()) * units[0] / (frame.w - 1)),
            round(float(y.mean()) * units[1] / (frame.h - 1)))


class Replay:
    def __init__(self, link, record, script, rgb=None, count=30):
        self.link, self.record = link, record
        self.script, self.rgb, self.count = script, rgb, count
        self.units = (1279, 735)
        self.link.send(wire.LOG, wire.ctrl(units=self.units))
        self.n, self.need, self.used = 0, 0, -1
        self.latest = self.last = None
        self.acts = []
        self.wake = asyncio.Event()
        self.active = False
        self.index = 0
        self.text = ""
        self.delay_ms = 0
        self.confirming = self.refused = False
        self.done = None

    def _say(self, t, stamp, text):
        if text.strip():
            self.text = text
            self.active, self.index, self.last = True, 0, None
            self.wake.set()

    def heard(self, m):
        self.link.send(wire.LOG, wire.ctrl(heard=m["sentence"], last=m["last"], end=m["end"]))
        self._say(0, m["end"], m["sentence"])

    def _control(self, t, m):
        if "ping" in m:
            self.link.send(wire.LOG, wire.ctrl(pong=m["ping"], at=t))
        if "stop" in m:
            self.active = False
            self.text = ""
            self.need = 0
        if m.get("did") == self.need and "done" in m:
            self.done = max(self.done or 0, m["done"])
            self.wake.set()
        if m.get("act") == self.need and "error" in m:
            self.refused = True
            self.wake.set()
        if "options" in m:
            if "units" in m["options"]:
                self.units = tuple(v - 1 for v in m["options"]["units"])
            self.link.send(wire.LOG, wire.ctrl(units=self.units))

    def frame(self, f):
        self.latest = f
        self.wake.set()

    def program(self, f):
        if not self.rgb:
            if self.index < len(self.script):
                return self.script[self.index]
            return '«done!"回放结束"»'
        if self.index <= self.count:
            pt = target(f, self.rgb, self.units)
            if self.index == self.count:
                return None if pt else '«type!"蓝区联调成功"»'
            if pt is None or (self.last and math.dist(pt, self.last) < 8):
                return None
            self.last = pt
            return f"«click!{pt[0]},{pt[1]}»"
        return '«done!"回放结束"»'

    def fresh(self, f):
        if f is None or f.n <= self.used or f.acted < self.need:
            return False
        if not self.confirming:
            return True
        return (self.done is not None and f.t >= self.done) or (self.done is None and self.refused)

    def retire_turn(self):
        self.acts.clear()
        self.need = 0
        self.confirming = False

    def scheduled_ready(self, f, t):
        return self.active

    async def turn(self, f):
        self.used = f.n
        if self.delay_ms:
            await asyncio.sleep(self.delay_ms / 1000)
        program = self.program(f)
        if program is None:
            return
        self.index += 1
        self.n += 1
        self.need = self.n
        self.done, self.refused = None, False
        self.confirming = bool(getattr(self, "desktop", None)) and program.startswith(
            ("«click!", "«double!", "«right!", "«drag!", "«key!", "«type!"))
        # Stream an incomplete prefix first. As on the model path every packet
        # carries up to two older completed actions, even when it supersedes one.
        prefix = program[:max(1, len(program) // 2)]
        packet = (self.n, f.n, False, prefix.encode())
        self.link.send(wire.TOKENS, wire.tokens(self.acts + [packet]))
        await asyncio.sleep(.008)
        self.acts.append((self.n, f.n, True, (program if self.active else prefix).encode()))
        self.link.send(wire.TOKENS, wire.tokens(self.acts))
        self.acts = self.acts[-2:]
        self.record("action", action=self.n, frame=f.n)
        if program.startswith(("«done!", "«fail!", "«answer!")):
            self.active = False

    async def run(self):
        while True:
            await self.wake.wait()
            self.wake.clear()
            f = self.latest
            if self.active and self.fresh(f):
                await self.turn(f)
