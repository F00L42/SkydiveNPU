"""Replay synthetic instructions through the Windows client's AUDIO channel only."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import wave

from client.desktop import Desk
from client.escape import Escape
from client.session import Session, ms
from .trial import wait_for
from .windows.__main__ import connection


def clip(key):
    path = Path("runs/asr-synthetic") / (key + ".wav")
    with wave.open(str(path), "rb") as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
            raise ValueError("expected mono 16 kHz PCM16")
        pcm = w.readframes(w.getnframes())
        if not pcm or len(pcm) != 2 * w.getnframes():
            raise ValueError("missing PCM")
    # As in client.audio, each 20 ms buffer ends on the client clock.
    return pcm + bytes(-len(pcm) % 640 + 320 * 32)


class VoiceSession(Session):
    def __init__(self, relay, desk, folder, clips, timeout):
        super().__init__(relay, desk, out=folder / "client", timeout=timeout,
                         mic=False, task="", once=False)
        self.clips = clips
        self.observe = "081" in clips
        self.current = None
        self.heard_count = 0
        self.first_result = None

    def log(self, kind, **fields):
        # Observe the client's sanitized timing events. Do not read the
        # transcript, re-submit a SAY, or interpret any spoken keyword.
        if kind == "heard":
            self.heard_count += 1
            fields.update(previous_active=self.active)
        elif kind == "result":
            if self.heard_count == 1:
                self.first_result = fields["status"]
            elif self.heard_count == 2:
                # Session.play flushes the last acted frame before returning.
                self.ending = fields["status"]
        elif kind in {"asr_error", "server_error", "stuck"}:
            self.result = kind
        super().log(kind, **fields)

    def _begin(self, key, now):
        self.current = key
        self.start, self.sent = now, 0
        self.log("clip", clip=key, start=now, previous_active=self.active, frame=self.n-1)

    def _commands(self):
        super()._commands()
        if self.stop_time > -float("inf"):
            self.result = "stopped"
        if self.result or not self.n or self.paused or self.over.is_set() or self.cancel.is_set():
            return
        now = ms()
        if self.current is None:
            self._begin("009", now)
        if self.heard_count > len(self.clips) or (self.heard_count > 1 and self.current == "009"):
            self.result = "unexpected_utterance"
            return
        if self.current == "009" and self.heard_count == 1:
            if self.observe:
                # Already endpointed. Replace the remaining trailing silence
                # with the next recording while the first task is active.
                self._begin("081", now)
            elif self.first_result is not None:
                if self.first_result not in {"done", "answer"}:
                    self.result = "first_task_failed"
                    return
                self._begin("011", now)
        data = self.clips[self.current]
        while self.sent < len(data) and not self.cancel.is_set() and not self.over.is_set():
            end = self.start + (self.sent + 640) / 32
            if end > now:
                break
            self._audio(data[self.sent:self.sent+640], end)
            self.sent += 640


def records(path):
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def report(folder, observe):
    events = records(folder / "client/events.jsonl")
    targets = records(folder / "targets.jsonl")
    closed = events[-1]
    heard = [e for e in events if e["kind"] == "heard"]
    clips = [e for e in events if e["kind"] == "clip"]
    steps = [e for e in events if e["kind"] == "step" and e["real"]]
    hits = [e for e in targets if e["kind"] == "click" and e["hit"]]
    completed = next((e for e in targets if e["kind"] == "complete"), None)
    rows = []
    for i, event in enumerate(heard):
        last, at = event["last"], event["received"]
        until = heard[i+1]["received"] if i+1 < len(heard) else float("inf")
        actions = [s for s in steps if at <= s["started"] < until]
        rows.append(dict(heard_ms=round(at-last, 2) if last is not None else None,
                         previous_active=event["previous_active"],
                         first_input_ms=round(actions[0]["started"]-last, 2)
                         if last is not None and actions else None,
                         actions=[s["name"] for s in actions]))
    ids = [e["clip"] for e in clips]
    valid = (closed["kind"] == "closed" and closed["status"] in {"done", "answer"}
             and closed["errors"] == 0 and closed["audio_packets"] > 0
             and not any(e["kind"] in {"say", "mic", "stop", "reject"} for e in events)
             and ids == ["009", "081" if observe else "011"] and len(heard) == 2
             and all(h["last"] is not None and c["start"] < h["last"] <= h["received"]
                     for c, h in zip(clips, heard)))
    summary = dict(source="synthetic", clips=ids, status=closed["status"],
                   audio_packets=closed["audio_packets"], segments=rows,
                   hits=len(hits), typed=bool(completed), session=closed["session"])
    if observe:
        # A heard message is not a stop acknowledgement, and a model's
        # ordinary completion cannot establish when held input was released.
        summary.update(observed=valid, stop_confirmed=None,
                       active_at_second_start=clips[1]["previous_active"] if len(clips) > 1 else None,
                       old_actions_after_stop=None)
    else:
        passed = (valid and len(hits) == 1 and hits[0]["first"]
                  and heard[0]["received"] <= hits[0]["at"] < clips[1]["start"]
                  and completed is not None and completed["typed"] and completed["first"] == 1
                  and heard[1]["received"] <= completed["at"]
                  and "click" in rows[0]["actions"] and "type" not in rows[0]["actions"]
                  and "type" in rows[1]["actions"])
        summary.update(passed=passed)
    return summary


def run(args):
    from client.panel import demo_owner, user
    ids = ["009", "081" if args.stop else "011"]
    clips = {key: clip(key) for key in ids}
    folder = args.out or Path("runs") / time.strftime("voice-%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=False)
    print("Synthetic AUDIO only. Physical Esc stops input.", folder, flush=True)
    with connection(args) as relay:
        # The disposable window needs neither the relay address nor its key.
        env = {k: v for k, v in os.environ.items() if k != "LIVE_KEY"}
        window = subprocess.Popen([sys.executable, "-m", "bench.targets", "--out", str(folder),
                                   "--seed", "247", "--count", str(args.count), "--blind-entry"], env=env)
        hwnd = None
        try:
            hwnd = int(wait_for(folder / "hwnd", window))
            if not hwnd or not demo_owner(hwnd, window.pid):
                raise RuntimeError("target window mismatch")
            desk = Desk(hwnd)
            desk.activate()
            s = VoiceSession(relay, desk, folder, clips, args.timeout)
            with Escape(s.stop):
                s.run()
            time.sleep(.35)
            result = report(folder, args.stop)
            (folder / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
            print(json.dumps(result), flush=True)
            return 0 if result["observed" if args.stop else "passed"] else 1
        finally:
            if window.poll() is None and hwnd and demo_owner(hwnd, window.pid):
                user.PostMessageW(hwnd, 0x10, 0, 0)
                try:
                    window.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            if window.poll() is None:
                window.terminate()
                window.wait(timeout=5)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    destination = p.add_mutually_exclusive_group(required=True)
    destination.add_argument("--server", help="managed gateway, e.g. 910b3")
    destination.add_argument("--relay", help="private HOST:PORT with LIVE_KEY already set")
    p.add_argument("--count", type=int, default=1, choices=[1])
    p.add_argument("--stop", action="store_true", help="observe a voice interruption instead of typing")
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--out", type=Path, help="new output directory")
    p.set_defaults(manual=False)
    args = p.parse_args(argv)
    if args.timeout <= 0:
        p.error("--timeout must be positive")
    if args.relay and not os.environ.get("LIVE_KEY", "").strip():
        p.error("set LIVE_KEY for --relay")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
