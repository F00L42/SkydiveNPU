"""Offline Windows test peer. Only the two models and Unix-socket transport are simulated."""
import argparse
import asyncio
import contextlib
import os
from pathlib import Path
import secrets
import socket
import threading
from unittest.mock import patch

import numpy as np
from PIL import ImageColor

from bench.parallel import BOXES, COLORS, GRID, LABELS, clip
from client.reference import DLL
from server import live
from server.asr.__main__ import multiplex
from server.asr.worker import RecognizerWorker
from server.replay import Replay


class TemplateASR:
    """Recognize exact segments of test clips, without knowing the sending client."""
    stride, device, chunk = 9600, "cpu", [0, 10, 5]

    def __init__(self, folder):
        self.patterns = []
        clips = [clip(folder / f"{i+1}.wav")[0] for i in range(8)]
        for data in clips:
            # SAPI may reuse the exact prefix/suffix even between distinct
            # commands. Require a unique, non-silent sample around the noun.
            windows = [data[j:j+2560] for j in range(32000, 44800, 320)]
            samples = [p for p in windows if len(p) == 2560 and sum(p in d for d in clips) == 1]
            if not samples:
                raise ValueError("Expected eight distinct SAPI voice commands")
            self.patterns.append(max(samples, key=lambda p: np.std(np.frombuffer(p, "<i2"))))

    def warm(self):
        pass

    def peak(self):
        return 0

    def generate(self, pcm, cache, final):
        data = cache.setdefault("pcm", bytearray())
        data.extend((pcm * 32768).astype("<i2").tobytes())
        if final:
            matches = [LABELS[i] for i, sample in enumerate(self.patterns) if sample in data]
            if len(matches) == 1:
                return f"请点击{matches[0]}按钮。"
        return ""


class BoardModel(Replay):
    """No client id or expected coordinates. Re-read the image after every click."""
    def __init__(self, link, record):
        super().__init__(link, record, [])
        self.delay_ms = 650

    def program(self, f):
        pixels = np.frombuffer(f.raw, np.uint8).reshape(f.h, f.w, 3)
        matches = [i for i, label in enumerate(LABELS) if label in self.text]
        if len(matches) == 1 and (f.w, f.h) == (1280, 736):
            color = ImageColor.getrgb(COLORS[matches[0]])
            for x, y, right, bottom in GRID + BOXES:
                cy = (y + bottom) // 2
                if tuple(pixels[cy, x+2]) != color or tuple(pixels[y+2, x+40]) != color:
                    continue
                if not self.index:
                    return f"«click!{(x + right) // 2},{cy}»"
                if tuple(pixels[cy, x+30]) == color:
                    return '«done!"OK"»'
        return '«fail!"unrecognized board"»'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--audio", type=Path, required=True)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--transport", type=Path, default=DLL)
    a = p.parse_args()
    a.run.mkdir(mode=0o700, parents=True, exist_ok=False)
    os.environ["LIVENET"] = str(a.transport.resolve(strict=True))
    os.environ["LIVE_KEY"] = secrets.token_hex(32)
    (a.run / "live.key").write_text(os.environ["LIVE_KEY"], encoding="ascii")
    (a.run / "ears.sock").touch()
    args = live.arguments(["--run", str(a.run), "--port", str(a.port), "--clients", "8",
                           "--model-seqs", "4", "--target-rgb", "ff5064"])
    with socket.socket() as listener, contextlib.closing(RecognizerWorker(lambda: TemplateASR(a.audio))) as worker:
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        threading.Thread(target=multiplex, args=(listener, worker, 200, [None]*8), daemon=True).start()

        def connect(_):
            return asyncio.open_connection(*listener.getsockname())

        with patch.object(asyncio, "open_unix_connection", connect, create=True):
            asyncio.run(live.serve(args, replay_factory=BoardModel))


if __name__ == "__main__":
    main()
