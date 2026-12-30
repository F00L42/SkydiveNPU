"""Check the actual ASR stream protocol over local named sockets, with synthetic PCM.

The Windows CPython build may lack socket.AF_UNIX. In that case use the OS
address functions on the same socket handle; all I/O stays in Python's socket
and the shipped worker. This does not exercise Linux locks or any audio device.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
import ctypes as C
import json
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from server.asr import probe
from server.asr.__main__ import multiplex
from server.asr.worker import RecognizerWorker

FAMILY = getattr(socket, "AF_UNIX", 1)
WINDOWS_ADAPTER = sys.platform == "win32" and not hasattr(socket, "AF_UNIX")


class EndRun(Exception):
    pass


class LocalSocket(socket.socket):
    """The WinSock adapter only handles a single short path in the trial directory."""
    path = None
    finish = None

    def _address(self, operation, path):
        if path != str(self.path) or not WINDOWS_ADAPTER or operation not in ("bind", "connect"):
            raise ValueError("unexpected socket operation")
        # Windows SDK afunix.h, struct sockaddr_un.
        raw = struct.pack("=H108s", FAMILY, path.encode("utf8"))
        w = C.WinDLL("ws2_32")
        call = getattr(w, operation)
        call.argtypes = C.c_size_t, C.c_void_p, C.c_int
        if call(self.fileno(), raw, len(raw)):
            raise C.WinError(w.WSAGetLastError())

    def bind(self, path):
        if WINDOWS_ADAPTER:
            return self._address("bind", path)
        return super().bind(path)

    def connect(self, path):
        if not WINDOWS_ADAPTER:
            return super().connect(path)
        timeout = self.gettimeout()
        try:
            self.setblocking(True)
            self._address("connect", path)
        finally:
            self.settimeout(timeout)

    def accept(self):
        if self.finish.is_set():
            raise EndRun
        if not WINDOWS_ADAPTER:
            return super().accept()
        w = C.WinDLL("ws2_32")
        take = w.accept
        take.argtypes = C.c_size_t, C.c_void_p, C.c_void_p
        take.restype = C.c_size_t
        handle = take(self.fileno(), None, None)
        if handle == C.c_size_t(-1).value:
            code = w.WSAGetLastError()
            if code == 10035:
                raise BlockingIOError
            raise C.WinError(code)
        return socket.socket(FAMILY, socket.SOCK_STREAM, 0, fileno=handle), None


class Marker:
    """One integral amplitude per utterance. No transcription or voice model."""
    stride, device, chunk = 7680, "cpu", [0, 8, 4]

    def warm(self):
        self.owner = threading.get_ident()
        self.calls = 0

    def generate(self, pcm, cache, final):
        if (threading.get_ident() != self.owner or ("tag" in cache) != final
                or (len(pcm) == self.stride) == final):
            raise ValueError("unexpected cache or worker")
        nonzero = pcm[pcm != 0] * 32
        if not len(nonzero) or not np.all(nonzero == nonzero[0]):
            raise ValueError("mixed channels")
        tag = int(nonzero[0])
        if not 1 <= tag <= 16 or cache.setdefault("tag", tag) != tag:
            raise ValueError("unexpected channel")
        self.calls += 1
        if final:
            time.sleep(.003)
            return str(tag)
        return ""

    def peak(self):
        return 0


def replay(path, slot, team, go):
    def tone(label):
        return np.full(8000, label * 1024, "<i2").tobytes()

    pcm = tone(slot) + bytes(9600) + tone(slot + 8)
    go.wait(timeout=10)
    result = probe.replay(path, pcm)
    expected = [dict(sentence=str(slot), last=500, end=700),
                dict(sentence=str(slot + 8), last=1300, end=1500)]
    if result["segments"] != expected or result["word_updates"] != 2 or result["audio_ms"] != 1300:
        raise ValueError(f"unexpected replay result (slot {slot}, TEAM {team})")


def trial(folder, team, repeat):
    folder.mkdir()
    path = folder / "ears.sock"
    if str(path).startswith("\\\\") or len(str(path).encode("utf8")) >= 108:
        raise ValueError("choose a short local output directory")
    if team:
        (folder / "ears.ready").write_text(json.dumps(dict(admission="request-fifo-v1", probe_drain=True)),
                                           encoding="utf8")
    stop = threading.Event()

    class Endpoint(LocalSocket):
        pass

    Endpoint.path = path
    Endpoint.finish = stop
    # Only replace the probe module's socket reference. The selector, worker
    # notification sockets, and the rest of the process keep the normal API.
    adapter = SimpleNamespace(AF_UNIX=FAMILY, socket=Endpoint, SHUT_WR=socket.SHUT_WR)
    marker = Marker()
    counts = {}
    errors = []

    def serve():
        try:
            if not team:
                marker.warm()
            multiplex(server, engine, 200, [None] * 8)
        except EndRun:
            return
        except BaseException as exc:
            errors.append(exc)

    use_engine = closing(RecognizerWorker(lambda: marker)) if team else nullcontext(marker)
    with use_engine as engine, Endpoint(FAMILY) as server, patch.object(probe, "socket", adapter):
        server.bind(str(path))
        server.listen(16)
        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            with ThreadPoolExecutor(max_workers=8) as clients:
                for n in (1, 2, 4, 6, 8):
                    for _ in range(repeat):
                        go = threading.Barrier(n)
                        records = [clients.submit(replay, path, slot, team, go) for slot in range(1, n + 1)]
                        for job in records:
                            job.result(timeout=90)
                    counts[str(n)] = n * repeat
        finally:
            stop.set()
            if thread.is_alive():
                with Endpoint(FAMILY) as end:
                    end.connect(str(path))
            thread.join(5)
        if thread.is_alive() or errors:
            raise RuntimeError("ASR selector did not finish") from (errors[0] if errors else None)
    num = sum(counts.values())
    if marker.calls != 4 * num:
        raise ValueError("unexpected number of generated chunks")
    return dict(sessions=num, utterances=2 * num, chunks=marker.calls, widths=counts)


def run(out, repeat):
    if not 1 <= repeat <= 100 or (not WINDOWS_ADAPTER and not hasattr(socket, "AF_UNIX")):
        raise ValueError("expected a named socket and 1..100 repetitions")
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        result = dict(schema="local-voice-socket-v1", platform=sys.platform,
                      winsock_adapter=WINDOWS_ADAPTER, repeat=repeat,
                      blocking=trial(Path(tmp) / "a", False, repeat),
                      worker=trial(Path(tmp) / "b", True, repeat))
    with (out / "result.json").open("x", encoding="utf8", newline="\n") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=10)
    options = parser.parse_args()
    print(json.dumps(run(options.out.resolve(), options.repeat)))
