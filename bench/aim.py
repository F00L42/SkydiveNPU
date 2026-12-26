"""Measure model-only Aim Trainer runs on Windows. No DOM, browser automation or target finding.

  python -m bench.aim --server 910b3 --out runs/aim-01
  python -m bench.aim --score runs/aim-01

The initial click starts the clock. A hit is an actual left-button press followed
by a changed visible "Remaining" counter (or the final score card). No result is
saved on the site. The benchmark does not identify targets or feed its decisions
to the model. The timing clock and mouse positions are local to the client.
"""
import argparse
import hashlib
import json
import math
import os
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from client.desktop import Desk, Hands, Interrupted
from client.session import Session, ms

URL = "https://humanbenchmark.com/tests/aim"
TASK = ("只在 Aim Trainer 的蓝色游戏区域内操作。点击圆靶开始，随后尽快逐个单击每个新出现的圆靶，"
        "一次只发一次左键单击。完成 30 个目标出现成绩后立即停止。不要操作任何菜单或按钮，"
        "不要登录、保存或提交成绩。")
TARGETS, ROUNDS, LIMIT = 30, 5, 10_000


def board(image):
    """Find the broad blue game surface. Never search the surface for a target."""
    r, g, b = image.transpose(2, 0, 1)
    mask = (r < 95) & (g > 92) & (g < 165) & (b > 155) & (b < 243)
    rows = mask.mean(axis=1) > .55
    edges = np.flatnonzero(np.diff(np.r_[False, rows, False]))
    ranges = [(start.item(), stop.item()) for start, stop in edges.reshape(-1, 2)
              if stop - start >= max(140, .28 * image.shape[0])]
    if len(ranges) != 1:
        return None
    start, stop = ranges[0]
    h = stop - start
    if not 1.35 <= image.shape[1] / h <= 4.8:
        return None
    return start, stop


def visual(image, bounds):
    """Classify a rendered screen and fingerprint just the fixed top counter."""
    top, bottom = bounds
    area = image[top:bottom]
    h, w, _ = area.shape

    def strip(y0, y1, half):
        x = round(h * half)
        return area[round(h * y0):round(h * y1), w//2 - x:w//2 + x]

    ink = strip(.03, .11, .24)[:, :, 0] > 162
    r, g, b = strip(.68, .91, .42).transpose(2, 0, 1)
    yellow = (r > 202) & (g > 142) & (b < 146)
    if yellow.sum() > h * h * .004:
        return "result", ink
    if ink.sum() >= max(4, h * h * .00014):
        return "playing", ink
    heading = strip(.16, .39, .48)[:, :, 0] > 165
    caption = strip(.61, .8, .4)[:, :, 0] > 140
    if heading.sum() > h * h * .008 and caption.sum() > h * h * .002:
        return "start", ink
    return "unknown", ink


class Judge:
    """Passive observer. Only transition times and actual click positions leave memory."""
    def __init__(self, number):
        self.number = number
        self.bounds = self.counter = self.anchor = self.armed = None
        self.status = None
        self.phase = "waiting"
        self.attempts = []
        self.intervals = []
        self.clicks = []
        self.seen = set()

    def fail(self, why):
        if self.status is None:
            self.status = why

    def tick(self, now):
        if self.status is not None or self.armed is None:
            return
        if now - self.anchor > LIMIT:
            self.fail("start_timeout" if self.phase == "start" else "target_timeout")

    def click(self, x, y, at, action, source, pixels=None, point=None):
        """Button-down accepted by SendInput. Pixel coordinates relative to the window."""
        if self.status is not None:
            return
        self.tick(at)
        if self.status is not None:
            return
        row = dict(x=int(x), y=int(y), down_ms=at, action=action, frame=source,
                   target=0 if self.phase == "start" else len(self.intervals) + 1)
        if pixels is not None:
            # Evaluate a small patch UNDER the actual press after SendInput.
            # No search for other possible locations and no feedback to the model.
            px, py = point
            radius = max(3, round((self.bounds[1] - self.bounds[0]) * .035))
            patch = pixels[max(0, py-radius):py+radius+1, max(0, px-radius):px+radius+1]
            row["local_contrast"] = int(np.count_nonzero(patch[:, :, 0] > 95))
        self.clicks.append(row)
        self.attempts.append(row)

    def observe(self, image, at):
        if self.status is not None:
            return
        region = board(image)
        if not region:
            if self.armed is not None:
                self.fail("game_surface_lost")
            return
        kind, ink = visual(image, region)
        if self.armed is None:
            if kind == "start":
                self.armed = self.anchor = at
                self.bounds = region
                self.phase = "start"
            return
        if region != self.bounds:
            self.fail("game_surface_moved")
            return
        if kind == "unknown":
            self.fail("unrecognized_screen")
            return
        if kind == "start":
            if self.phase != "start":
                self.fail("unexpected_reset")
            return
        if kind == "playing" and self.counter is not None:
            h = region[1] - region[0]
            delta = int(np.count_nonzero(ink ^ self.counter))
            if delta < max(4, round(h * h * .0001)):
                return
        if not self.attempts:
            self.fail("unattributed_transition")
            return
        # A visible countdown change must be a new state, never a repeat.
        digest = hashlib.sha256(np.packbits(ink).tobytes()).hexdigest()
        if kind == "playing" and digest in self.seen:
            self.fail("repeated_counter")
            return
        if kind == "result" and len(self.intervals) != TARGETS - 1:
            self.fail("early_result")
            return
        hit = self.attempts[-1]
        if hit.get("local_contrast") == 0:
            self.fail("unconfirmed_click_location")
            return
        delta = hit["down_ms"] - self.anchor
        if delta < 0 or delta > LIMIT:
            self.fail("target_timeout")
            return
        hit.update(confirmed_ms=at, counter=digest, first=len(self.attempts) == 1)
        if self.phase == "playing":
            self.intervals.append(delta)
        self.anchor = hit["down_ms"]
        self.attempts.clear()
        self.counter = ink
        self.seen.add(digest)
        self.phase = kind
        if kind == "result":
            self.status = "complete"
        elif len(self.intervals) >= TARGETS:
            self.fail("missing_result")

    def result(self):
        return dict(round=self.number, warmup=self.number == 0, status=self.status or "incomplete",
                    intervals_ms=self.intervals, clicks=self.clicks, surface=self.bounds,
                    first=sum(c.get("first", False) for c in self.clicks if c["target"]))


def summary(rows):
    indices = [row["round"] for row in rows]
    if indices != list(range(len(rows))) or len(rows) > ROUNDS + 1:
        raise ValueError("Round order or count invalid")
    measured = rows[1:]
    intervals = [v for row in measured for v in row["intervals_ms"]]
    first = sum(row["first"] for row in measured)
    avg = sum(intervals) / len(intervals) if intervals else None
    p95 = sorted(intervals)[math.ceil(len(intervals) * .95) - 1] if intervals else None
    complete = (len(rows) == ROUNDS + 1 and all(
        row["status"] == "complete" and len(row["intervals_ms"]) == TARGETS
        and all(0 <= v <= LIMIT for v in row["intervals_ms"])
        and 0 <= row["first"] <= TARGETS for row in rows))
    silent = bool(rows) and all(row.get("mic_active") and not row.get("heard") for row in rows)
    meets = complete and avg <= 650 and p95 <= 1000 and first >= 147
    return dict(warmup=rows[0]["status"] if rows else None,
                rounds=[r["status"] for r in measured], intervals=len(intervals),
                mean_ms=avg, p95_ms=p95, first_hits=first, complete=complete,
                silent_mic_client=silent,
                meets_click_thresholds=meets, meets_client_conditions=meets and silent,
                server_asr_verification_required=True)


class AimHands(Hands):
    """Allow unmodified model clicks on the game surface only. Never redirect a miss."""
    def __init__(self, session):
        super().__init__(session.desk, session.cancel)
        self.session = session

    def refuse(self, why):
        self.session.judge.fail(why)
        self.session.result = "assessment_stopped"
        raise Interrupted

    def perform(self, step, view, units):
        if self.session.judge.status is not None:
            raise Interrupted
        if step[0] != "event" or step[1] not in {"click", "noop", "done", "answer", "fail"} or step[3]:
            self.refuse("non_click_instruction")
        if step[1] == "click":
            if not self.session.judge.bounds:
                self.refuse("no_game_surface")
            # Only one click per freshly captured frame. On the result transition
            # no further button (including Save score) may be pressed.
            if self.session.clicked_frame == self.session.n:
                self.refuse("multiple_clicks_without_frame")
            self.session.clicked_frame = self.session.n
        super().perform(step, view, units)

    def _button(self, flag, down):
        if not down:
            return super()._button(flag, down)
        judge, view = self.session.judge, self.view
        x, y = self.desk.pointer()
        l, t, w, h = view.box
        left, offset, cw, ch = view.content
        x_image = round((x - l) * (cw - 1) / max(1, w - 1))
        y_image = round((y - t) * (ch - 1) / max(1, h - 1))
        top, bottom = judge.bounds
        if not (0 <= x - l < w and top <= y_image < bottom):
            self.refuse("outside_game_surface")
        if len(judge.intervals) == TARGETS - 1 and judge.attempts:
            # A late result card must never receive a retry intended for the last
            # target. Inspect only the page state before allowing that retry.
            current, updated = self.desk.capture()
            if view != updated:
                self.refuse("geometry_changed")
            judge.observe(current[offset:offset+ch, left:left+cw], ms())
        judge.tick(ms())
        if judge.status:
            self.refuse(judge.status)
        if self.desk.pointer() != (x, y):
            self.refuse("external_pointer_motion")
        super()._button(flag, True)
        n = self.session.acted + 1
        judge.click(x - l, y - t, ms(), n, self.session.acts[n].frame,
                    self.session.previous, (left + x_image, offset + y_image))


class AimSession(Session):
    def __init__(self, *args, judge, **kwargs):
        super().__init__(*args, once=True, notify=self.notice, **kwargs)
        self.judge = judge
        self.hands = AimHands(self)
        self.clicked_frame = self.geometry = self.ready_at = None
        self.heard = self.mic_active = False

    def notice(self, kind, **fields):
        if kind == "ready" and self.ready_at is None:
            self.ready_at = ms()
        if kind in {"words", "heard"}:
            self.heard = True
        if kind in {"asr_error", "mic_error"}:
            self.mic_active = False
        elif kind == "mic" and fields["enabled"]:
            self.mic_active = True
        if kind == "paused" and self.judge.armed is not None:
            self.judge.fail("focus_lost")

    def _commands(self):
        super()._commands()
        if self.ready_at and self.judge.armed is None and ms() - self.ready_at > 15_000:
            self.judge.fail("start_screen_not_recognized")
        self.judge.tick(ms())
        if self.judge.status is not None:
            self.result = "assessment_stopped"

    def _capture(self):
        if not super()._capture():
            return False
        view = self.last_view
        if self.geometry is None:
            self.geometry = view
        elif self.geometry != view:
            self.judge.fail("geometry_changed")
        l, t, w, h = view.content
        was_ready = self.judge.armed is not None
        self.judge.observe(self.previous[t:t+h, l:l+w], ms())
        if not was_ready and self.judge.armed is not None:
            self.say(TASK)
        if self.judge.status is not None:
            self.result = "assessment_stopped"
        return True


@contextmanager
def edge(env, abort):
    """One new, signed-out Edge profile per round. No interaction with existing tabs."""
    from client.desktop import pid, user
    from .windows.runner import title, windows, rect
    if Path(env["browser"]).name.lower() != "msedge.exe":
        raise RuntimeError("Edge required")
    with tempfile.TemporaryDirectory(prefix="skydive-aim-", ignore_cleanup_errors=True) as profile:
        before = windows("browser")
        command = [env["browser"], "--user-data-dir=" + profile, "--inprivate", "--no-first-run",
                   "--no-default-browser-check", "--disable-background-mode", "--disable-sync",
                   "--force-device-scale-factor=1", "--lang=en-US", "--app=" + URL]
        proc = subprocess.Popen(command, env={k:v for k,v in os.environ.items() if k != "LIVE_KEY"})
        hwnd = None
        try:
            until = ms() + 30_000
            while ms() < until and not abort.is_set():
                candidates = [h for h in windows("browser") - before
                              if pid(h) == proc.pid and "aim trainer" in title(h).lower()]
                if len(candidates) == 1:
                    hwnd = candidates[0]
                    break
                if proc.poll() is not None:
                    break
                time.sleep(.1)
            if hwnd is None:
                raise TimeoutError("Edge could not start the private test window")
            w, h = env["browser_outer"]
            user.MoveWindow(hwnd, 34, 28, w, h, True)
            user.SetForegroundWindow(hwnd)
            time.sleep(.5)
            if user.GetForegroundWindow() != hwnd or rect(hwnd)[2:] != [w, h]:
                raise RuntimeError("Test window not in foreground or unexpected size")
            yield hwnd
        finally:
            for h in windows("browser") - before:
                if pid(h) == proc.pid:
                    user.PostMessageW(h, 0x10, 0, 0)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=3)


def run(args):
    from client.escape import Escape
    from .windows.runner import environment
    from .windows.judge import save_new
    from .windows.__main__ import connection
    env = environment(args.edge)
    args.out.mkdir(parents=True, exist_ok=False)
    save_new(args.out / "plan.json", dict(env, url=URL, task=TASK, mic=args.mic,
             warmup=1, measured=ROUNDS, targets=TARGETS, target_timeout_ms=LIMIT,
             device_scale_factor=1, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()))
    abort = threading.Event()
    active = [None]

    def escape():
        abort.set()
        current = active[0]
        if current:
            current.stop()

    rows = []
    with connection(args) as relay, Escape(escape), (args.out / "rounds.jsonl").open("x", encoding="utf8") as log:
        for i in range(ROUNDS + 1):
            if abort.is_set():
                break
            judge = Judge(i)
            session = None
            try:
                with edge(env, abort) as hwnd:
                    if abort.is_set():
                        break
                    session = AimSession(relay, Desk(hwnd, env["frame"]), mic=args.mic,
                                         out=args.out / f"round-{i}", timeout=340, judge=judge)
                    active[0] = session
                    terminal = session.run()
                    judge.fail("interrupted" if abort.is_set() else "client_" + terminal)
            except (OSError, RuntimeError, ValueError) as error:
                judge.fail(type(error).__name__)
            finally:
                active[0] = None
            row = judge.result()
            if session:
                row.update(session=session.id, mic_active=session.mic_active and session.pieces > 0,
                           heard=session.heard, audio_packets=session.pieces, errors=session.errors)
                if view := session.geometry:
                    row.update(box=view.box, dpi=view.dpi, content=view.content)
            rows.append(row)
            log.write(json.dumps(row) + "\n")
            log.flush()
            print("warmup" if not i else f"round {i}", row["status"], len(row["intervals_ms"]), flush=True)
    report = summary(rows)
    save_new(args.out / "summary.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--score", type=Path, help="re-score an existing directory, offline")
    options.add_argument("--out", type=Path, help="new directory, run the actual benchmark")
    destination = parser.add_mutually_exclusive_group()
    destination.add_argument("--server", help="blue-zone gateway, e.g. 910b3")
    destination.add_argument("--relay", help="private endpoint with LIVE_KEY already set")
    parser.add_argument("--edge", type=Path)
    parser.add_argument("--mic", action=argparse.BooleanOptionalAction, default=True,
                        help="enable real microphone for silent listening (default on)")
    args = parser.parse_args()
    if args.score:
        rows = (args.score / "rounds.jsonl").read_text("utf8").splitlines()
        report = summary([json.loads(r) for r in rows])
    else:
        if not args.server and not (args.relay and os.environ.get("LIVE_KEY", "").strip()):
            parser.error("provide --server or --relay with LIVE_KEY")
        args.manual = False
        report = run(args)
    print(json.dumps(report, indent=2))
    return 0 if report["meets_client_conditions"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
