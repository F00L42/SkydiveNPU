"""One authenticated Live link. Its decoder, command queues and ASR stream die together."""
import asyncio
import contextlib
import hashlib
import json
import math
import re
import struct
import uuid

from .asr import ONSET_HEADER
from .frames import Decoder, Missing, now, wire
from .scheduler import Desktop, PROTOCOL
from .speech_prime import for_stream


class BridgeClosures(asyncio.DatagramProtocol):
    """Best-effort, loopback-only notification of a terminated TLS bridge.

    The gateway retains 32 random bytes. Only their digest is sent through
    the upgraded connection and bound to one receive task. No request can
    open a session here. Unknown, duplicate and late notices have no effect.
    QUIC cleanup remains authoritative if no notification arrives.
    """
    def __init__(self):
        self.readers = {}

    def bind(self, marker, desktop):
        if (not isinstance(marker, str) or not re.fullmatch("[0-9a-f]{64}", marker)
                or marker in self.readers):
            raise ValueError("Invalid bridge registration")
        reader = asyncio.current_task()
        self.readers[marker] = (reader, desktop)

        def forget(task):
            entry = self.readers.get(marker)
            if entry and entry[0] is task:
                self.readers.pop(marker)

        reader.add_done_callback(forget)

    def datagram_received(self, data, addr):
        if addr[0] != "127.0.0.1" or len(data) != 32:
            return
        entry = self.readers.get(hashlib.sha256(data).hexdigest())
        if not entry:
            return
        reader, desk = entry
        if reader.done() or reader.cancelling():
            return
        # Fence the desktop synchronously on the scheduler's event loop.
        # Its normal cancellation path awaits generation abort, closes ASR
        # and drains the reader before returning the online slot.
        reader.cancel()
        with contextlib.suppress(ConnectionError):
            desk.stop()
        desk.session.record("gateway_disconnect")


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
                timing = m.pop("timing", None)
                if self.desktop and isinstance(timing, dict):
                    # Only locally measured numbers from the ASR socket.
                    fields = {k: timing.get(k) for k in ("queue_ms", "run_ms", "deliver_ms")}
                    if (type(timing.get("final")) is bool
                            and all(type(v) in (int, float) and math.isfinite(v) and v >= 0
                                    for v in fields.values())):
                        self.s.record("asr_chunk", final=timing["final"], **fields)
                # Private timing-only messages never become partial words or
                # otherwise cross the desktop link.
                if not m:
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


def _read(decoder, decoding):
    packet = decoder.link.recv(100)
    if not packet:
        return None
    kind, data = packet
    t = now()
    if kind == wire.FRAME:
        # Fence expensive, image-bearing updates. A valid header-only
        # heartbeat preserves the pixels. Briefly fencing every heartbeat
        # would let later requests overtake a ready FIFO head at 10 Hz.
        if decoding is not None and len(data) > wire._frame.size:
            decoding.set()
        data = decoder.decode(t, data)
        if decoding is not None and isinstance(data, Missing):
            decoding.set()
    return kind, data, t


async def receive(s, ears, workers=None):
    """One outstanding receive OR decode per desktop. Never queue a chain of deltas."""
    decoder = Decoder(s.link, s.record)
    desk = ears.desktop
    registered = False
    loop = asyncio.get_running_loop()
    while True:
        msg = await loop.run_in_executor(workers, _read, decoder, desk.decoding if desk else None)
        if not msg:
            continue
        kind, b, t = msg
        del msg
        if kind == wire.FRAME:
            # Only the loop can change the decoder base, ACKs, logs or ASR.
            frame = decoder.commit(b)
            del b
            if desk:
                desk.decoding.clear()
                s.wake.set()  # even a duplicate releases the frame fence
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
            if "bridge" in m:
                if not desk or registered or set(m) != {"bridge"} or not desk.scheduler.bridges:
                    raise ValueError("Unexpected bridge registration")
                desk.scheduler.bridges.bind(m["bridge"], desk)
                registered = True
                continue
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


async def connected(link, run, factory, *, initial=(), activity=None, scheduler=None, workers=None):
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
            record("connect", rtt_ms=link.rtt(),
                   instance_id=scheduler.instance_id if scheduler else None)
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
            tasks = [asyncio.create_task(receive(s, ears, workers)),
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
