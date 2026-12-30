"""Press pause or submit text while a synthetic WinMM call is blocked.

Run under bench.offline_compare for the matching old and current sessions.
No device DLL, real keyboard, microphone, application, network or inference.
"""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import threading
from unittest.mock import Mock, patch

from bench.control_cost import Fixture, ms, stats
from client import audio

STALL_MS = 160
CASES = ("open-pause", "start-pause", "reset-pause", "open-text")


class Driver:
    """Stand in for the WinMM API. Do not complete or read any PCM buffers."""

    def __init__(self, phase):
        self.phase = phase
        self.blocked = threading.Event()
        self.resume = threading.Event()
        self.closed = threading.Event()
        self.live = threading.Event()
        self.began = self.end = None
        self.api = Mock(spec=["waveIn"+name for name in (
            "Open", "Start", "Reset", "Close", "PrepareHeader", "UnprepareHeader", "AddBuffer")])
        for name in ("Open", "Start", "Reset", "Close"):
            fn = getattr(self.api, "waveIn"+name)
            fn.side_effect = lambda *args, name=name: self.invoke(name.lower(), *args)
        for name in ("PrepareHeader", "UnprepareHeader", "AddBuffer"):
            getattr(self.api, "waveIn"+name).return_value = 0

    def invoke(self, name, *args):
        if name == "open" and args[-1]:
            return 8  # NOTSUPPORTED. Same fallback path as the old release.
        if name == self.phase:
            self.began = ms()
            self.blocked.set()
            if not self.resume.wait(timeout=4):
                raise TimeoutError("fixture did not release simulated driver")
            self.end = ms()
        if name == "open":
            args[0]._obj.value = 42
        if name == "close":
            self.closed.set()
        return 0

    def load(self, name, **kwargs):
        if name != "winmm":
            raise AssertionError("Unexpected DLL")
        return self.api

    def notice(self, event, **values):
        if event == "mic" and values.get("enabled"):
            self.live.set()

    def install(self, stack):
        stack.enter_context(patch.object(audio.C, "WinDLL", self.load, create=True))
        # Use the supported no-callback path in both versions.
        stack.enter_context(patch.object(audio, "BufferSignal", lambda: Mock(handle=1), create=True))


def trial(case):
    phase, command = case.split("-")
    f = Fixture()
    s = f.session
    d = Driver(phase)
    s.notify = d.notice
    loop = threading.Thread(target=s.play, daemon=True)
    with ExitStack() as stack:
        d.install(stack)
        loop.start()
        timer = None
        try:
            s.listen(True)
            if phase == "reset":
                if not d.live.wait(2):
                    raise TimeoutError("input did not start")
                owner = s.mic
                s.listen(False)
            if not d.blocked.wait(2):
                raise TimeoutError("did not reach blocked call")
            if phase != "reset":
                owner = s.mic
            timer = threading.Timer(STALL_MS/1000, d.resume.set)
            timer.start()
            start = ms()
            if command == "pause":
                s.suspend()
                f.event("drop", start)
                elapsed = f.event("stop", start)
            else:
                s.say("synthetic")
                elapsed = f.event("say", start)
            before = not d.resume.is_set()
            if not d.resume.wait(2):
                raise TimeoutError("timer failed")
        finally:
            d.resume.set()
            if timer:
                timer.join()
            s.close()
            loop.join(timeout=3)
            if s.mic and not loop.is_alive():
                s._microphone(False)
        if loop.is_alive() or not d.closed.wait(2):
            raise TimeoutError("unreaped session or driver")
        if owner.worker:
            owner.worker.join(timeout=2)
        if s.pieces or d.api.waveInClose.call_count != 1 or (owner.worker and owner.worker.is_alive()):
            raise RuntimeError("unexpected PCM or device lifetime")
        return elapsed, before, d.end-d.began, d.api.waveInStart.call_count


def measure(repeat):
    results = {}
    for case in CASES:
        latency, before, stall, starts = zip(*(trial(case) for _ in range(repeat)))
        results[case] = dict(response_ms=stats(latency), held_ms=stats(stall),
                             responded_while_blocked=sum(before), driver_starts=sum(starts))
    return dict(mode="Session.play with a blocked fake WinMM API and virtual input",
                repeat=repeat, stall_ms=STALL_MS, results=results)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--repeat", type=int, default=24)
    a = p.parse_args()
    if a.repeat < 1 or a.out.exists():
        p.error("Use a new output file and a positive repetition count")
    result = measure(a.repeat)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("x", encoding="utf8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(json.dumps(result), flush=True)
