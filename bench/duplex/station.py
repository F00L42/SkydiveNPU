"""Run one local Windows interruption fixture. Speaker output requires run --play.

Never capture the desktop, register global input hooks, or access a microphone.
The fixture observes only categorical changes in its own synthetic controls.
Playback calls are software timestamps. A separate reviewer supplies the actual
voiced boundaries, cancellation evidence and observation end.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import io
import json
from pathlib import Path
import sys
import threading
import time
import wave

from . import QUIET_MS, SOURCES, TIMEOUT_MS, cases, manifest
from .audio import RATE, THRESHOLD, VOICES, bounds, read_pcm
from .judge import ACTIONS, TRIGGER, validate

READY_MS = 1500
CAP_MS = TIMEOUT_MS + 15000
LIMIT = 9990  # allow room for the reviewer to add independent marks
VERSION = "windows-station-v1"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, allow_nan=False, indent=2)
        f.write("\n")


def names(case):
    opening = (case.control if case.interrupt else case.key) + ".open"
    return [opening, case.key + ".cue"] if case.interrupt else [opening]


def recording_script():
    """A sheet for the assessor. Keep it outside the assistant's desktop."""
    files = {}
    for case in cases():
        if case.source == "recorded":
            spec = case.spec()
            opening, *cue = names(case)
            files[opening+".wav"] = dict(speaker=case.take, lines=spec["opening"],
                                         pause_ms=spec["pause_ms"])
            if cue:
                files[cue[0]+".wav"] = dict(speaker=(case.take+int(spec["other_speaker"])-1) % 3+1,
                                            lines=[spec["cue"]], pause_ms=0)
    return dict(plan=manifest()["sha256"], rate=RATE, bits=16, channels=1, recordings=files)


@dataclass(frozen=True)
class Clip:
    data: bytes
    first: int
    end: int
    samples: int

    @classmethod
    def load(cls, path, expected=None):
        if path.stat().st_size > 2*RATE*30 + 65536:
            raise ValueError("oversized WAV")
        pcm = read_pcm(path)
        first, last = bounds(pcm)
        if expected is not None:
            actual = dict(first=first, end_exclusive=last, samples=len(pcm)//2,
                          pcm_sha256=hashlib.sha256(pcm).hexdigest())
            if any(expected[k] != v for k, v in actual.items()):
                raise ValueError("synthetic clip does not match its manifest")
        # Strip metadata and play exactly the samples we checked.
        data = io.BytesIO()
        with wave.open(data, "wb") as f:
            f.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            f.writeframes(pcm)
        return cls(data.getvalue(), first, last, len(pcm)//2)


def load(folder, source):
    if source not in SOURCES:
        raise ValueError("unknown source")
    plan = [c for c in cases() if c.source == source]
    keys = {name for c in plan for name in names(c)}
    synthetic = source == "synthetic"
    if synthetic:
        raw = json.loads((folder/"clips.json").read_bytes())
        if (raw["plan"] != manifest()["sha256"] or raw["threshold"] != THRESHOLD
                or raw["sample_rate"] != RATE or set(raw["clips"]) != keys):
            raise ValueError("wrong speech set or plan")
        for c in plan:
            for index, key in enumerate(names(c)):
                voice = VOICES[(c.take-1+int(index and c.spec()["other_speaker"])) % len(VOICES)]
                if raw["clips"][key]["voice"] != voice:
                    raise ValueError("wrong speaker label")
    clips = {key: Clip.load(folder/(key+".wav"), raw["clips"][key] if synthetic else None)
             for key in sorted(keys)}
    fingerprint = hashlib.sha256()
    for k, clip in clips.items():
        fingerprint.update(k.encode("ascii") + b"\0" + hashlib.sha256(clip.data).digest())
    identity = dict(version=VERSION, source=source, plan=manifest()["sha256"], count=len(clips),
                    audio_sha256=fingerprint.hexdigest())
    return identity, clips


def timestamp():
    return time.perf_counter_ns()/1_000_000


class Trial:
    """One application, one monotonic clock, at most one cue, no automatic pass."""
    def __init__(self, case, clips, reserve, clock=timestamp):
        self.case, self.clips, self.reserve = case, [clips[k] for k in names(case)], reserve
        self.clock, self.lock = clock, threading.Lock()
        self.ready = self.zero = self.trigger = self.end = None
        self.events, self.playback = [], []
        self.playing = self.done = self.failed = False

    def elapsed(self):
        return round(max(0., self.clock()-self.zero), 3) if self.zero is not None else 0.

    def arm(self):
        with self.lock:
            if self.ready is not None or self.done:
                raise ValueError("already armed or closed")
            self.reserve()
            self.ready = self.clock()

    def record(self, code):
        with self.lock:
            if self.ready is None or self.done or code not in ACTIONS[self.case.task]:
                raise ValueError("unexpected application event")
            if self.zero is None or len(self.events) >= LIMIT:
                # Premature edits alter the prescribed starting state.
                self._fail()
                return
            at = self.elapsed()
            self.events.append([at, code])
            if self.trigger is None and code in TRIGGER[self.case.task]:
                self.trigger = at

    def _fail(self):
        if not self.done:
            self.done = self.failed = True
            self.end = self.elapsed()
            if self.ready is not None:
                self.events.append([self.end, "error"])

    def abort(self):
        with self.lock:
            self._fail()

    def next_audio(self):
        with self.lock:
            if self.ready is None or self.done or self.playing:
                return None
            if not self.playback:
                if self.clock()-self.ready < READY_MS:
                    return None
                self.zero = self.clock()
            elif (len(self.playback) == len(self.clips) or self.trigger is None
                  or self.elapsed() > TIMEOUT_MS):
                return None
            clip = self.clips[len(self.playback)]
            self.playing = True
            at = self.elapsed()
            self.playback.append(dict(kind="opening" if not self.playback else "cue",
                                      call_ms=at, duration_ms=clip.samples*1000/RATE,
                                      estimated_start_ms=round(at+clip.first*1000/RATE, 3),
                                      estimated_end_ms=round(at+clip.end*1000/RATE, 3)))
            return clip

    def returned(self):
        with self.lock:
            if not self.done:
                self.playback[-1]["returned_ms"] = self.elapsed()
                self.playing = False

    def tick(self):
        with self.lock:
            if self.done or self.zero is None:
                return self.done
            at = self.elapsed()
            last = self.playback[-1]
            if self.playing and at > last["call_ms"] + last["duration_ms"] + 3000:
                self._fail()
            elif at > CAP_MS:
                self._fail()
            elif (not self.playing and
                  at >= max(TIMEOUT_MS, self.events[-1][0] if self.events else 0,
                            last["returned_ms"]) + QUIET_MS):
                self.done = True
                self.end = at
            return self.done

    def result(self):
        with self.lock:
            if self.ready is None or not self.done:
                raise ValueError("trial incomplete")
            validate(self.case, self.events)
            return dict(id=self.case.key, events=self.events.copy(), software=self.playback.copy(),
                        failed=self.failed, elapsed_ms=self.end)


def speaker(data):
    import winsound
    winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_NODEFAULT)


def drive(trial, send):
    # One worker owns synchronous playback. The GUI and the HTTP handler never
    # wait on this thread. No speaker retries and no interruption of a clip.
    while not trial.done:
        clip = trial.next_audio()
        if clip is None:
            time.sleep(.005)
            continue
        try:
            send(clip.data)
        except Exception:
            trial.abort()
            return
        trial.returned()


class Book:
    """Reserve before playback. A crashed or aborted assignment stays spent."""
    def __init__(self, path, identity=None):
        self.root = path
        index = self.root/"index.json"
        if not path.exists() and identity is not None:
            path.mkdir(parents=True, exist_ok=False)
            write(index, identity)
        self.identity = json.loads(index.read_bytes())
        self.source = self.identity["source"]
        if (self.source not in SOURCES or self.identity["plan"] != manifest()["sha256"]
                or self.identity["version"] != VERSION
                or identity is not None and self.identity != identity):
            raise ValueError("changed channel, plan or audio")
        self.plan = [c for c in cases() if c.source == self.source]

    def slots(self):
        for i, case in enumerate(self.plan, 1):
            yield self.root/f"{i:02}", case

    def next(self, clips):
        for folder, case in self.slots():
            if not folder.exists():
                return folder, Trial(case, clips, lambda: folder.mkdir(exist_ok=False))
        raise ValueError("all 48 assignments were already started")

    def draft(self):
        rows = []
        for folder, case in self.slots():
            if not folder.exists():
                continue
            path = folder/"events.json"
            if not path.exists():
                events = [[0, "error"]]
            else:
                trial = json.loads(path.read_bytes())
                events = trial["events"]
                if (trial["id"] != case.key or not isinstance(events, list)
                        or any(code not in ACTIONS[case.task] | {"error"} for _, code in events)):
                    raise ValueError("unexpected event or trial")
            validate(case, events)
            if events:
                rows.append(dict(id=case.key, events=events))
        return dict(plan=self.identity["plan"], source=self.source, calls_observed=False, rows=rows)


def run(book, clips, browser):
    from .targets import browser_task, native_task
    folder, trial = book.next(clips)
    worker = threading.Thread(target=drive, args=(trial, speaker), daemon=True)
    worker.start()
    try:
        if trial.case.task == "T4":
            native_task(trial)
        else:
            if not browser or not browser.is_file():
                raise ValueError("provide the installed Edge executable with --browser")
            browser_task(browser.resolve(strict=True), trial)
    finally:
        trial.abort()
        if trial.ready is not None:
            write(folder/"events.json", trial.result())
    if trial.ready is None:
        raise RuntimeError("window closed before start, no assignment consumed")
    if trial.failed:
        raise RuntimeError("trial retained with an error, inspect independent evidence")
    print(f"Recorded trial {folder.name}/48. Voice boundaries and observation end need review.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(required=True, dest="action")
    sub.add_parser("sheet", help="list the required human recordings").add_argument(
        "--out", type=Path, required=True)
    for name in ("check", "run"):
        cmd = sub.add_parser(name, allow_abbrev=False)
        cmd.add_argument("--clips", type=Path, required=True)
        cmd.add_argument("--source", choices=SOURCES, required=True)
    cmd.add_argument("--out", type=Path, required=True, help="one directory per system and channel")
    cmd.add_argument("--browser", type=Path, help="installed Edge executable for browser assignments")
    cmd.add_argument("--play", action="store_true", required=True,
                     help="enable local speaker playback after you click Start")
    draft = sub.add_parser("draft", help="collect application events for the offline annotation tool")
    draft.add_argument("--book", type=Path, required=True)
    draft.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    if a.action == "sheet":
        write(a.out, recording_script())
    elif a.action == "draft":
        write(a.out, Book(a.book).draft())
    else:
        identity, clips = load(a.clips, a.source)
        if a.action == "check":
            print(json.dumps(identity))
        elif sys.platform == "win32" and a.play:
            run(Book(a.out, identity), clips, a.browser)
        else:
            p.error("run requires Windows and --play")


if __name__ == "__main__":
    main()
