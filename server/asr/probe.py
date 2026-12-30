"""Explicit ASR test data only. Prints the recognized sample text for scoring."""
import argparse
import json
import socket
import struct
import time
from pathlib import Path

from . import PROBE_DRAIN
from .stream import ms


class ReplayBusy(RuntimeError):
    pass


def replay_connected(client, pcm, *, realtime=False, asynchronous=False):
    """Play one test item. The asynchronous recognizer cancels pending work on EOF."""
    utterances = []
    pieces = 0

    def receive(message):
        nonlocal pieces
        if message.get("busy"):
            raise ReplayBusy("ASR replay did not fit the worker budget")
        if "words" in message:
            pieces += 1
        elif "sentence" in message:
            utterances.append({k: message[k] for k in ("sentence", "last", "end")})

    client.sendall(bytes(4))
    start = ms()
    data = pcm + bytes(32000)
    with client.makefile("rb") as reply:
        # Send a 20 ms block (640 bytes) at a time. For accelerated replay,
        # wait every 600 ms of test audio so compressed time does not fill
        # the live worker's 1.2 s backlog. Never flush the model cache early.
        for i in range(0, len(data), 640):
            block = data[i:i+640]
            offset = i + len(block)
            t = offset / 32
            if realtime:
                time.sleep(max(0, start + t - ms()) / 1e3)
            client.sendall(struct.pack("<Id", 8 + len(block), t) + block)
            if asynchronous and (offset == len(data) or not realtime and offset % 19200 == 0):
                client.sendall(struct.pack("<I", PROBE_DRAIN))
                for line in reply:
                    message = json.loads(line)
                    if message.get("drained") is True:
                        break
                    receive(message)
                else:
                    raise ConnectionError("ASR disconnected before probe completion")
        client.shutdown(socket.SHUT_WR)
        if not asynchronous:
            for line in reply:
                receive(json.loads(line))
    return dict(segments=utterances, word_updates=pieces, audio_ms=len(pcm)/32,
                elapsed_ms=round(ms() - start, 2))


def replay(sock, pcm, realtime=False):
    ready = Path(sock).with_name("ears.ready")
    info = json.loads(ready.read_text(encoding="utf8")) if ready.is_file() else {}
    team = info.get("admission") == "request-fifo-v1"
    if team and info.get("probe_drain") is not True:
        raise RuntimeError("Use the matching TEAM ASR service for this replay tool")
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(60)
        client.connect(str(sock))
        return replay_connected(client, pcm, realtime=realtime, asynchronous=team)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--wav", type=Path, required=True)
    p.add_argument("--realtime", action="store_true")
    a = p.parse_args()
    import soundfile as sf
    data, fs = sf.read(a.wav, dtype="int16")
    if fs != 16000 or data.ndim != 1:
        p.error("expected 16 kHz mono")
    result = replay(a.run / "ears.sock", data.astype("<i2").tobytes(), a.realtime)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["segments"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
