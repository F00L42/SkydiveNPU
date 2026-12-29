"""Audio framing, speech activity and per-utterance Paraformer cache."""
from collections import deque
import math
import time

import numpy as np


def ms():
    return time.perf_counter() * 1000


class SileroOnset:
    """Gate speech onset on consecutive 32 ms windows. Private to a single slot."""

    def __init__(self, probability, reset_states, threshold=.5, frames=3):
        if not 0 < threshold < 1 or not 1 <= frames <= 8:
            raise ValueError("invalid VAD threshold or onset length")
        self.probability, self.reset_states = probability, reset_states
        self.threshold, self.frames = threshold, frames
        self.reset()

    @classmethod
    def load(cls, threshold, frames):
        # Use the installed wheel's CPU TorchScript weights directly. Importing
        # silero_vad changes the process-wide torch thread count for Paraformer.
        from importlib.metadata import distribution
        import torch

        path = distribution("silero-vad").locate_file("silero_vad/data/silero_vad.jit")
        model = torch.jit.load(str(path), map_location="cpu").eval()

        @torch.no_grad()
        def probability(window):
            return float(model(torch.from_numpy(window), 16000).item())

        probability(np.zeros(512, np.float32))
        return cls(probability, model.reset_states, threshold, frames)

    def reset(self):
        self.reset_states()
        self.buffer = np.empty(0, np.float32)
        self.hits = self.early_hits = 0
        self.early = False

    def feed(self, block):
        # Stream passes exactly 160 samples. Keep the remainder for the
        # next non-overlapping 512-sample window, regardless of packet size.
        self.early = False
        self.buffer = np.concatenate((self.buffer, block))
        if len(self.buffer) < 512:
            return False
        window, self.buffer = self.buffer[:512], self.buffer[512:]
        score = self.probability(window)
        self.hits = self.hits + 1 if score >= self.threshold else 0
        # This earlier point pins a waveform only. It never authorizes ASR.
        self.early_hits = self.early_hits + 1 if score >= .5 else 0
        self.early = self.threshold >= .5 and self.frames >= 3 and self.early_hits >= 3
        return self.hits >= self.frames


class Stream:
    """Receive 16 kHz mono PCM. All last/end times remain on the client's clock."""

    def __init__(self, recognizer, emit, silence_ms=200, onset=None, *, notify_start=False):
        self.recognizer, self.emit, self.silence_ms = recognizer, emit, silence_ms
        self.onset = onset
        self.notify_start = notify_start
        self.reset()

    def reset(self):
        if hasattr(self.recognizer, "invalidate"):
            self.recognizer.invalidate()
        self.floor = -60.0
        self.loud = 0
        self.active = False
        self.last = self.previous = None
        self.odd = np.empty(0, np.float32)
        self.preroll = deque(maxlen=30)
        self.candidate = self.candidate_last = None
        self.pending, self.words, self.cache = [], [], {}
        if self.onset is not None:
            self.onset.reset()

    def infer(self, final, end=None):
        # A delayed confirmation can release more than a stride. Preserve
        # the original cache boundaries, including the short final flush.
        n = len(self.pending) if final else math.ceil(self.recognizer.stride / 160)
        pcm = np.concatenate(self.pending[:n])
        del self.pending[:n]
        if hasattr(self.recognizer, "submit"):
            self.recognizer.submit(pcm, self.cache, self.words, final, self.last, end)
            return
        piece = self.recognizer.generate(pcm, self.cache, final)
        if piece:
            self.words.append(piece)
            self.emit(words=piece, at=ms())

    def feed(self, end, data):
        if not math.isfinite(end):
            raise ValueError("invalid audio timestamp")
        # A long microphone pause must not join two commands or submit a stale one.
        length = len(data) / 32
        if self.previous is not None and (end < self.previous or end - length - self.previous > 1000):
            self.reset()
        self.previous = end
        pcm = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768
        pcm = np.concatenate((self.odd, pcm))
        usable = len(pcm) // 160 * 160
        self.odd = pcm[usable:]
        blocks = pcm[:usable].reshape(-1, 160)
        levels = 10 * np.log10(np.mean(blocks**2, axis=1) + 1e-10)
        for i, (block, db) in enumerate(zip(blocks, levels)):
            t = end - (len(pcm) - (i + 1) * 160) / 16
            # Same 10 ms floor, three-frame onset and 300 ms lead-in as ears.py.
            self.floor = .3 * self.floor + .7 * db if db < self.floor else min(self.floor + .02, -30)
            on = db > max(self.floor + 12, -52)
            self.loud = self.loud + 1 if on else 0
            if self.active:
                self.pending.append(block)
            else:
                self.preroll.append(block.copy())
                confirmed = self.onset is None or self.onset.feed(block)
                if self.candidate is not None:
                    if on:
                        self.candidate_last = t
                    # At most 800 ms in 10 ms blocks, including the initial
                    # 300 ms. Discard unconfirmed sound across a sentence gap.
                    if t - self.candidate_last >= self.silence_ms:
                        self.preroll.clear()
                        self.candidate = self.candidate_last = None
                    elif len(self.candidate) >= 80:
                        self.candidate = self.candidate_last = None
                    else:
                        self.candidate.append(self.preroll[-1])
                if not confirmed or self.loud < 3:
                    if (self.onset is not None and self.onset.early and self.loud >= 3
                            and self.candidate is None):
                        self.candidate = list(self.preroll)
                        self.candidate_last = t
                    continue
                self.active = True
                if self.notify_start:
                    self.emit(speech_start=t)
                if self.onset is not None:
                    self.onset.reset()
                self.pending.extend(self.candidate or self.preroll)
                self.candidate = self.candidate_last = None
                self.preroll.clear()
            if on:
                self.last = t
            final = t - self.last >= self.silence_ms
            if final or len(self.pending) * 160 >= self.recognizer.stride:
                self.infer(final, t)
            if final:
                # The async worker owns its words list until its final chunk.
                text = "" if hasattr(self.recognizer, "submit") else "".join(self.words).strip()
                if text:
                    self.emit(sentence=text, last=self.last, end=t, at=ms())
                self.active = False
                self.words, self.cache = [], {}


class Paraformer:
    """Adapter for FunASR's online model.generate(cache=..., is_final=...)."""

    def __init__(self, path, device, frames=10, threads=4):
        if not path.is_dir():
            raise FileNotFoundError("ASR_MODEL must be a local model directory")
        import torch
        if device.startswith("npu"):
            import torch_npu  # noqa: F401
            torch.npu.set_device(device)
        from funasr import AutoModel
        self.torch = torch
        self.model = AutoModel(model=str(path.resolve()), device=device, ncpu=threads,
                               disable_update=True, disable_pbar=True, batch_size=1)
        self.device = str(next(self.model.model.parameters()).device)
        if torch.device(self.device).type != torch.device(device).type:
            raise RuntimeError(f"ASR device mismatch: requested {device}, loaded {self.device}")
        self.chunk = [0, frames, frames // 2]
        self.stride = 960 * frames

    def generate(self, pcm, cache, final):
        # FunASR 1.4.30 stores this call's cache in AutoModel.kwargs. It
        # contains the frontend waveform, encoder, decoder and residual PCM.
        # Only the originating Stream should retain it, even after an error.
        try:
            result = self.model.generate(input=pcm, cache=cache, is_final=final,
                                         chunk_size=self.chunk, encoder_chunk_look_back=4,
                                         decoder_chunk_look_back=1, disable_pbar=True)
        finally:
            getattr(self.model, "kwargs", {}).pop("cache", None)
        return "".join(item.get("text", "") for item in result or [])

    def warm(self):
        cache = {}
        self.generate(np.zeros(self.stride, np.float32), cache, False)
        self.generate(np.zeros(3200, np.float32), cache, True)

    def peak(self):
        if self.device.startswith("npu"):
            return self.torch.npu.max_memory_allocated()
        return None
