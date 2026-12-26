"""Windows Qwen4 endurance run. Only the disposable target window accepts input.

  python -m bench.endurance --server 910b3
  python -m bench.endurance --score runs/endurance-...

Keep the microphone quiet. Physical Esc ends the whole run. A completed round
can start a new task. An unexpected disconnect or error never resumes a task.
"""
import argparse
import json
import math
import multiprocessing
import os
from pathlib import Path
import sys
import threading
import time
import uuid

# On Windows a spawned child inherits the parent's module search path. The
# pinned upstream live/ directory also contains an unrelated client.py.
if __name__ == "__mp_main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from client.desktop import Desk, Hands, Interrupted
from client.session import Session, ms, wire
from .targets import COLOR, layout

TASK = "逐个点击红色圆点，直到全部命中。"


def _window(pipe, seed, count):
    """Independent process. Only the window judges hits. No coordinates go to the model."""
    import tkinter as tk
    from client.desktop import enable_dpi, user

    enable_dpi()
    root = tk.Tk()
    root.title("Skydive  /  长稳测试    Esc 停止")
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    w = min(1080, sw - 100, round((sh - 155) * 1280 / 736))
    if w < 540:
        raise RuntimeError("Screen too small")
    h = round(w * 736 / 1280)
    root.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//2-20}")
    root.resizable(False, False)
    canvas = tk.Canvas(root, width=w, height=h, highlightthickness=0, bg="#f3f6fb")
    canvas.pack()
    number = index = misses = 0
    points, radius = [], 0

    def emit(kind, **fields):
        pipe.send(dict(kind=kind, at=ms(), round=number, **fields))

    def paint():
        canvas.delete("all")
        canvas.create_rectangle(0, 0, w, 76, fill="#102441", outline="")
        canvas.create_text(25, 37, anchor="w", text="SKYDIVE    /    连续点击",
                           font=("Microsoft YaHei UI", -19, "bold"), fill="white")
        canvas.create_text(w-26, 37, anchor="e", text=f"{number}    |    {index:02} / {count:02}",
                           font=("Consolas", -20, "bold"), fill="#94f1d7")
        if index < len(points):
            x, y = points[index]
            for r, color in ((radius+6, "#ffe0e4"), (radius, COLOR)):
                canvas.create_oval(x-r, y-r, x+r, y+r, fill=color, outline="")
            root.update_idletasks()
            emit("paint", target=index+1, x=x, y=y, radius=radius)
        else:
            canvas.create_text(w/2, h/2, text="本轮结束", font=("Microsoft YaHei UI", -22))
            root.update_idletasks()
            emit("round_end")

    def click(event):
        nonlocal index, misses
        hit = index < len(points) and math.dist((event.x, event.y), points[index]) <= radius
        emit("click", target=index+1, x=event.x, y=event.y, hit=hit, first=not misses)
        if hit:
            index += 1
            misses = 0
            paint()
        else:
            misses += 1

    def poll():
        nonlocal number, points, radius, index, misses
        if pipe.poll():
            command = pipe.recv()
            if command != number + 1 or index < len(points):
                root.destroy()
                return
            number, index, misses = command, 0, 0
            points, radius = layout(w, h, seed+number-1, count)
            paint()
        root.after(15, poll)

    canvas.bind("<Button-1>", click)
    root.bind("<Escape>", lambda _: root.destroy())
    root.attributes("-topmost", True)
    root.update()
    root.lift()
    root.focus_force()
    hwnd = user.GetAncestor(root.winfo_id(), 2)
    user.SetForegroundWindow(hwnd)
    root.attributes("-topmost", False)
    root.update()
    emit("window", hwnd=hwnd, width=w, height=h, dpi=user.GetDpiForWindow(hwnd))
    poll()
    root.mainloop()


def _read(pipe, abort, timeout=2):
    deadline = ms() + timeout * 1000
    while not abort.is_set():
        if pipe.poll(.025):
            return pipe.recv()
        if ms() >= deadline:
            raise TimeoutError("target window unresponsive")
    raise Interrupted


def summary(rows, plan, status):
    """Every counted step has a unique action, target click and subsequent acted frame."""
    clicks = [c for r in rows for c in r["clicks"]]
    hits = [c for c in clicks if c["hit"]]
    ids = {(r["session"], c["action"]) for r in rows for c in r["clicks"]}
    duplicates = len(clicks) - len(ids)
    unconfirmed = sum(c["action"] > r["acked"] for r in rows for c in r["clicks"])
    times = [c["interval_ms"] for c in hits]
    start = next((r["start"] for r in rows if r["start"] is not None), None)
    duration = (hits[-1]["at"] - start) / 1000 if hits and start is not None else 0
    clean = (not duplicates and not unconfirmed and len({r["session"] for r in rows}) == len(rows)
             and all(r["status"] in {"round_complete", "injected_disconnect", "goal"}
                     and r["fresh"] and r["released"] and r["errors"] == 0
                     and r["steps"] == len(r["clicks"]) and not r["unexpected"]
                     and not r["duplicate_attempts"] for r in rows))
    enough = duration >= plan["minutes"]*60 and len(hits) >= plan["steps"]
    verified = status == "goal" and enough and clean and rows[-1]["explicit_stop"]
    reconnect = any(a["status"] == "injected_disconnect" and a["session"] != b["session"]
                    and b["fresh"] and b["idle_checked"] for a, b in zip(rows, rows[1:]))
    return dict(status=status, rounds=len(rows), duration_s=round(duration, 3),
                steps=len(clicks), hits=len(hits), misses=len(clicks)-len(hits),
                first_hits=sum(c["first"] for c in hits),
                mean_ms=sum(times)/len(times) if times else None,
                p95_ms=sorted(times)[math.ceil(.95*len(times))-1] if times else None,
                duplicate_packets=sum(r["duplicates"] for r in rows),
                injected_packets=sum(r["injected"] for r in rows),
                delayed_duplicates=sum(r.get("delayed", 0) for r in rows),
                duplicate_attempts=sum(r["duplicate_attempts"] for r in rows),
                duplicate_inputs=duplicates, unconfirmed=unconfirmed,
                unexpected_inputs=sum(r["unexpected"] for r in rows),
                errors=sum(r["errors"] for r in rows),
                silent_mic=bool(rows) and all(r["mic"] for r in rows),
                explicit_stop=bool(rows) and rows[-1]["explicit_stop"],
                recovery_checked=reconnect, requested_run_complete=bool(verified),
                endurance_thresholds=bool(verified and duration >= 1800 and len(hits) >= 500),
                missing_predecessor="separate_offline_test", server_asr_verification_required=True)


class ClickHands(Hands):
    """Constrain a model click to the test HWND. Never correct its coordinates."""
    def __init__(self, session):
        super().__init__(session.desk, session.cancel)
        self.s = session
        self.last_action = 0

    def perform(self, step, view, units):
        s = self.s
        if step[0] != "event" or step[1] not in {"click", "noop", "done", "answer"} or step[3]:
            s.fail("non_click_instruction")
            raise Interrupted
        if step[1] != "click":
            return super().perform(step, view, units)
        n = s.acted + 1
        if n <= self.last_action or s.replaying:
            s.row["duplicate_attempts"] += 1
            s.fail("duplicate_click")
            raise Interrupted
        if (s.abort.is_set() or s.finish or s.failure or view.foreground != self.desk.hwnd
                or len(step[2]) != 2 or s.pipe.poll()):
            s.fail("unexpected_window_event")
            raise Interrupted
        self.last_action = n
        source = s.acts[n].frame
        taken = s.frames[source][0]
        if taken < s.painted:
            s.fail("stale_frame")
            raise Interrupted
        at = ms()
        super().perform(step, view, units)
        ev = s.event()
        xy = self.desk.pointer()
        if (ev["kind"] != "click" or ev["target"] != s.hits+1 or ev["at"] < at or
                (ev["x"], ev["y"]) != (xy[0]-view.box[0], xy[1]-view.box[1])):
            s.row["unexpected"] += 1
            s.fail("click_mismatch")
            raise Interrupted
        record = dict(ev, session=s.id, action=n, frame=source, capture_to_hit_ms=ev["at"]-taken,
                      interval_ms=ev["at"]-s.anchor, render_to_hit_ms=ev["at"]-s.painted)
        s.row["clicks"].append(record)
        if ev["hit"]:
            s.hits += 1
            s.anchor = ev["at"]
            s.retries = 0
            paint = s.event()
            last = s.hits == s.plan["round_size"]
            if (paint["kind"] != ("round_end" if last else "paint")
                    or (not last and paint["target"] != s.hits+1)):
                s.fail("redraw_error")
                raise Interrupted
            s.painted = paint["at"]
            record["redraw_ms"] = s.painted-ev["at"]
            if (s.total+s.hits >= s.plan["steps"] and
                    ev["at"]-s.origin >= s.plan["minutes"]*60000):
                s.finish = "goal"
            elif last:
                s.finish = "injected_disconnect" if s.number == 1 else "round_complete"


class Run(Session):
    def __init__(self, relay, desk, folder, plan, pipe, abort, round_no, total, origin, paint):
        super().__init__(relay, desk, out=folder, mic=plan["mic"], notify=self.notice)
        self.plan, self.pipe, self.abort = plan, pipe, abort
        self.origin, self.total, self.number = origin, total, round_no
        self.painted = paint["at"]
        self.hands = ClickHands(self)
        self.hits = self.retries = 0
        self.failure = self.finish = self.anchor = self.first_frame = None
        self.issued = False
        self.replaying = self.mic_started = self.acknowledged = False
        self.previous_packet = None
        self.row = dict(session=self.id, round=round_no, start=None, clicks=[], acked=0,
                        duplicates=0, injected=0, delayed=0, duplicate_attempts=0, unexpected=0,
                        fresh=False, idle_checked=False, explicit_stop=False)

    def fail(self, reason):
        if not self.failure:
            self.failure = reason
            if not self.cancel.is_set():
                self.stop()

    def event(self):
        row = _read(self.pipe, self.abort)
        if row.get("round") != self.number:
            raise ValueError("wrong round")
        self.log("window", event=row)
        return row

    def log(self, kind, **data):
        super().log(kind, **data)
        if kind == "frame":
            self.row["acked"] = data["acted"]
            if data["n"] == 0:
                self.row["fresh"] = data["whole"] and data["acted"] == 0
                self.first_frame = ms()
        elif kind == "duplicate":
            self.row["duplicates"] += 1
        elif kind == "stop":
            self.row["explicit_stop"] = True
        elif kind == "reject":
            self.fail("rejected_packet_or_input")

    def notice(self, kind, **fields):
        if kind in {"paused", "stuck", "asr_error", "mic_error", "words", "heard",
                    "server_error", "error", "release_error", "reject"}:
            self.fail(kind)
        elif kind == "mic" and fields["enabled"]:
            self.mic_started = True
        elif kind == "stopped" and not self.failure and self.finish != "goal":
            self.failure = "explicit_stop"
        elif kind == "sent" and self.row["start"] is None:
            self.anchor = self.row["start"] = ms()
            if self.origin is None:
                self.origin = self.anchor
        elif kind == "result" and not self.finish:
            if fields["status"] not in {"done", "answer"} or self.retries >= 2:
                self.fail("early_termination")
            elif not self.failure and not self.abort.is_set():
                self.retries += 1
                self.say(TASK)

    def _message(self, packet):
        super()._message(packet)
        if packet[0] == wire.TOKENS and not self.failure and not self.cancel.is_set():
            # Deliver the exact received bytes twice via the production parser.
            self.row["injected"] += 1
            self.replaying = True
            try:
                super()._message(packet)
                # Re-deliver one completed packet out of order, after a later
                # action is complete. Never invent a model action or replay an
                # uncommitted prefix. The missing-first case is tested offline.
                if self.previous_packet and self.previous_packet[0] < self.acted:
                    self.row["delayed"] += 1
                    super()._message(self.previous_packet[1])
                    self.previous_packet = None
                if not self.previous_packet and self.acted and not self.acts:
                    self.previous_packet = self.acted, packet
            finally:
                self.replaying = False

    def _capture(self):
        sent = super()._capture()
        if sent and self.finish and self.row["acked"] >= self.hands.last_action:
            self.acknowledged = True
        return sent

    def _commands(self):
        if self.abort.is_set():
            self.fail("physical_escape")
        elif self.pipe.poll():
            self.row["unexpected"] += 1
            self.fail("unattributed_window_event")
        elif ms() - (self.anchor if self.anchor is not None else self.started) > self.plan["stall_seconds"]*1000:
            self.fail("no_progress")
        elif self.first_frame is not None and not self.issued and not self.failure:
            if self.acted or self.active or self.acts or not self.row["fresh"]:
                self.fail("dirty_session")
            elif ms() - self.first_frame >= (750 if self.number == 2 else 100):
                self.row["idle_checked"] = True
                self.issued = True
                self.say(TASK)
        if self.acknowledged and not self.failure and self.finish == "goal":
            self.stop()
        super()._commands()
        if self.row["explicit_stop"]:
            self.result = "stopped"
        elif self.failure:
            self.result = self.failure
        elif self.acknowledged:
            self.result = self.finish
            if self.finish == "injected_disconnect":
                # Drop the actual QUIC link without a graceful CTRL.stop. No
                # unfinished task may cross the boundary into the new round.
                self.close()
                self.link.close()
                self.log("injected_disconnect")

    def outcome(self, status):
        if status == "stopped" and self.finish == "goal" and self.acknowledged:
            status = "goal"
        return dict(self.row, status=self.failure or status, errors=self.errors,
                    steps=self.steps, frames=self.n, skipped=self.skipped,
                    mic=self.mic_started and self.pieces > 0 and not self.failure,
                    audio_packets=self.pieces, released=not self.hands.keys and not self.hands.buttons)


def execute(plan, folder, rows, log):
    from client.escape import Escape
    from deploy.windows import gateway

    abort = threading.Event()
    current = None

    def escape():
        abort.set()
        active = current
        if active is not None:
            active.stop()

    with Escape(escape), gateway(plan["server"]) as (relay, key, info):
        if info["mode"] != "qwen4" or not key:
            return "wrong_service"
        if abort.is_set():
            return "physical_escape"
        ctx = multiprocessing.get_context("spawn")
        pipe, child = ctx.Pipe()
        window = ctx.Process(target=_window, args=(child, plan["seed"], plan["round_size"]), daemon=True)
        window.start()
        child.close()
        prior = os.environ.get("LIVE_KEY")
        try:
            os.environ["LIVE_KEY"] = key
            start = _read(pipe, abort, 15)
            if start["kind"] != "window" or not start["hwnd"]:
                return "invalid_window"
            (folder/"window.json").write_text(json.dumps(start), encoding="utf8")
            total, origin = 0, None
            while not abort.is_set():
                i = len(rows)+1
                pipe.send(i)
                paint = _read(pipe, abort)
                if paint["kind"] != "paint" or paint["round"] != i or paint["target"] != 1:
                    return "invalid_initial_target"
                desk = Desk(start["hwnd"])
                if i == 1:
                    desk.activate()
                if desk.current().foreground != desk.hwnd:
                    return "focus_lost"
                current = Run(relay, desk, folder / f"round-{i:04d}", plan, pipe, abort,
                              i, total, origin, paint)
                if abort.is_set():
                    return "physical_escape"
                status = current.run()
                row = current.outcome(status)
                row["first_paint"] = paint
                origin = current.origin
                total += current.hits
                current = None
                rows.append(row)
                log.write(json.dumps(row)+"\n")
                print(f"Round {i}  {row['status']}  {total} hits", flush=True)
                if abort.is_set():
                    return "physical_escape"
                if not row["released"] or row["errors"] or row["steps"] != len(row["clicks"]):
                    return "input_error"
                if row["status"] not in {"round_complete", "injected_disconnect"}:
                    return row["status"]
            return "physical_escape"
        finally:
            if prior is None:
                os.environ.pop("LIVE_KEY", None)
            else:
                os.environ["LIVE_KEY"] = prior
            if window.is_alive():
                try:
                    pipe.send(None)
                except OSError:
                    pass
                window.join(1)
                if window.is_alive():
                    window.terminate()
            window.join(3)
            pipe.close()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--server", default="910b3")
    p.add_argument("--out", type=Path)
    p.add_argument("--score", type=Path)
    p.add_argument("--minutes", type=float, default=30)
    p.add_argument("--steps", type=int, default=500)
    p.add_argument("--round-size", type=int, default=30)
    p.add_argument("--stall-seconds", type=float, default=30)
    p.add_argument("--seed", type=int, default=20261226)
    p.add_argument("--mic", action=argparse.BooleanOptionalAction, default=True)
    args = p.parse_args(argv)
    if args.score:
        plan = json.loads((args.score/"plan.json").read_text("utf8"))
        rows = [json.loads(r) for r in (args.score/"rounds.jsonl").read_text("utf8").splitlines()]
        f = args.score/"summary.json"
        status = json.loads(f.read_text("utf8"))["status"] if f.is_file() else "incomplete"
    else:
        if (not all(math.isfinite(v) and v > 0 for v in (args.minutes, args.stall_seconds))
                or args.steps < 1 or not 1 <= args.round_size <= 60):
            p.error("Positive budgets and 1..60 targets per round required")
        folder = args.out or Path("runs") / (time.strftime("endurance-%Y%m%d-%H%M%S-")+uuid.uuid4().hex[:6])
        folder.mkdir(parents=True, exist_ok=False)
        plan = {k: v for k, v in vars(args).items() if k not in {"score", "out"}}
        plan["task"] = TASK
        (folder/"plan.json").write_text(json.dumps(plan, indent=2), encoding="utf8")
        print("Endurance", folder, "Physical Esc stops the entire run.", flush=True)
        rows = []
        with (folder/"rounds.jsonl").open("x", encoding="utf8", buffering=1) as log:
            try:
                status = execute(plan, folder, rows, log)
            except (KeyboardInterrupt, Interrupted):
                status = "interrupted"
            except Exception as error:
                status = type(error).__name__  # Never persist exception data or transcripts.
        report = summary(rows, plan, status)
        (folder/"summary.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    report = summary(rows, plan, status)
    print(json.dumps(report, indent=2))
    return 0 if report["requested_run_complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
