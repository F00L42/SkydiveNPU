"""Run a private Unix socket separate from the FlashCUA process."""
import argparse
import contextlib
import json
import logging
import os
from pathlib import Path
import signal
import socket
import struct
import sys

from .stream import Paraformer, SileroOnset, Stream, ms


def handle(conn, recognizer, silence_ms, onset=None):
    def emit(**event):
        conn.sendall((json.dumps(event) + "\n").encode())

    stream = None
    with conn.makefile("rb") as reader:
        while header := reader.read(4):
            if len(header) != 4:
                break
            size, = struct.unpack("<I", header)
            if size == 0:
                stream = Stream(recognizer, emit, silence_ms, onset)
                continue
            if stream is None or not 10 <= size <= 64008 or size % 2:
                raise ValueError("invalid audio message")
            body = reader.read(size)
            if len(body) != size:
                break
            stream.feed(struct.unpack_from("<d", body)[0], body[8:])


def serve(a):
    import fcntl

    a.run.mkdir(mode=0o700, parents=True, exist_ok=True)
    sock, ready = a.run / "ears.sock", a.run / "ears.ready"
    with (a.run / "ears.lock").open("a") as lock, socket.socket(socket.AF_UNIX) as server:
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
        onset = SileroOnset.load(a.vad_threshold, a.vad_start_frames) if a.vad == "silero" else None
        engine = Paraformer(a.model, a.device, a.frames, a.threads)
        engine.warm()
        from importlib.metadata import version
        info = dict(pid=os.getpid(), device=engine.device, model=a.model.name,
                    funasr=version("funasr"), silence_ms=a.silence_ms, chunk=engine.chunk, vad=a.vad,
                    warm_ms=round(ms() - start), peak_bytes=engine.peak())
        if onset is not None:
            info.update(silero_vad=version("silero-vad"), vad_device="cpu",
                        vad_threshold=onset.threshold, vad_start_frames=onset.frames)
        server.bind(str(sock))
        try:
            sock.chmod(0o600)
            server.listen(1)
            ready.write_text(json.dumps(info), encoding="utf-8")
            print("ears ready", json.dumps(info), flush=True)
            while True:
                conn, _ = server.accept()
                with conn:
                    try:
                        handle(conn, engine, a.silence_ms, onset)
                    except ConnectionError:
                        pass
                    except Exception as exc:
                        # Never print error arguments containing PCM or transcripts.
                        print("ears session failed", type(exc).__name__, flush=True)
                    finally:
                        if onset is not None:
                            onset.reset()
                print("ears session closed", json.dumps(dict(peak_bytes=engine.peak())), flush=True)
        finally:
            ready.unlink(missing_ok=True)
            sock.unlink(missing_ok=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--model", type=Path, default=os.getenv("ASR_MODEL"))
    p.add_argument("--device", default=os.getenv("ASR_DEVICE", "npu:0"))
    p.add_argument("--frames", type=int, choices=(8, 10), default=10)
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--silence-ms", type=float, default=os.getenv("SILENCE_MS", "200"))
    p.add_argument("--vad", choices=("level", "silero"), default="level",
                   help="add CPU Silero VAD before speech onset only")
    p.add_argument("--vad-threshold", type=float, default=.5)
    p.add_argument("--vad-start-frames", type=int, choices=range(1, 9), default=3,
                   help="consecutive 32 ms windows required for speech onset")
    a = p.parse_args()
    if not a.model:
        p.error("set ASR_MODEL or --model")
    if not 30 <= a.silence_ms <= 5000 or a.threads < 1:
        p.error("invalid silence or thread count")
    if not 0 < a.vad_threshold < 1:
        p.error("--vad-threshold must be between 0 and 1")
    if os.environ.get("ASR_DIR"):
        sys.path.insert(0, str(Path(os.environ["ASR_DIR"]).resolve()))
    logging.disable(logging.WARNING)
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with contextlib.suppress(KeyboardInterrupt):
        serve(a)


if __name__ == "__main__":
    main()
