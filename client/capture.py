"""One cancellable desktop image at a time. Only the session publishes frames."""
from dataclasses import dataclass, field
import queue
import threading
import time

from . import pixels


TIMEOUT = 3.0


class CaptureTimeout(TimeoutError):
    """Capture or conversion exceeded the local desktop deadline."""


@dataclass
class _Job:
    view: object
    previous: object
    converter: pixels.Converter | None
    stop: threading.Event
    discard: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    result: tuple | None = None
    error: Exception | None = None

    def cancelled(self):
        return self.stop.is_set() or self.discard.is_set()

    def abandon(self):
        self.discard.set()
        # A driver can be stuck inside grab(). Drop the last frame and cache
        # without waiting for it. Never mutate a converter already in use.
        self.previous = self.converter = None

    def prepare(self, source):
        if self.cancelled():
            return
        shot = source.grab(self.view, self.cancelled)
        converter = self.converter
        if self.cancelled() or converter is None:
            return
        frame = converter.convert(shot, self.view)
        previous = self.previous
        if self.cancelled():
            return
        captured = time.perf_counter() * 1000
        payload = pixels.encode(frame, previous)
        if not self.cancelled():
            self.result = frame, captured, payload


class CaptureWorker:
    """MSS and its Win32 resources belong to one lazy, dedicated thread.

    The session waits in order while remaining interruptible. A cancelled job
    cannot deliver, retain the new cache or overlap the next image. No worker
    has a link, input handles, or a reference to the session.
    """
    def __init__(self, source):
        self.source = source
        self.thread = None
        self.requests = queue.SimpleQueue()
        self.wake = threading.Event()
        self.busy = threading.Event()
        self.started = None
        self.closed = False
        self.close_failed = False
        self.clear()

    def clear(self):
        # A revoked conversion may still be finishing. Isolate its writes
        # instead of mutating its cache from a second thread.
        self.converter = pixels.Converter()

    def _run(self):
        source = None
        try:
            while (job := self.requests.get()) is not None:
                try:
                    if not job.cancelled():
                        if source is None:
                            source = self.source()
                        job.prepare(source)
                except Exception as exc:
                    job.error = exc.with_traceback(None)
                finally:
                    self.busy.clear()
                    job.done.set()
                    self.wake.set()
                    del job
        finally:
            if source is not None:
                try:
                    source.close()
                except Exception:
                    # Keep driver diagnostics out of logs and the thread hook.
                    self.close_failed = True

    @property
    def finished(self):
        return self.closed and not self.close_failed and (self.thread is None or not self.thread.is_alive())

    def take(self, view, previous, stop, allowed):
        if self.closed:
            raise RuntimeError("capture already closed")
        if self.busy.is_set():
            if time.monotonic() - self.started > TIMEOUT:
                raise CaptureTimeout()
            return None  # no queue behind an abandoned capture
        if self.thread is None:
            worker = threading.Thread(target=self._run, name="desktop-pixels", daemon=True)
            worker.start()
            self.thread = worker
        self.wake.clear()
        if stop.is_set() or not allowed():
            return None
        job = _Job(view, previous, self.converter, stop)
        self.started = time.monotonic()
        self.busy.set()
        self.requests.put(job)
        accepted = False
        try:
            while True:
                self.wake.wait(.01)
                self.wake.clear()
                if stop.is_set() or not allowed():
                    return None
                if time.monotonic() - self.started > TIMEOUT:
                    raise CaptureTimeout()
                if job.done.is_set():
                    if job.error:
                        raise job.error
                    accepted = job.result is not None
                    return job.result
        finally:
            if not accepted:
                job.abandon()
                self.clear()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.clear()
        if self.thread is not None:
            self.requests.put(None)
            self.thread.join(timeout=.2)
