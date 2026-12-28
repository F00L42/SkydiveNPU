import asyncio
import json
import queue
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

from server.connection import Ears, client_options, connected, receive
from server.frames import Decoder, now, wire
from server.live import arguments

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "upstream/FlashCUA/ril"))
from frame_codec import delta_frame


class Link:
    def __init__(self):
        self.rx = queue.Queue()
        self.tx = asyncio.Queue()
        self.closed = False

    def send(self, k, b):
        self.tx.put_nowait((k, b))

    def recv(self, ms):
        try:
            msg = self.rx.get(timeout=ms / 1000)
        except queue.Empty:
            return None
        if msg is None:
            raise ConnectionError()
        return msg

    def close(self):
        self.closed = True

    def rtt(self):
        return 5

    async def get(self, expected):
        k, b = await asyncio.wait_for(self.tx.get(), 1)
        assert k == expected
        return wire.parse_tokens(b) if k == wire.TOKENS else json.loads(b)


def nop(*a, **kw):
    pass


def pack(n, data, base=wire.NONE, acted=0, w=128, h=64):
    return wire.frame(n, now(), base, w, h, acted, data)


@pytest.mark.parametrize("random", [True, False])
def test_decode(random):
    link = Link()
    d = Decoder(link, nop)
    first = np.zeros((64, 128, 3), np.uint8)
    other = first.copy()
    other[32:, 96:] = np.random.default_rng(31).integers(0, 255, (32, 32, 3), np.uint8) if random else 78
    old = d.parse(now(), pack(0, wire.whole(first.tobytes())))
    body = delta_frame(other, first, "1", "0")[1]
    new = d.parse(now(), pack(1, body, 0, 1))
    assert new.raw == other.tobytes() and old.raw == first.tobytes()
    assert new.acted == 1 and new.view == 2
    assert d.parse(now(), pack(2, b"", 1, 1)).raw is new.raw
    assert d.parse(now(), pack(2, body, 1)) is None  # duplicate
    assert d.parse(now(), pack(4, b"", 3)) is None
    assert d.parse(now(), pack(5, b"", 2)) is None  # awaiting KEY1
    assert json.loads(link.tx.get_nowait()[1])["resync"] == 4
    assert d.parse(now(), pack(6, wire.whole(other.tobytes()))).raw == new.raw
    assert Decoder(link, nop).parse(now(), pack(7, b"", 6)) is None


@pytest.mark.parametrize("packet", [
    b"truncated", pack(1, b"RTD1", 0), pack(1, b"x", 0),
    pack(1, wire.whole(bytes(32))), pack(1, wire.whole(bytes(24577))),
    pack(1, wire.whole(bytes(24576)) + b"garbage"),
    pack(1, b"RTD1" + struct.pack("<HHI", 32, 0, 0) + b"\x01", 0),
    pack(1, b"RTD1" + struct.pack("<HHI", 32, 0, 1) + b"\x01", 0),
])
def test_bad_frames_request_resync(packet):
    link = Link()
    d = Decoder(link, nop)
    d.parse(now(), pack(0, wire.whole(bytes(24576))))
    assert d.parse(now(), packet) is None
    assert "resync" in json.loads(link.tx.get_nowait()[1])


def test_targets_and_private_log(tmp_path):
    from server.replay import Replay

    def factory(link, record):
        return Replay(link, record, None, bytes.fromhex("ff5064"), 2)

    async def go():
        link = Link()
        task = asyncio.create_task(connected(link, tmp_path, factory))
        assert await link.get(wire.LOG) == {"units": [1279, 735]}
        link.rx.put((wire.CTRL, wire.ctrl(options={"units": [128, 64]})))
        assert await link.get(wire.LOG) == {"units": [127, 63]}
        link.rx.put((wire.CTRL, wire.ctrl(ping=15)))
        assert (await link.get(wire.LOG))["pong"] == 15
        link.rx.put((wire.AUDIO, bytes(14)))
        assert "ASR unavailable" in (await link.get(wire.LOG))["error"]
        link.rx.put((wire.SAY, wire.say(0, "绝密指令")))
        for i, x in enumerate([20, 96, None, None]):
            pic = np.zeros((64, 128, 3), np.uint8)
            if x:
                pic[24:33, x-4:x+5] = [255, 80, 100]
            n = 2 * i
            link.rx.put((wire.FRAME, pack(n, wire.whole(pic), acted=i)))
            first = await link.get(wire.TOKENS)
            final = await link.get(wire.TOKENS)
            assert first[:-1] == final[:-1] and len(first) == min(i+1, 3)
            assert first[-1][:3] == (i+1, n, False)
            assert final[-1][:3] == (i+1, n, True) and final[-1][3].startswith(first[-1][3])
            if x:
                assert final[-1][3] == f"«click!{x},28»"
            else:
                assert final[-1][3].startswith("«type!" if i == 2 else "«done!")
            if i == 0:
                link.rx.put((wire.FRAME, pack(1, b"", 0, acted=0)))
                await asyncio.sleep(.025)
                assert link.tx.empty()
                link.rx.put((wire.CTRL, wire.ctrl(did=1, done=2)))
        link.rx.put(None)
        await task
        assert link.closed

    asyncio.run(go())
    text = (tmp_path / "events.jsonl").read_text()
    assert "绝密" not in text and "\\u7edd" not in text and "click" not in text


def test_options_and_cli():
    assert client_options({"dump": True, "audio": "hack", "units": [1280, 736]}) == {"units": [1280, 736]}
    with pytest.raises(ValueError):
        client_options({"units": [-1, 3]})
    a = arguments(["--run", "tmp", "--model", "Q", "--", "--max-model-len", "16384"])
    assert a.engine_args == ["--max-model-len", "16384"]


def test_audio_packet_and_sentence(monkeypatch, tmp_path):
    sent = []

    class Writer:
        def __init__(self):
            self.transport = self

        def get_write_buffer_size(self):
            return 0

        def write(self, data):
            sent.append(data)

        def close(self):
            pass

    async def go():
        lines = asyncio.StreamReader()

        async def connect(path):
            return lines, Writer()

        monkeypatch.setattr(asyncio, "open_unix_connection", connect, raising=False)
        heard = []
        session = type("Session", (), dict(link=Link(), record=nop, heard=heard.append))()
        e = Ears(tmp_path, session)
        chunk = struct.pack("<Idh", 7, 29.5, 17)
        await e.audio(chunk)
        assert sent == [bytes(4), struct.pack("<I", 10) + chunk[4:]]
        lines.feed_data(wire.ctrl(words="停") + b"\n")
        assert (await session.link.get(wire.LOG))["words"] == "停" and not heard
        sentence = dict(sentence="停止", last=35, end=235)
        lines.feed_data(wire.ctrl(**sentence) + b"\n")
        await asyncio.sleep(.01)
        assert heard == [sentence]
        await e.close()

    asyncio.run(go())


def test_stop_discards_old_recognizer_and_reopens_on_next_audio(monkeypatch, tmp_path):
    from unittest.mock import Mock

    async def go():
        opened = []
        async def connect(path):
            reader, writer = asyncio.StreamReader(), Mock()
            writer.transport.get_write_buffer_size.return_value = 0
            opened.append((reader, writer))
            return reader, writer

        monkeypatch.setattr(asyncio, "open_unix_connection", connect, raising=False)
        session = Mock(link=Link())
        ears = Ears(tmp_path, session)
        task = asyncio.create_task(receive(session, ears))
        chunk = struct.pack("<Idh", 2, 17., 1)
        try:
            for packet in [(wire.AUDIO, chunk), (wire.CTRL, wire.ctrl(stop=True)),
                           (wire.AUDIO, chunk), (wire.CTRL, wire.ctrl(ping=123))]:
                session.link.rx.put(packet)
            async with asyncio.timeout(2):
                while session._control.call_count < 2:
                    await asyncio.sleep(.01)
            (first, closed), (second, current) = opened
            closed.close.assert_called_once()
            assert current.write.call_args_list[0].args == (bytes(4),)
            first.feed_data(wire.ctrl(sentence="old", last=11, end=13) + b"\n")
            fresh = dict(sentence="new", last=17, end=20)
            second.feed_data(wire.ctrl(**fresh) + b"\n")
            async with asyncio.timeout(2):
                while not session.heard.called:
                    await asyncio.sleep(.01)
            session.heard.assert_called_once_with(fresh)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await ears.close()

    asyncio.run(go())
