"""Explicit ASR test data only. Prints the recognized sample text for scoring."""
import argparse
import json
import socket
import struct
import time
from pathlib import Path

from .stream import ms


def replay(sock, pcm, realtime=False):
    utterances = []
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(60)
        client.connect(str(sock))
        client.sendall(bytes(4))
        start = ms()
        data = pcm + bytes(32000)
        # A 20 ms block of 16 kHz mono int16 contains 640 bytes.
        for i in range(0, len(data), 640):
            block = data[i:i+640]
            t = (i + len(block)) / 32
            if realtime:
                time.sleep(max(0, start + t - ms()) / 1e3)
            client.sendall(struct.pack("<Id", 8 + len(block), t) + block)
        client.shutdown(socket.SHUT_WR)
        pieces = 0
        with client.makefile("rb") as reply:
            for line in reply:
                m = json.loads(line)
                if "words" in m:
                    pieces += 1
                elif "sentence" in m:
                    utterances.append({k: m[k] for k in ("sentence", "last", "end")})
    return dict(segments=utterances, word_updates=pieces, audio_ms=len(pcm)/32,
                elapsed_ms=round(ms() - start, 2))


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
