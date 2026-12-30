"""One synthetic desktop per process. Use Skydive.exe --bench-plan PLAN.json.

The plan specifies slot (1..8), a fresh out directory, and optionally go (a
shared JSON file atomically created with {"at": UNIX_SECONDS} once all clients
write ready.json), rounds, sync_rounds (repeat with ready-2.json/go-2.json,
etc.), timeout (seconds per round), wav (16 kHz mono PCM16),
expect (required substring of ASR), task (text mode), stop_ms and server.
shift_ms moves all targets once during speech to test stale visual prefill.
rotate cycles all text, all WAV, odd WAV, even WAV for the local team soak.
No window, input injection, keyboard hook or microphone is used here.
"""
import json
import math
import os
from pathlib import Path
import time
from types import SimpleNamespace
import wave

from PIL import Image, ImageDraw, ImageFont

from client.__main__ import run_session
from client.capture import CaptureWorker
from client.desktop import DRAW, ENDINGS, View, points
from client.session import Session, ms
from deploy import blue


LABELS = ("苹果", "香蕉", "西瓜", "蓝莓", "葡萄", "草莓", "柠檬", "芒果", "樱桃")
COLORS = ("#c63b46", "#b47900", "#087e50", "#2460cb", "#7a47b6",
          "#be356d", "#647900", "#a9500e", "#952935")
GRID = tuple((94+375*i, 150+150*j, 436+375*i, 278+150*j)
             for j in range(3) for i in range(3))
BOXES = ((94, 175, 436, 343), (469, 175, 811, 343), (844, 175, 1186, 343),
         (282, 379, 624, 547), (657, 379, 999, 547))


def publish(path, data):
    temp = path.with_suffix(".tmp")
    with temp.open("x", encoding="utf8") as stream:
        json.dump(data, stream, allow_nan=False, indent=2)
    temp.replace(path)


def clip(path):
    with wave.open(str(path), "rb") as w:
        if ((w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2)
                or not 0 < w.getnframes() <= 16000 * 60):
            raise ValueError("Expected 16 kHz mono PCM16 up to 60 seconds")
        data = w.readframes(w.getnframes())
        if len(data) != w.getnframes() * 2:
            raise ValueError("Incomplete WAV")
    # Preserve the original duration separately from the VAD flush.
    return data + bytes(-len(data) % 640 + 32000), len(data) / 32


def voice_round(slot, number):
    """Each four-round cycle exercises both modes twice on every installation."""
    return (False, True, slot % 2 == 1, slot % 2 == 0)[(number-1) % 4]


class Surface:
    """Synthetic BGRX frames. Never instantiate a desktop grabber."""
    def grab(self, view, cancelled):
        return SimpleNamespace(raw=bytearray(self.raw), size=view.size)

    def close(self):
        self.raw = b""


class Board:
    size = 1280, 736
    hwnd = 1  # Select restricted-window prompting and a zero animation delay.

    def __init__(self, slot, large=False):
        self.boxes = GRID if large or slot > 5 else BOXES
        self.target = slot - 1
        self.view = View((0, 0, *self.size), self.size, slot)
        self.surface = Surface()
        self.video = CaptureWorker(lambda surface=self.surface: surface)
        fonts = Path(os.environ["SystemRoot"]) / "Fonts"
        font = next(p for p in (fonts / "msyhbd.ttc", fonts / "msyh.ttc",
                                fonts / "simhei.ttf", fonts / "simsun.ttc") if p.is_file())
        self.big = ImageFont.truetype(str(font), 62)
        self.small = ImageFont.truetype(str(font), 36)
        self.reset(1)

    def reset(self, number):
        # A different desktop shifts every fruit. Both a swapped command and
        # coordinates based on another client's image miss the intended target.
        # An odd number of tiles makes both the label and its location unique.
        count = len(self.boxes)
        self.order = [(i - self.target - number + 1) % count for i in range(count)]
        self.xy = (42, 50)
        self.actions = []
        self.draw(None)

    def draw(self, selected):
        image = Image.new("RGB", self.size, "#f1f5fb")
        ink = ImageDraw.Draw(image)
        ink.text((94, 66), f"水果选择     ·     {self.target + 1:02}", "#1f3149", self.small)
        for fruit, box in zip(self.order, self.boxes):
            x, y, right, bottom = box
            color, active = COLORS[fruit], selected == fruit
            ink.rounded_rectangle(box, 22, color if active else "white", color, 5)
            ink.text(((x + right) // 2, (y + bottom) // 2), LABELS[fruit],
                     "white" if active else color, self.big, anchor="mm")
        title = "尚未选择" if selected is None else "已选择　" + LABELS[selected]
        ink.text((640, 633), title, "#1f3149", self.small, anchor="mm")
        self.surface.raw = image.tobytes("raw", "BGRX")

    def pointer(self):
        return self.xy

    def current(self):
        return self.view

    def close(self):
        self.video.close()

    def drop(self):
        pass

    def perform(self, step, view, units):
        coords = points(step, view, units)
        name = "type" if step[0] == "text" else step[1]
        if name in DRAW | ENDINGS | {"noop", "pause"}:
            return
        if coords:
            self.xy = coords[0]
        if name == "move":
            return
        x, y = self.xy
        button = next((fruit for fruit, (l, t, r, b) in zip(self.order, self.boxes)
                       if l <= x <= r and t <= y <= b), None)
        click = name in {"click", "double", "triple"}
        hit = click and button == self.target and not step[3]
        for _ in range({"double": 2, "triple": 3}.get(name, 1)):
            self.actions.append((ms(), name, click, hit, button if click else None))
        if click and button is not None:
            self.draw(button)


class Probe(Session):
    def __init__(self, plan, out):
        board = Board(plan["slot"], plan.get("large", False))
        super().__init__("", board, out=out, notify=self.observe)
        self.hands = board  # Never dispatch an action to the Windows Hands.
        self.plan = plan
        self.count = plan.get("rounds", 1)
        self.limit = 1000 * float(plan.get("timeout", 60))
        self.stop_ms = plan.get("stop_ms")
        self.rotate = plan.get("rotate", False)
        if type(self.rotate) is not bool or (self.rotate and (
                not plan.get("sync_rounds") or not plan.get("go") or not plan.get("wav")
                or self.stop_ms is not None or plan.get("shift_ms") is not None)):
            raise ValueError("Rotation requires synchronized rounds and a WAV, no stop or shift")
        max_rounds = 800 if self.rotate else 20
        if (type(self.count) is not int or not 1 <= self.count <= max_rounds or not 0 < self.limit <= 600000
                or self.stop_ms is not None and (self.count != 1 or not 0 < self.stop_ms < self.limit)):
            raise ValueError("Invalid rounds, timeout or stop_ms")
        label = LABELS[board.target]
        self.task = plan.get("task", f"请点击{label}按钮，只点击一次。")
        self.expect = "".join(plan.get("expect", label).split())
        self.clip = clip(plan["wav"]) if plan.get("wav") else (None, None)
        self.shift_ms = plan.get("shift_ms")
        if self.shift_ms is not None and (self.clip[0] is None or type(self.shift_ms) is not int
                                          or not 0 < self.shift_ms < self.clip[1]):
            raise ValueError("shift_ms must fall within the speech clip")
        self.ready_at = self.go_at = self.begin = self.finish = None
        self.rows = []
        self.reset_metrics()

    def reset_metrics(self):
        voice = not self.rotate or voice_round(self.plan["slot"], len(self.rows)+1)
        self.data, self.audio_ms = self.clip if voice else (None, None)
        self.shifted = None
        self.begin = self.finish = self.outcome = self.heard_at = self.last = None
        self.start_at = self.stop_at = self.sent_at = None
        self.matches = []
        self.sent = 0
        self.retired_at = None
        self.after_stop = 0

    def barrier(self):
        number = len(self.rows) + 1
        self.barrier_at = time.time()
        suffix = f"-{number}" if number > 1 else ""
        self.go_at = self.wall_go_at = None
        self.go = Path(self.plan["go"]) if self.plan.get("go") else None
        if suffix:
            self.go = self.go.with_name(f"go{suffix}.json")
        publish(self.out / f"ready{suffix}.json",
                dict(ready_at=self.barrier_at, slot=self.plan["slot"], round=number))

    def observe(self, event, **d):
        if event == "ready" and self.ready_at is None:
            self.barrier()
            self.ready_at = self.barrier_at
        elif event == "sent":
            self.sent_at = ms()
        elif event == "heard":
            text = "".join(d["text"].split())
            self.matches.append(bool(self.expect and self.expect in text)
                                and not any(k in text for k in LABELS if k not in self.expect))
            if self.heard_at is None:
                self.heard_at = d["received"]
        elif event == "result":
            self.outcome, self.finish, self.final_frame = d["status"], ms(), self.n
            if self.outcome != "done" or len(self.rows) + 1 == self.count:
                self.ending = self.outcome  # Session.play flushes the final frame.
        elif event == "stopped" and self.request_fifo and self.stop_at is not None:
            # Observe the peer's retirement boundary, not just a local button press.
            return
        elif event in ("stopped", "asr_error", "server_error", "stuck"):
            self.result = event

    def log(self, kind, **fields):
        if kind == "heard" and self.last is None:
            self.last = fields.get("last")
        if self.stop_at is not None:
            if kind == "retired":
                self.retired_at = ms()
            elif kind == "step" and fields.get("real"):
                self.after_stop += 1
        super().log(kind, **fields)

    def _commands(self):
        super()._commands()
        if self.result or self.over.is_set() or self.ready_at is None:
            return
        now = ms()
        if self.begin is None:
            if time.time() - self.barrier_at > self.limit / 1000:
                self.result = "barrier_timeout"
                return
            if self.go_at is None:
                if self.go:
                    try:
                        at = json.loads(self.go.read_text("utf-8-sig"))["at"]
                    except (FileNotFoundError, PermissionError):
                        # Windows can briefly deny a read while the coordinator
                        # renames the signal. Retry on the next session tick,
                        # bounded by the barrier deadline above.
                        return
                    if not math.isfinite(at) or at < self.barrier_at:
                        raise ValueError("Invalid or stale barrier")
                    self.wall_go_at = at
                    self.go_at = now + (at - time.time()) * 1000
                else:
                    self.go_at = now
            # The participants use a shared wall-clock timestamp. On Windows
            # it can tick more slowly than the monotonic session timer.
            if now < self.go_at or not self.n or (
                    self.wall_go_at is not None and time.time() < self.wall_go_at):
                return
            self.begin, self.start_at = now, time.time()
            self.log("bench_start", number=len(self.rows) + 1, wall=self.start_at)
            if self.data is None:
                self.say(self.task)
                super()._commands()
        elapsed = now - self.begin
        if self.shift_ms and self.shifted is None and elapsed >= self.shift_ms:
            self.desk.order = self.desk.order[-1:] + self.desk.order[:-1]
            self.desk.draw(None)
            self.kick = True
            self.shifted = ms()
            self.log("bench_shift", number=len(self.rows) + 1)
        if elapsed >= self.limit:
            self.result = "timeout"
        elif self.stop_at is not None:
            if self.retired_at is not None and now - self.retired_at >= 500:
                self.result = "stopped"
        elif self.stop_ms is not None and elapsed >= self.stop_ms:
            self.stop_at = now
            self.stop()
            super()._commands()
        elif self.finish is not None:
            if self.ending is None and self.n > self.final_frame and now - self.finish >= 250:
                self.rows.append(self.row(self.outcome))
                self.reset_metrics()
                self.desk.reset(len(self.rows) + 1)
                self.resync = self.kick = True
                if self.plan.get("sync_rounds") and self.plan.get("go"):
                    self.barrier()
                else:
                    self.barrier_at = time.time()
                    self.go_at = ms() + 300
        elif self.data is not None:
            while self.sent < len(self.data) and (self.sent + 640) / 32 <= elapsed:
                self._audio(self.data[self.sent:self.sent + 640], self.begin + (self.sent + 640) / 32)
                self.sent += 640

    def row(self, status):
        def diff(value, origin):
            return round(value - origin, 2) if value is not None and origin is not None else None

        start = self.begin
        origin = self.sent_at or start
        asr = None
        if self.data is not None:
            asr = self.matches == [True]
            origin = self.last if self.last is not None else start + self.audio_ms if start else None
        actions = [dict(ms=diff(t, start), name=name, click=click, hit=hit,
                        button=button + 1 if button is not None else None)
                   for t, name, click, hit, button in self.desk.actions]
        first = self.desk.actions[0][0] if actions else None
        clicks, hits = sum(a["click"] for a in actions), sum(a["hit"] for a in actions)
        stopped = status == "stopped" and self.stop_at is not None
        ok = (status == "done" and len(actions) == hits == 1 and asr is not False
              and (self.sent_at is not None if self.data is None else first >= self.heard_at))
        if self.shift_ms:
            ok = ok and self.shifted is not None and self.last is not None and self.shifted < self.last
        if self.stop_ms is not None:
            ok = (stopped and (self.sent_at is not None or self.sent > 0)
                  and (not self.request_fifo or self.retired_at is not None)
                  and not self.after_stop and len(actions) == hits <= 1
                  and all(t < self.stop_at for t, *_ in self.desk.actions))
        return dict(slot=self.plan["slot"], mode="wav" if self.data else "text", ok=ok,
                    status=status, start_at=self.start_at, end_at=time.time(), stopped=stopped,
                    stop_ms=diff(self.stop_at, start), audio_ms=self.audio_ms, asr_match=asr,
                    stop_ack_ms=diff(self.retired_at, self.stop_at),
                    steps_after_stop=self.after_stop if self.stop_at is not None else None,
                    heard_count=len(self.matches), heard_ms=diff(self.heard_at, origin),
                    heard_from_start_ms=diff(self.heard_at, start),
                    last_sound_ms=diff(self.last, start), sent_ms=diff(self.sent_at, start),
                    first_action_ms=diff(first, origin), first_action_from_start_ms=diff(first, start),
                    done_ms=diff(self.finish, origin), clicks=clicks, hits=hits,
                    wrong=len(actions) - hits, actions=actions,
                    shift_at_ms=diff(self.shifted, start))

    def report(self, status):
        rows = self.rows + [self.row(status)]
        return {**rows[0], "ready_at": self.ready_at, "end_at": time.time(), "status": status,
                "ok": len(rows) == self.count and all(row["ok"] for row in rows),
                "rounds": rows, "frames": self.n, "audio_packets": self.pieces, "rejects": self.errors,
                "frame_worker": bool(self.video.thread and self.video.finished)}


def run_plan(path, config):
    try:
        plan = json.loads(path.read_text("utf-8-sig"))
        out = Path(plan["out"])
        out.mkdir(parents=True, exist_ok=True)
        if any((out / name).exists() for name in ("ready.json", "result.json", "events.jsonl")):
            return 1
    except (OSError, KeyError, ValueError, TypeError):
        return 1
    from deploy import relay
    try:
        if type(plan["slot"]) is not int or not 1 <= plan["slot"] <= 8:
            raise ValueError("Invalid slot")
        from deploy.sites import Book
        server = Book(config.with_name("sites.json")).selected(plan.get("server"))
        if server is None:
            server = plan.get("server") or blue._inventory(config).get("default_server")
            if not isinstance(server, str) or not server.strip():
                raise blue.SSHConfigError("Missing server")
            blue.endpoint(server)
        session = Probe(plan, out)
        result = session.report(run_session(session, server))
        if not result["ok"] and session.gateway_status is not None and session.gateway_status.denial:
            result["access"] = relay.AccessError(session.gateway_status.denial).code
    except Exception as exc:
        result = dict(ok=False, status="error", error=type(exc).__name__, rounds=[])
        if access := relay.failure_code(exc):
            result["access"] = access
    publish(out / "result.json", result)
    return 0 if result["ok"] else 1
