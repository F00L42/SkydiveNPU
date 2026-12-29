"""One recognizer thread, one FIFO per live socket. Never block audio reads on generate."""
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
import contextlib
import queue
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
        self.epoch = 0
        self.discard = self.last_cache = None

    def invalidate(self):
        with self.worker.cv:
            self.epoch += 1
            self.discard = self.last_cache = None
            self.jobs.clear()
            with contextlib.suppress(ValueError):
                self.worker.ready.remove(self)

    def submit(self, pcm, cache, words, final, last, end):
        if self.discard is cache:
            return
        self.discard = None
        self.last_cache = cache
        with self.worker.cv:
            if sum(len(j[2]) for j in self.jobs) + len(pcm) > self.worker.max_samples:
                self.invalidate()
                self.discard = cache
            else:
                if not self.jobs:
                    self.worker.ready.append(self)
                self.jobs.append((self.epoch, ms(), pcm, cache, words, final, last, end))
                self.worker.cv.notify()
                return
        self.emit(busy=True)


class RecognizerWorker:
    """Construct, warm, run and dispose the shared NPU model on one thread."""

    def __init__(self, factory, *, wait_ms=1200):
        self.cv = threading.Condition()
        self.ready = deque()
        self.results = queue.SimpleQueue()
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
                epoch, at, pcm, cache, words, final, last, end = voice.jobs.popleft()
                if voice.jobs:
                    self.ready.append(voice)
            try:
                if ms() - at > self.wait_ms:
                    raise TimeoutError
                piece = engine.generate(pcm, cache, final)
                if ms() - at > self.wait_ms:
                    raise TimeoutError
                if piece:
                    words.append(piece)
                text = "".join(words).strip() if final else ""
                if not piece and not text:
                    continue
                self.results.put((voice, epoch, piece, text, last, end))
            except Exception:
                # Do not allow the tail of a delayed or broken utterance to execute.
                self.results.put((voice, epoch, None, None, None, None))
            with contextlib.suppress(BlockingIOError):
                self.writer.send(b"1")

    def deliver(self):
        with contextlib.suppress(BlockingIOError):
            self.reader.recv(4096)
        while True:
            try:
                voice, epoch, piece, text, last, end = self.results.get_nowait()
            except queue.Empty:
                return
            if epoch != voice.epoch:
                continue
            try:
                if text is None:
                    interrupted = voice.last_cache
                    voice.invalidate()
                    voice.discard = interrupted
                    voice.emit(busy=True)
                elif piece or text:
                    if piece:
                        voice.emit(words=piece, at=ms())
                    if text:
                        voice.emit(sentence=text, last=last, end=end, at=ms())
            except OSError:
                voice.invalidate()

    def close(self):
        with self.cv:
            self.closed = True
            self.cv.notify_all()
        self.executor.shutdown(wait=True)
        self.reader.close()
        self.writer.close()
