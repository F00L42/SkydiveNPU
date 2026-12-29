"""Speculate only the visual prefix, once per confirmed speech onset."""
import asyncio
from copy import copy
import json

from .frames import now


def for_stream(session, run):
    """An older ASR peer must never see the new private reset header."""
    options = getattr(session, "o", {})
    if options.get("speech_prime") is not True or options.get("prime"):
        return
    try:
        peer = json.loads((run / "ears.ready").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(peer, dict) and peer.get("speech_start") is True and peer.get("vad") == "silero":
        return SpeechPrime(session)


def visual_prefix(session, frame):
    # Mirror FlashCUA.turn on a disposable history. Compaction can delete
    # turns, clear frame buffers and switch to thumbnails. A false onset
    # must never make any of those changes visible to the foreground turn.
    preview = copy(session)
    c = preview.ctx = copy(session.ctx)
    c.words_cache = {}
    c.turns = [copy(t) for t in session.ctx.turns]
    for t in c.turns:
        t.frame, t.small = copy(t.frame), copy(t.small)
    preview._compact_history()
    if session.shots:
        count, cut = 1, len(c.turns)
        while cut > c.cut and count < session.shots:
            cut -= 1
            count += c.turns[cut].frame is not None
        c.cut = cut
    ids, images, seen = c.prompt(len(c.turns), c.cut, copy(frame))
    return ids[:seen], images


class SpeechPrime:
    def __init__(self, session):
        self.session = session
        self.task = None
        self.image = None

    def start(self):
        s = self.session
        frame = s.latest
        if (not s.resting or s.said or s.busy or s.closed or frame is None
                or not s.fresh(frame) or now() - frame.at > 500
                or (self.task and not self.task.done())):
            return
        self.image = frame.ident
        self.task = asyncio.create_task(self._run(frame))

    def observe(self, frame):
        if frame.ident != self.image:
            self.cancel()

    def cancel(self):
        if self.task and not self.task.done() and not self.task.cancelling():
            self.task.cancel()

    async def close(self):
        self.cancel()
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)

    async def _run(self, frame):
        s = self.session
        try:
            ids, images = visual_prefix(s, frame)
            # Only the normal foreground turn can emit RIL. It still needs a
            # capture taken after the final ASR timestamp and a matching UUID
            # to reuse any precomputed image. Never forward the sampled token.
            async for _ in s._request(ids, images, 1, background=True):
                pass
        except asyncio.CancelledError:
            s.record("prewarm_cancel", frame=frame.n)
            raise
        except Exception as error:
            s.record("prewarm_failed", frame=frame.n, error=type(error).__name__)
