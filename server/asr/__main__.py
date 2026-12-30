"""Run a private Unix socket separate from the FlashCUA process."""
import argparse
import contextlib
import json
import logging
import os
from pathlib import Path
import selectors
import signal
import socket
import struct
import sys

from .. import add_clients_argument, check_peer_capacity
from . import ONSET_HEADER, PROBE_DRAIN
from .stream import Paraformer, SileroOnset, Stream, ms
from .worker import RecognizerWorker, Voice


def read_exact(conn, count):
    """Yield before each recv, including partial headers and fragmented samples."""
    data = bytearray()
    while len(data) < count:
        yield
        try:
            chunk = conn.recv(count - len(data))
        except BlockingIOError:
            continue
        if not chunk:
            return None
        data.extend(chunk)
    return data


def packets(conn, recognizer, silence_ms, onset=None):
    """One private stream per socket. Never read ahead across a scheduling turn."""
    def emit(**event):
        # A stalled reader loses its own connection instead of blocking all
        # clients. Only small word and sentence events are sent on this socket.
        try:
            conn.sendall((json.dumps(event) + "\n").encode())
        except OSError:
            with contextlib.suppress(OSError):
                conn.shutdown(socket.SHUT_RDWR)
            raise

    if isinstance(recognizer, RecognizerWorker):
        voice = Voice(recognizer, emit)
        try:
            yield from _read_stream(conn, voice, silence_ms, onset, emit)
        finally:
            voice.invalidate()
    else:
        yield from _read_stream(conn, recognizer, silence_ms, onset, emit)


def _read_stream(conn, recognizer, silence_ms, onset, emit):
    stream = None
    while header := (yield from read_exact(conn, 4)):
        size, = struct.unpack("<I", header)
        if isinstance(recognizer, Voice):
            if recognizer.draining:
                raise ValueError("Probe sent input while waiting for results")
            if size == PROBE_DRAIN and stream is not None:
                recognizer.drain()
                continue
        if size in (0, ONSET_HEADER):
            stream = Stream(recognizer, emit, silence_ms, onset, notify_start=size == ONSET_HEADER)
            continue
        if stream is None or not 10 <= size <= 64008 or size % 2:
            raise ValueError("invalid audio message")
        stamp = yield from read_exact(conn, 8)
        if not stamp:
            return
        end, = struct.unpack("<d", stamp)
        # One 20 ms slice per turn, even for a large probe packet. Preserve the
        # client's final sample time and let Stream join fractional 10 ms blocks.
        remaining = size - 8
        while remaining:
            pcm = yield from read_exact(conn, min(remaining, 640))
            if not pcm:
                return
            remaining -= len(pcm)
            stream.feed(end - remaining / 32, pcm)


def handle(conn, recognizer, silence_ms, onset=None):
    """Blocking adapter for one connected socket."""
    for _ in packets(conn, recognizer, silence_ms, onset):
        pass


def multiplex(server, engine, silence_ms, onsets):
    """Run all model calls on the thread that warmed the NPU.

    A slot owns its CPU Silero model, including the recurrent hidden state.
    Only a free slot can accept a new connection. The kernel backlog absorbs a
    reconnect immediately after CTRL.stop while the old socket is closing.
    """
    free = list(onsets)
    with selectors.DefaultSelector() as poll:
        server.setblocking(False)
        poll.register(server, selectors.EVENT_READ)
        if isinstance(engine, RecognizerWorker):
            poll.register(engine.reader, selectors.EVENT_READ)
        try:
            while True:
                for key, _ in poll.select():
                    conn = key.fileobj
                    if isinstance(engine, RecognizerWorker) and conn is engine.reader:
                        engine.deliver()
                        continue
                    if conn is server:
                        try:
                            peer, _ = server.accept()
                        except (BlockingIOError, ConnectionAbortedError):
                            continue
                        peer.setblocking(False)
                        onset = free.pop()
                        reader = packets(peer, engine, silence_ms, onset)
                        next(reader)  # stop immediately before the first recv
                        poll.register(peer, selectors.EVENT_READ, (reader, onset))
                        if not free:
                            poll.unregister(server)
                        continue

                    reader, onset = key.data
                    try:
                        next(reader)
                        continue
                    except (StopIteration, ConnectionError):
                        pass
                    except Exception as exc:
                        # Never print error arguments containing PCM or transcripts.
                        print("ears session failed", type(exc).__name__, flush=True)
                    poll.unregister(conn)
                    reader.close()
                    conn.close()
                    if onset is not None:
                        onset.reset()
                    if not free:
                        poll.register(server, selectors.EVENT_READ)
                    free.append(onset)
                    print("ears session closed", json.dumps(dict(peak_bytes=engine.peak())), flush=True)
        finally:
            for key in poll.get_map().values():
                if key.data is not None:
                    key.data[0].close()
                    key.fileobj.close()


def serve(a):
    import fcntl

    check_peer_capacity(a.run / "ready", a.clients, request_fifo=a.request_fifo)
    a.run.mkdir(mode=0o700, parents=True, exist_ok=True)
    sock, ready = a.run / "ears.sock", a.run / "ears.ready"
    with (a.run / "ears.lock").open("a") as lock, socket.socket(socket.AF_UNIX) as server, \
            contextlib.ExitStack() as resources:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if sock.is_socket():
            with socket.socket(socket.AF_UNIX) as health:
                try:
                    health.settimeout(.25)
                    health.connect(str(sock))
                except ConnectionRefusedError:
                    sock.unlink()
                else:
                    raise SystemExit("ears.sock is already active")
        ready.unlink(missing_ok=True)
        start = ms()
        onsets = [SileroOnset.load(a.vad_threshold, a.vad_start_frames) if a.vad == "silero" else None
                  for _ in range(a.clients)]
        def load():
            return Paraformer(a.model, a.device, a.frames, a.threads)
        if a.request_fifo:
            engine = resources.enter_context(contextlib.closing(RecognizerWorker(load)))
        else:
            engine = load()
            engine.warm()
        from importlib.metadata import version
        info = dict(pid=os.getpid(), clients=a.clients, device=engine.device, model=a.model.name,
                    funasr=version("funasr"), silence_ms=a.silence_ms, chunk=engine.chunk, vad=a.vad,
                    warm_ms=round(ms() - start), peak_bytes=engine.peak(), speech_start=True)
        onset = onsets[0]
        if a.request_fifo:
            info.update(admission="request-fifo-v1", audio_streams=a.clients, asr_workers=1,
                        probe_drain=True)
        if onset is not None:
            info.update(silero_vad=version("silero-vad"), vad_device="cpu",
                        vad_threshold=onset.threshold, vad_start_frames=onset.frames)
        server.bind(str(sock))
        try:
            sock.chmod(0o600)
            server.listen(a.clients)
            tmp = ready.with_suffix(".ready.tmp")
            tmp.write_text(json.dumps(info), encoding="utf-8")
            tmp.replace(ready)
            print("ears ready", json.dumps(info), flush=True)
            multiplex(server, engine, a.silence_ms, onsets)
        finally:
            ready.unlink(missing_ok=True)
            sock.unlink(missing_ok=True)


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--model", type=Path, default=os.getenv("ASR_MODEL"))
    p.add_argument("--device", default=os.getenv("ASR_DEVICE", "npu:0"))
    p.add_argument("--frames", type=int, choices=(8, 10), default=10)
    p.add_argument("--threads", type=int, default=4)
    add_clients_argument(p)
    p.add_argument("--request-fifo", action="store_true",
                   help="one independent VAD per stream, one round-robin ASR worker")
    p.add_argument("--silence-ms", type=float, default=os.getenv("SILENCE_MS", "200"))
    p.add_argument("--vad", choices=("level", "silero"), default="level",
                   help="add CPU Silero VAD before speech onset only")
    p.add_argument("--vad-threshold", type=float, default=.5)
    p.add_argument("--vad-start-frames", type=int, choices=range(1, 9), default=3,
                   help="consecutive 32 ms windows required for speech onset")
    a = p.parse_args(argv)
    if not a.request_fifo and a.clients > 5:
        p.error("CLIENTS above 5 requires --request-fifo")
    if not a.model:
        p.error("set ASR_MODEL or --model")
    if not 30 <= a.silence_ms <= 5000 or a.threads < 1:
        p.error("invalid silence or thread count")
    if not 0 < a.vad_threshold < 1:
        p.error("--vad-threshold must be between 0 and 1")
    return a


def main():
    a = arguments()
    if os.environ.get("ASR_DIR"):
        sys.path.insert(0, str(Path(os.environ["ASR_DIR"]).resolve()))
    logging.disable(logging.WARNING)
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with contextlib.suppress(KeyboardInterrupt):
        serve(a)


if __name__ == "__main__":
    main()
