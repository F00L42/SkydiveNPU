"""Construction and negative controls for the archived v3 comparison."""
import asyncio
import json
import struct
from types import SimpleNamespace

import pytest

from bench import legacy_matrix as lab
from client.reference import wire


def test_queued_handshake_must_not_include_media():
    a, b = lab.Channel.pair(wire)
    b.send(wire.LOG, wire.ctrl(queue=1))
    a.send(wire.CTRL, wire.ctrl(ping=1))
    assert a.queued == 1 and a.early == 0
    a.send(wire.CTRL, wire.ctrl(say="early"))
    a.send(wire.SAY, wire.say(50, "early"))
    a.send(wire.FRAME, wire.frame(0, 3, wire.NONE, 32, 32, 0, b""))
    a.send(wire.AUDIO, bytes(32))
    assert a.early == 4
    b.send(wire.LOG, wire.ctrl(units=[1279, 735]))
    a.send(wire.SAY, wire.say(51, "after"))
    assert a.early == 4 and a.granted
    assert a.frames == [(0, wire.NONE, 0)]
    assert b.recv(0)[0] == wire.CTRL


def test_duplicate_only_complete_messages_and_close():
    a, b = lab.Channel.pair(wire)
    for final in (False, True):
        data = wire.tokens([(1, 0, final, b"demo")])
        b.send(wire.TOKENS, data)
        assert a.recv(0) == (wire.TOKENS, data)
        if final:
            assert a.recv(0) == (wire.TOKENS, data)
        assert a.recv(0) is None
    assert b.repeated == 1
    b.close()
    with pytest.raises(ConnectionError):
        a.recv(0)


def test_exact_utterance_only_and_no_crossing():
    async def check():
        clips = {1280: {bytes(1280): "甲", bytes([1])*1280: "乙"}}
        streams = [lab.ClipStream(clips) for _ in range(3)]
        for i, stream in enumerate(streams):
            stream.write(bytes(4))
            stream.write(struct.pack("<Id", 648, 1250) + bytes([i % 2])*640)
            assert not stream.complete
        for i in (1, 0):
            stream = streams[i]
            stream.write(struct.pack("<Id", 648, 1270) + bytes([i])*640)
            payload = json.loads(await asyncio.wait_for(stream.reader.readline(), 1))
            assert payload == {"last": 270, "end": 1270, "sentence": "甲乙"[i]}
            assert stream.complete == 1 and not stream.samples and stream.packets == 2
        with pytest.raises(ValueError, match="did not match"):
            streams[2].write(struct.pack("<Id", 648, 1270) + bytes([1])*640)
        assert not streams[2].complete

    asyncio.run(check())


def test_early_picture_cannot_drive_the_replay():
    class Echo:
        def __init__(self, *args):
            pass

        def _say(self, *args):
            self.index = 0

    board = SimpleNamespace(LABELS=("苹果", "橘子"), COLORS=("#fab034", "#aabbcc"), BOXES=())
    model = lab.policy(Echo, board)(None, None)
    model._say(0, 10, "请点击苹果")
    assert model.program(SimpleNamespace(t=9)) is None
    stamp = SimpleNamespace(t=10, raw=bytes(3), h=1, w=1)
    with pytest.raises(ValueError, match="not on board"):
        model.program(stamp)
    for text in ("其他", "苹果和橘子"):
        with pytest.raises(ValueError, match="ambiguous"):
            model._say(0, 11, text)


@pytest.mark.parametrize("name", [
    "../server/live.py", "server/../x.py", r"C:\TEMP\probe.py", "/client/a.py",
    "client/tool.txt", "other/__init__.py", "client/.local/ssh.py",
])
def test_reject_out_of_tree_and_unknown(name, tmp_path):
    with pytest.raises(ValueError):
        lab.install(tmp_path, name, b"")
    assert not list(tmp_path.iterdir())


def test_both_archives_must_use_the_same_wire(tmp_path):
    name = "upstream/FlashCUA/live/wire.py"
    lab.install(tmp_path, name, b"a")
    lab.install(tmp_path, name, b"a")
    with pytest.raises(ValueError, match="different wire"):
        lab.install(tmp_path, name, b"b")
    assert (tmp_path/name).read_bytes() == b"a"


def results():
    return [dict(profile=key, rounds=1, clients=len(key), promoted=max(0, len(key)-4),
                 frames=10*len(key), text=key.count("T"), wav=key.count("V"), correct=len(key),
                 replies=2*len(key), did=2*len(key), duplicate_packets=2*len(key),
                 audio_packets=key.count("V")*110, before_grant=0, closed=len(key))
            for key in lab.PROFILES]


@pytest.mark.parametrize(("field", "value"), [
    ("before_grant", 1), ("closed", 4), ("duplicate_packets", 9), ("frames", 2),
    ("promoted", 0), ("did", 9), ("audio_packets", 0), ("correct", 4), ("rounds", True),
    ("host", "unknown"), ("replies", -1), ("profile", "V"),
])
def test_complete_matrix_required(field, value):
    rows = results()
    actual = lab.total(rows, 1)
    assert actual["correct"] == 20 and actual["wav"] == actual["text"] == 10
    assert actual["promoted"] == 2
    rows[-1][field] = value
    with pytest.raises(ValueError):
        lab.total(rows, 1)


@pytest.mark.parametrize("fault", ["scale", "missing", "wrap", "height", "side", "count", "short"])
def test_guard_and_annotation_bounds_in_each_layout(fault):
    from bench import archived_layout as ui

    def labels():
        return {k: {name: [80, 100, 16, 16] for name in ("status", "detail", "notice")}
                for k in (*ui.GUARDS, "answer")}

    rows = [dict(scale=scale, effective=scale/100, labels=labels(),
                 notes=dict(width=320, height=100, boxes=[[3, 10, 320, 100] for _ in range(5)],
                            complete=[True]*5, inside=5)) for scale in ui.SCALES]
    assert ui.check(rows, True) == dict(panels=56, clipped=0, annotations=40, outside=0, shortened=0)
    r = rows[-1]
    if fault == "scale":
        r["effective"] = 1.5
    elif fault == "missing":
        del r["labels"]["repeat"]
    elif fault == "wrap":
        r["labels"]["focus"]["detail"][1] = 79
    elif fault == "height":
        r["labels"]["answer"]["notice"][2] = 17
    elif fault == "side":
        r["notes"]["boxes"][2][0] = -1
        r["notes"]["inside"] = 4
    elif fault == "count":
        r["notes"]["inside"] = 4
    elif fault == "short":
        r["notes"]["complete"].pop()
    with pytest.raises(ValueError):
        ui.check(rows, True)
