"""Check 100 synthetic utterances through real CPU Silero and the TEAM ASR selector.

Replace only the recognizer with a per-stream digest of chunk lengths, flags
and PCM. Compare to synchronous segmentation of each clip. No microphone,
transcript, model download, NPU, application control or external connection.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import socket
import struct
import threading
import time
import wave

from server.asr.__main__ import multiplex
from server.asr.probe import replay_connected
from server.asr.score import corpus
from server.asr.stream import SileroOnset, Stream
from server.asr.worker import RecognizerWorker


class Digest:
    stride, device, chunk = 9600, "cpu", [0, 10, 5]

    def __init__(self, delay_ms=0.):
        self.delay = delay_ms / 1000
        self.calls = self.finals = 0

    def warm(self):
        pass

    def peak(self):
        return 0

    def generate(self, pcm, cache, final):
        if self.delay:
            time.sleep(self.delay)
        self.calls += 1
        self.finals += int(final)
        h = cache.setdefault("digest", hashlib.sha256())
        h.update(struct.pack("<I?", len(pcm), final))
        h.update(pcm.astype("<f4", copy=False))
        return h.hexdigest() if final else ""


def reference(data, engine, onset, silence_ms=200):
    rows = []

    def emit(**event):
        if "sentence" in event:
            rows.append({k: event[k] for k in ("sentence", "last", "end")})

    stream = Stream(engine, emit, silence_ms, onset)
    padded = data + bytes(32000)
    for i in range(0, len(padded), 640):
        pcm = padded[i:i + 640]
        stream.feed((i + len(pcm)) / 32, pcm)
    return rows


@contextmanager
def service(worker, onsets):
    """Use an ephemeral loopback socket instead of Linux AF_UNIX on Windows."""
    stop = threading.Event()
    errors = []

    class Finished(Exception):
        pass

    class Local(socket.socket):
        def accept(self):
            peer, addr = super().accept()
            if stop.is_set():
                peer.close()
                raise Finished
            peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return peer, addr

    def serve():
        try:
            multiplex(server, worker, 200, onsets)
        except Finished:
            pass
        except BaseException as exc:
            errors.append(exc)

    with Local() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(len(onsets) + 1)
        thread = threading.Thread(target=serve, daemon=True, name="asr-test-selector")
        thread.start()
        try:
            yield server.getsockname()
        finally:
            stop.set()
            if thread.is_alive():
                with socket.create_connection(server.getsockname(), timeout=5):
                    pass
            thread.join(10)
            if thread.is_alive():
                raise RuntimeError("Selector did not stop")
            if errors:
                raise errors[0]


def trial(clips, expected, width, delay_ms, onsets, *, single=True):
    engine = Digest(delay_ms)
    rows = []

    def test(key, barrier):
        try:
            with socket.create_connection(address, timeout=15) as peer:
                peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                barrier.wait(10)
                result = replay_connected(peer, clips[key], asynchronous=True)
            segments = result["segments"]
            return dict(id=key, match=((not single or len(segments) == 1) and segments == expected[key]),
                        segments=len(segments), word_updates=result["word_updates"])
        except (OSError, RuntimeError, ValueError, threading.BrokenBarrierError) as e:
            return dict(id=key, match=False, error=type(e).__name__)

    keys = list(clips)
    log = io.StringIO()
    start = time.monotonic()
    with redirect_stdout(log), closing(RecognizerWorker(lambda: engine)) as worker, \
            service(worker, onsets[:width]) as address, ThreadPoolExecutor(max_workers=width) as pool:
        for offset in range(0, len(keys), width):
            wave = keys[offset:offset + width]
            barrier = threading.Barrier(len(wave))
            jobs = [pool.submit(test, key, barrier) for key in wave]
            rows.extend(job.result() for job in jobs)
    count = sum(row["match"] for row in rows)
    return dict(streams=width, cases=len(rows), matched=count, chunks=engine.calls, finals=engine.finals,
                elapsed_s=round(time.monotonic() - start, 3), last_wave=len(keys) % width or width,
                selector_errors=log.getvalue().count("ears session failed"),
                outcomes=rows)


def load(folder):
    clips = {}
    for item in corpus():
        key = item["id"]
        with wave.open(str(folder / (key + ".wav")), "rb") as w:
            if (w.getframerate(), w.getsampwidth(), w.getnchannels()) != (16000, 2, 1):
                raise ValueError("Use the 16 kHz mono PCM16 SAPI test set")
            data = w.readframes(w.getnframes())
            if not 0 < len(data) == 2 * w.getnframes() <= 32000 * 60:
                raise ValueError("Missing, truncated or oversize test audio")
            clips[key] = data
    return clips


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--clips", type=Path, default=Path("runs/asr-synthetic"))
    p.add_argument("--streams", type=int, choices=range(1, 17), nargs="+", default=[1, 2, 4, 8])
    p.add_argument("--delay-ms", type=int, default=2)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if not 0 <= args.delay_ms <= 50 or args.out.exists():
        p.error("Use a fresh output and a simulated chunk cost of 0..50 ms")
    clips = load(args.clips)
    import torch
    from importlib.metadata import version
    torch.set_num_threads(1)
    onsets = [SileroOnset.load(.9, 5) for _ in range(max(args.streams))]
    sync = Digest()
    expected = {key: reference(pcm, sync, onsets[0]) for key, pcm in clips.items()}
    cases = len(clips)
    runs = [trial(clips, expected, width, args.delay_ms, onsets) for width in args.streams]
    ok = all(r["cases"] == r["matched"] == r["finals"] == cases and r["chunks"] == sync.calls
             and not r["selector_errors"] for r in runs)
    result = dict(mode="CPU VAD with synthetic audio, deterministic chunk digests, no recognition or NPU",
                  silero=version("silero-vad"), torch=torch.__version__, vad_threshold=.9,
                  vad_start_frames=5, silence_ms=200, simulated_chunk_ms=args.delay_ms,
                  reference_chunks=sync.calls, reference_finals=sync.finals, passed=ok, trials=runs)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf8") as output:
        json.dump(result, output, indent=2)
        output.write("\n")
    for r in runs:
        print({k: v for k, v in r.items() if k != "outcomes"})
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
