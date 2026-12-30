"""One recognizer thread, one FIFO per live socket. Never block audio reads on generate."""
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
import contextlib
import socket
import threading

from .stream import ms


class Voice:
    """Selector owns delivery. Invalidate all old work on reset, stop or disconnect."""

    def __init__(self, worker, emit):
        self.worker = worker
        self.stride = worker.stride
        self.emit = emit
        self.jobs = deque()
        self.outbox = deque()
        self.failed = False
        self.epoch = 0
        self.outstanding = 0
        self.draining = False
        self.discard = self.last_cache = None

    def invalidate(self):
        with self.worker.cv:
            self.epoch += 1
            self.discard = self.last_cache = None
            self.jobs.clear()
            self.outbox.clear()
            self.failed = False
            self.outstanding = 0
            self.draining = False
            with contextlib.suppress(ValueError):
                self.worker.ready.remove(self)
            with contextlib.suppress(ValueError):
                self.worker.results.remove(self)

    def submit(self, pcm, cache, words, final, last, end):
        with self.worker.cv:
            if self.discard is cache:
                return
            self.discard = None
            # After a final chunk the worker owns the last cache reference.
            # An idle socket must not pin the previous utterance's tensors.
            self.last_cache = None if final else cache
            if self.failed:
                return
            if sum(len(j[2]) for j in self.jobs) + len(pcm) > self.worker.max_samples:
                self.invalidate()
                self.discard = cache
            else:
                if not self.jobs:
                    self.worker.ready.append(self)
                self.jobs.append((self.epoch, ms(), pcm, cache, words, final, last, end))
                self.outstanding += 1
                self.worker.cv.notify()
                return
        self.emit(busy=True)

    def drain(self):
        """Offline probe only. Do not block the shared selector on a worker."""
        with self.worker.cv:
            if self.draining:
                raise ValueError("Previous probe is still draining")
            self.draining = self.outstanding > 0
        if not self.draining:
            self.emit(drained=True)

    def publish(self, epoch, result):
        """One selector wake per ready voice. Never block the model on a reader."""
        with self.worker.cv:
            if epoch != self.epoch or self.failed:
                return
            wake = not self.outbox
            if result is None or len(self.outbox) >= self.worker.max_results:
                # Stop scheduling this stream immediately. Even if the selector
                # is stalled, no later chunk can complete a broken sentence.
                self.failed = True
                self.jobs.clear()
                self.outbox.clear()
                with contextlib.suppress(ValueError):
                    self.worker.ready.remove(self)
                result = None
            self.outbox.append(result)
            if wake:
                self.worker.results.append(self)
        if wake:
            with contextlib.suppress(BlockingIOError):
                self.worker.writer.send(b"1")


class RecognizerWorker:
    """Construct, warm, run and dispose the shared NPU model on one thread."""

    def __init__(self, factory, *, wait_ms=1200):
        self.cv = threading.Condition()
        self.ready = deque()
        self.results = deque()
        self.max_results = 8  # completed, not yet delivered chunks per voice
        self.reader, self.writer = socket.socketpair()
        self.reader.setblocking(False)
        self.writer.setblocking(False)
        self.wait_ms = wait_ms
        self.max_samples = 19200  # 1.2 seconds awaiting inference per live peer
        self.closed = False
        self.loaded = Future()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="paraformer")
        self.thread = self.executor.submit(self._loop, factory)
        try:
            self.stride, self.device, self.chunk, self.peak_bytes = self.loaded.result()
        except BaseException:
            self.close()
            raise

    def peak(self):
        return self.peak_bytes

    def _loop(self, factory):
        try:
            engine = factory()
            engine.warm()
            self.loaded.set_result((engine.stride, engine.device, engine.chunk, engine.peak()))
        except BaseException as exc:
            self.loaded.set_exception(exc)
            return
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.closed or self.ready)
                if self.closed:
                    return
                voice = self.ready.popleft()
                job = voice.jobs.popleft()
                if voice.jobs:
                    self.ready.append(voice)
            try:
                self._recognize(engine, voice, *job)
            except Exception:
                voice.publish(job[0], None)
            finally:
                # The loop may now wait indefinitely. Drop PCM, text and cache.
                del voice, job

    def _recognize(self, engine, voice, epoch, at, pcm, cache, words, final, last, end):
        start = ms()
        if start - at > self.wait_ms:
            raise TimeoutError
        piece = engine.generate(pcm, cache, final)
        done = ms()
        if done - at > self.wait_ms:
            raise TimeoutError
        if piece:
            words.append(piece)
        text = "".join(words).strip() if final else ""
        # The worker may produce no text for a valid chunk. Its work still
        # counts in latency distributions and in the replay drain barrier.
        voice.publish(epoch, (at, start, done, piece, text, last, end, final))

    def deliver(self):
        with contextlib.suppress(BlockingIOError):
            self.reader.recv(4096)
        while True:
            with self.cv:
                if not self.results:
                    return
                voice = self.results.popleft()
                result = voice.outbox.popleft()
                if result is None or ms() - result[0] > self.wait_ms:
                    interrupted = voice.last_cache
                    voice.invalidate()
                    voice.discard = interrupted
                    result = None
                else:
                    voice.outstanding -= 1
                    if voice.outbox:
                        self.results.append(voice)
            try:
                if result is None:
                    voice.emit(busy=True)
                    continue
                at, start, done, piece, text, last, end, final = result
                timing = dict(timing=dict(queue_ms=round(start - at, 3),
                                          run_ms=round(done - start, 3),
                                          deliver_ms=round(ms() - done, 3), final=final))
                if piece:
                    voice.emit(words=piece, at=ms(), **timing)
                if text:
                    voice.emit(sentence=text, last=last, end=end, at=ms(),
                               **({} if piece else timing))
                if not piece and not text:
                    voice.emit(**timing)
                # Both submit and deliver run on the selector thread. A
                # drain always follows the last result on that same socket.
                if voice.draining and not voice.outstanding:
                    voice.draining = False
                    voice.emit(drained=True)
            except OSError:
                voice.invalidate()

    def close(self):
        with self.cv:
            self.closed = True
            self.cv.notify_all()
        self.executor.shutdown(wait=True)
        with self.cv:
            for voice in set(self.results) | set(self.ready):
                voice.invalidate()
        self.reader.close()
        self.writer.close()
