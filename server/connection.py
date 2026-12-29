"""One authenticated Live link. Its decoder, command queues and ASR stream die together."""
import asyncio
import contextlib
import json
import math
import struct
import uuid

from .asr import ONSET_HEADER
from .frames import Decoder, now, wire
from .scheduler import Desktop, PROTOCOL
from .speech_prime import for_stream


class Ears:
    def __init__(self, path, session, desktop=None):
        self.path, self.s = path, session
        self.desktop = desktop
        self.audio_until = -math.inf
        self.writer = self.task = None
        self.retry, self.warned = 0, False
        self.prime = None

    def unavailable(self):
        if not self.warned:
            self.warned = True
            self.s.record("asr_unavailable")
            self.s.link.send(wire.LOG, wire.ctrl(error="ASR unavailable; text commands still work"))
        self.retry = now() + 2000

    async def audio(self, b):
        if len(b) < 14 or len(b) > 64012 or len(b) % 2:
            return
        end, = struct.unpack_from("<d", b, 4)
        if not math.isfinite(end):
            return
        # 16 kHz, mono PCM16. Drop even a partial packet from before a stop.
        if self.desktop and (self.desktop.retiring or end - (len(b) - 12) / 32 < self.audio_until):
            return
        if self.writer is None and now() >= self.retry:
            if not self.path.exists() or not hasattr(asyncio, "open_unix_connection"):
                self.unavailable()
                return
            try:
                reader, self.writer = await asyncio.wait_for(
                    asyncio.open_unix_connection(str(self.path)), timeout=.25)
                if not self.desktop:
                    self.prime = for_stream(self.s, self.path.parent)
                self.writer.write(struct.pack("<I", ONSET_HEADER if self.prime else 0))
                self.task = asyncio.create_task(self.read(reader))
                self.warned = False
                self.s.record("asr_connected")
            except (OSError, asyncio.TimeoutError):
                self.unavailable()
                return
        if self.writer is None:
            return
        try:
            # Drop the sequence number. The timestamp is in client milliseconds.
            self.writer.write(struct.pack("<I", len(b) - 4) + b[4:])
            if self.writer.transport.get_write_buffer_size() > 64000:
                raise ConnectionError("ASR stalled")
        except OSError:
            await self.close()
            self.unavailable()

    async def read(self, reader):
        try:
            while line := await reader.readline():
                m = json.loads(line)
                if self.desktop and self.desktop.retiring:
                    continue
                if self.desktop and m.get("busy"):
                    self.s.record("asr_busy")
                    self.desktop.fail("ASR busy", asr_error=True)
                elif "speech_start" in m:
                    if self.prime:
                        self.prime.start()
                elif "sentence" in m:
                    if m["sentence"].strip():
                        if self.prime:
                            self.prime.cancel()
                        (self.desktop or self.s).heard(m)
                        self.s.record("heard")
                else:
                    self.s.link.send(wire.LOG, wire.ctrl(words=m["words"]))
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            pass
        finally:
            if self.prime:
                await self.prime.close()
            if self.writer:
                self.writer.close()
                self.writer = None
                self.unavailable()

    async def close(self):
        if self.writer:
            self.writer.close()
            self.writer = None
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        self.prime = None


def client_options(o):
    """Only desktop geometry and description come from the peer. Never enable dump."""
    out = {}
    if "machine" in o and isinstance(o["machine"], str):
        out["machine"] = o["machine"][:512]
    if "sizes" in o:
        out["sizes"] = [pair(size) for size in o["sizes"]]
    if "units" in o:
        out["units"] = pair(o["units"])
    return out


def pair(size):
    if (not isinstance(size, list) or len(size) != 2
            or not all(type(n) is int and 2 <= n <= 65535 for n in size)):
        raise ValueError("invalid dimensions")
    return size


async def receive(s, ears):
    decoder = Decoder(s.link, s.record)
    desk = ears.desktop
    while True:
        msg = await asyncio.to_thread(s.link.recv, 100)
        if not msg:
            continue
        kind, b = msg
        t = now()
        if kind == wire.FRAME:
            frame = decoder.parse(t, b)
            if frame is not None:
                s.frame(frame)
                if ears.prime:
                    ears.prime.observe(s.latest)
            elif desk and decoder.lost:
                # A gap invalidates the whole dependent chain until the next keyframe.
                s.latest = None
                s.wake.set()
        elif kind == wire.SAY:
            if desk:
                raise ValueError("request FIFO requires ordered text with a frame fence")
            stamp, text = wire.parse_say(b)
            if ears.prime:
                ears.prime.cancel()
            s._say(t, stamp, text)
            s.record("say")
        elif kind == wire.AUDIO:
            await ears.audio(b)
        elif kind == wire.CTRL:
            m = json.loads(b)
            if desk and ("stop" in m or "audio_close" in m):
                floor = m["audio_until"]
                if not math.isfinite(floor):
                    raise ValueError("invalid audio fence")
                ears.audio_until = max(ears.audio_until, floor)
                if "stop" in m:
                    s.record("stop")
                    desk.stop()
                await ears.close()
                if "stop" in m:
                    await desk.retire()
                continue
            if desk and "say" in m:
                if (not isinstance(m["say"], str) or type(m["min_frame"]) is not int
                        or not 0 <= m["min_frame"] < wire.NONE or not math.isfinite(m["stamp"])):
                    raise ValueError("invalid text fence")
                desk.say(t, m["stamp"], m["say"], m["min_frame"])
                s.record("say")
                continue
            if ("stop" in m or "options" in m) and ears.prime:
                ears.prime.cancel()
            if "options" in m:
                m["options"] = client_options(m["options"])
            if "stop" in m:
                s.record("stop")
            if "error" in m:
                s.record("client_error", action=int(m["act"]))
            if "did" in m:
                s.record("did", action=int(m["did"]))
            s._control(t, m)
            if "stop" in m:
                # The separate recognizer can still have part of a sentence
                # queued. Retire this reader before forwarding any new audio.
                # The microphone stays on and the next packet starts a stream.
                await ears.close()


async def connected(link, run, factory, *, initial=(), activity=None, scheduler=None):
    session_id = "live" + uuid.uuid4().hex
    with (run / "events.jsonl").open("a", encoding="utf-8", buffering=1) as log:
        def record(kind, **fields):
            # Captures, audio packets, heartbeats and passive status checks
            # do not extend a turn while another user is waiting.
            if activity and kind in ("say", "heard", "did"):
                activity()
            row = dict(session=session_id, at=round(now(), 3), kind=kind, **fields)
            log.write(json.dumps(row) + "\n")

        tasks, ears = [], None
        idle = False
        try:
            record("connect", rtt_ms=link.rtt())
            if scheduler:
                link.send(wire.LOG, wire.ctrl(admission=PROTOCOL, epoch=0, session=session_id))
            s = factory(link, record)
            # FlashCUA builds request and image cache keys from Session.name.
            # Use the same unique namespace as the redacted event stream.
            if hasattr(s, "name"):
                s.name = session_id
            for options in initial:
                s._control(now(), options)
            desktop = Desktop(s, scheduler) if scheduler else None
            ears = Ears(run / "ears.sock", s, desktop)
            tasks = [asyncio.create_task(receive(s, ears)),
                     asyncio.create_task((desktop or s).run())]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except asyncio.CancelledError as exc:
            idle = exc.args == ("idle timeout",)
            raise
        except ConnectionError:
            pass
        except Exception as e:
            # Upstream exceptions may contain user text, so keep the type only.
            record("failed", error=type(e).__name__)
            with contextlib.suppress(ConnectionError):
                link.send(wire.LOG, wire.ctrl(error="Session failed: " + type(e).__name__))
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if ears:
                await ears.close()
            if idle:
                record("idle_timeout")
                with contextlib.suppress(ConnectionError):
                    link.send(wire.LOG, wire.ctrl(error="idle timeout"))
                    # Flush only AFTER stopping input, ASR and generation.
                    await asyncio.sleep(.15)
            await asyncio.to_thread(link.close)
            record("disconnect")
