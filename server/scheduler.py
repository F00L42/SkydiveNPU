"""Single event-loop, per-decision FIFO shared by the model and test replay.

The pending map holds desktop references, never captured images or prompts.
Its insertion order is the ready order. Only the head can start a generation.
"""
import asyncio
import contextlib
import itertools
import threading
import uuid

from .frames import now, wire


PROTOCOL = "request-fifo-v1"


class InstructionLimit(Exception):
    pass


class Scheduler:
    def __init__(self, model_seqs=4, wait_ms=5000):
        if type(model_seqs) is not int or not 1 <= model_seqs <= 16:
            raise ValueError("invalid model_seqs")
        if type(wait_ms) is not int or not 1 <= wait_ms <= 60000:
            raise ValueError("invalid model_wait_ms")
        self.limit = model_seqs
        self.wait_ms = wait_ms
        self.instance_id = uuid.uuid4().hex
        self.bridges = None
        self.sequence = itertools.count(1)
        self.pending = {}
        self.running = set()
        self.failed = False

    def _head(self):
        if not self.failed and len(self.running) < self.limit:
            return next((desk for desk, ready in self.pending.items() if ready), None)

    async def close_stream(self, gen):
        """A stop racing a natural end must not interrupt the engine's abort."""
        async def close():
            try:
                async with asyncio.timeout(5):
                    await gen.aclose()
            except BaseException:
                # The engine might still own this request. Stop dispatch
                # immediately, then let live.serve take the engine offline.
                self.failed = True
                raise

        task = asyncio.create_task(close())
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise

    def _refresh(self):
        head = self._head()
        available = self.limit - len(self.running)
        index = 0
        for desk, ready in self.pending.items():
            if ready:
                index += 1
            desk.report(max(0, index - available) if ready else 0)
        if head is not None:
            head.session.wake.set()

    def ready(self, desk, ready, t):
        if desk not in self.pending:
            if not ready:
                return False
            desk.seq, desk.entered = next(self.sequence), t
            self.pending[desk] = True
            desk.event("model_enter")
            self._refresh()
        elif self.pending[desk] != ready:
            # Temporarily skip a session awaiting a new frame. Never give a
            # correction a second deadline or a better place in the queue.
            self.pending[desk] = ready
            desk.event("model_recheck", ready=ready)
            self._refresh()
        return desk is self._head()

    def withdraw(self, desk, reason):
        if desk in self.pending:
            del self.pending[desk]
            desk.event(reason, wait_ms=round(now() - desk.entered, 3))
            desk.report(0)
            self._refresh()

    async def generate(self, desk):
        # A task may have been stopped, changed instructions or lost its
        # source frame since it was woken. No await until turn() commits.
        t = now()
        if desk is not self._head() or t >= desk.entered + self.wait_ms:
            return
        f = desk.frame(t)
        if f is None or not desk.session.scheduled_ready(f, t):
            self.ready(desk, False, t)
            return
        del self.pending[desk]
        self.running.add(desk)
        try:
            desk.report(0)
            desk.event("model_acquire", frame=f.n, wait_ms=round(t - desk.entered, 3))
            self._refresh()
            desk.min_frame = desk.end = -1
            desk.instructions = desk.characters = 0
            async with asyncio.timeout(60):
                await desk.session.turn(f)
        finally:
            # Includes engine abort/async generator cleanup, never the
            # subsequent wait for desktop actions and their receipts.
            self.running.remove(desk)
            desk.event("model_release", hold_ms=round(now() - t, 3))
            self._refresh()


class Desktop:
    """Owns one waiting or running round. Camera and CTRL run independently."""
    def __init__(self, session, scheduler):
        self.session = session
        session.desktop = self
        self.scheduler = scheduler
        self.seq = self.position = self.epoch = self.revision = 0
        self.instructions = self.characters = 0
        self.entered = 0
        self.min_frame = self.end = -1
        self.job = self.missing = None
        self.retiring = self.resync = False
        self.decoding = threading.Event()

    def event(self, kind, **values):
        self.session.record(kind, seq=self.seq, active=len(self.scheduler.running),
                            waiting=len(self.scheduler.pending), epoch=self.epoch,
                            revision=self.revision, **values)

    def report(self, position):
        if position == self.position:
            return
        self.position = position
        # A departing peer cannot take down another session's dispatch.
        with contextlib.suppress(ConnectionError):
            self.session.link.send(wire.LOG, wire.ctrl(model_queue=position,
                                   seq=self.seq, epoch=self.epoch))

    def accept(self, text):
        if self.retiring or not text.strip():
            return False
        if self.instructions >= 8 or self.characters + len(text) > 4096:
            self.fail("Too many instructions")
            return False
        self.instructions += 1
        self.characters += len(text)
        self.revision += 1
        return True

    def say(self, t, stamp, text, min_frame):
        if self.accept(text):
            self.min_frame = max(self.min_frame, min_frame)
            self.session._say(t, stamp, text)

    def heard(self, message):
        if self.accept(message["sentence"]):
            self.end = max(self.end, message["end"])
            self.session.heard(message)

    def stop(self):
        self.retiring = True
        self.scheduler.withdraw(self, "model_cancel")
        if self.job and not self.job.done() and not self.job.cancelling():
            self.job.cancel()
        self.session._control(now(), {"stop": True})
        self.session.wake.set()

    def fail(self, error, **fields):
        if not self.retiring:
            self.stop()
            self.session.link.send(wire.LOG, wire.ctrl(error=error, **fields))

    async def retire(self):
        """CTRL.stop is ordered with text. No old token can exceed this bound."""
        if self.job:
            await asyncio.shield(asyncio.gather(self.job, return_exceptions=True))
        s = self.session
        self.instructions = self.characters = 0
        self.min_frame = self.end = -1
        self.missing = None
        self.resync = False
        s.retire_turn()
        self.epoch += 1
        s.link.send(wire.LOG, wire.ctrl(retired=self.epoch, through_action=s.n))
        self.retiring = False

    def frame(self, t):
        s = self.session
        f = s.latest
        if (self.retiring or self.decoding.is_set() or not s.active or f is None or f.n <= s.used
                or f.n < self.min_frame or f.t < self.end or f.acted < s.need
                or t - f.at > 1000 or not s.fresh(f)):
            return None
        return f

    def _ready(self, t):
        s = self.session
        if self.retiring or not s.active:
            return False
        f = self.frame(t)
        if f is None:
            if self.missing is None:
                self.missing = t
            elapsed = t - self.missing
            if elapsed >= 3000:
                s.record("receipt_timeout", action=s.need)
                self.fail("Action confirmation timed out")
            elif elapsed >= 1500 and not self.resync:
                self.resync = True
                s.record("receipt_resync", action=s.need)
                s.link.send(wire.LOG, wire.ctrl(resync=max(0, s.used), why="awaiting fresh frame"))
            return False
        self.missing, self.resync = None, False
        return s.scheduled_ready(f, t)

    async def run(self):
        s, pool = self.session, self.scheduler
        try:
            while True:
                s.wake.clear()
                t = now()
                if self in pool.pending and t >= self.entered + pool.wait_ms:
                    pool.withdraw(self, "model_timeout")
                    self.fail("Model queue timeout")
                if pool.ready(self, self._ready(t), t):
                    self.job = asyncio.create_task(pool.generate(self))
                    try:
                        await asyncio.shield(self.job)
                    except asyncio.CancelledError:
                        if asyncio.current_task().cancelling():
                            self.stop()
                            await asyncio.gather(self.job, return_exceptions=True)
                            raise
                    except TimeoutError:
                        self.fail("Model generation timeout")
                    except InstructionLimit:
                        self.fail("Too many instructions")
                    finally:
                        self.job = None
                    continue
                # Frames wake this loop at capture cadence. Timers remain
                # live even if a client ceases sending frames altogether.
                timeout = .25
                if self in pool.pending:
                    timeout = min(timeout, max(.001, (self.entered + pool.wait_ms - t) / 1000))
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(timeout):
                        await s.wake.wait()
        finally:
            pool.withdraw(self, "model_cancel")
            s.desktop = None
