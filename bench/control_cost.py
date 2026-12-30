"""Time local session commands on two OS threads with synthetic screen and sink.

The clock starts at the Python session API. This does not measure human reaction,
an OS keyboard hook, a real capture or key release, transport, ASR or inference.
The sink immediately returns the request-fifo-v1 retirement boundary.
"""
import argparse
import json
import math
from pathlib import Path
import platform
import queue
import random
import statistics
import threading
import time

import numpy as np

from client.desktop import View
from client.session import Session, ms, wire


class Fixture:
    size = 128, 96
    hwnd = 1
    view = View((0, 0, *size), size, hwnd)

    def __init__(self):
        self.pixels = np.zeros((96, 128, 3), np.uint8)
        self.events = queue.Queue()
        self.session = Session("", self)
        self.session.hands = self.session.link = self
        self.session.request_fifo = True
        self.ticks = self.pings = self.frames = self.checks = 0
        commands = self.session._commands

        def count():
            self.ticks += 1
            commands()

        self.session._commands = count

    def capture(self):
        return self.pixels, self.view

    def input_ready(self):
        self.checks += 1
        return True

    def pointer(self):
        return 0, 0

    def waiting(self):
        return False

    def drop(self):
        self.events.put(("drop", ms()))

    def send(self, kind, data):
        if kind == wire.FRAME:
            self.frames += 1
        elif kind == wire.CTRL:
            stamp = ms()
            msg = json.loads(data)
            if "say" in msg:
                self.events.put(("say", stamp))
            if "ping" in msg:
                self.pings += 1
            if "stop" in msg:
                self.events.put(("stop", stamp))
                s = self.session
                s.incoming.put((wire.LOG, wire.ctrl(retired=s.epoch, through_action=0), ms()))
                if hasattr(s, "changed"):
                    s.changed.set()

    def event(self, expected, start):
        name, stamp = self.events.get(timeout=3)
        if name != expected or stamp < start:
            raise AssertionError(f"Expected {expected}, got {name}")
        return stamp - start

    def observe(self, seconds):
        start = self.ticks, self.frames, self.pings, self.checks, ms()
        time.sleep(seconds)
        duration = (ms() - start[-1]) / 1000
        return dict(duration_s=round(duration, 3), session_iterations=self.ticks-start[0],
                    frames=self.frames-start[1], pings=self.pings-start[2], desktop_checks=self.checks-start[3],
                    iterations_per_s=round((self.ticks-start[0])/duration, 2))


def stats(values):
    return dict(n=len(values), median=round(statistics.median(values), 3),
                p95=round(sorted(values)[math.ceil(len(values)*.95)-1], 3),
                worst=round(max(values), 3))


def run(repeat, idle_s):
    fixture = Fixture()
    session = fixture.session
    rng = random.Random(2901)
    worker = threading.Thread(target=session.play, name="session-dry-run", daemon=True)
    worker.start()
    try:
        time.sleep(2.6)  # also let a stable, muted desktop reach steady state
        live = fixture.observe(idle_s)
        times = {key: [] for key in ("send_text", "stop_drop", "stop_ctrl", "pause_drop", "pause_ctrl")}
        for _ in range(repeat):
            for name, press in (("stop", session.stop), ("pause", session.suspend)):
                time.sleep(rng.uniform(.001, .011))
                start = ms()
                session.say("synthetic")
                times["send_text"].append(fixture.event("say", start))
                time.sleep(rng.uniform(.001, .011))
                start = ms()
                press()
                times[name + "_drop"].append(fixture.event("drop", start))
                times[name + "_ctrl"].append(fixture.event("stop", start))
        time.sleep(.2)
        paused = fixture.observe(idle_s)
        if paused["frames"] or not session.suspended.is_set() or not fixture.events.empty():
            raise AssertionError("Unexpected work after pause")
        return dict(mode="Session.play, virtual 128x96, simulated input release and link, no NPU",
                    system=platform.system(), python=platform.python_version(),
                    times_ms={k: stats(v) for k, v in times.items()}, shared_idle=live, paused=paused)
    finally:
        session.close()
        worker.join(3)
        if worker.is_alive():
            raise RuntimeError("Session did not close")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=240)
    parser.add_argument("--idle-s", type=int, default=10)
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    if a.repeat < 1 or a.idle_s < 1 or a.out.exists():
        parser.error("Use positive repetitions and idle seconds, and a fresh output")
    result = run(a.repeat, a.idle_s)
    with a.out.open("x", encoding="utf8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
