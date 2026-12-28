"""Synthetic AUDIO loopback with no live link, microphone or native input."""
import json
import struct
import wave

import numpy as np
import pytest

from bench import voice
from client.desktop import View
from client.reference import wire


class Screen:
    size = (128, 96)
    hwnd = 3

    def capture(self):
        return np.zeros((96, 128, 3), np.uint8), View((0, 0, 128, 96), self.size, self.hwnd)

    def pointer(self):
        return 0, 0


class Link:
    def __init__(self):
        self.rows = []

    def send(self, kind, data):
        self.rows.append((kind, data))

    def waiting(self):
        return 0


class NoInput:
    def perform(self, step, view, units):
        pass

    def drop(self):
        pass


@pytest.fixture
def replay(monkeypatch, tmp_path):
    now = [1000.]
    monkeypatch.setattr(voice, "ms", lambda: now[0])
    monkeypatch.setattr("client.session.ms", lambda: now[0])
    (tmp_path / "client").mkdir()

    def make(key):
        s = voice.VoiceSession("offline", Screen(), tmp_path,
                               {"009": b"a" * 6400, key: b"b" * 6400}, timeout=10)
        s.hands, s.link, s.units = NoInput(), Link(), (127, 95)
        return s, now

    return make


def heard(s, at, text):
    s._message((wire.LOG, wire.ctrl(heard=text, last=at-20, end=at-1), at))
    s._commands()


def test_no_audio_until_frame_and_no_say(replay, tmp_path):
    s, now = replay("011")
    with (tmp_path / "client/events.jsonl").open("w", encoding="utf-8") as s.events:
        s._commands()
        assert not s.link.rows and not s.mic
        assert s._capture()
        s._commands()
        now[0] += 19
        s._commands()
        assert [k for k, _ in s.link.rows] == [wire.FRAME]
        now[0] += 25
        s._commands()
        blocks = [d for k, d in s.link.rows if k == wire.AUDIO]
        assert [struct.unpack_from("<Id", d) for d in blocks] == [(0, 1020.), (1, 1040.)]
        assert all(d[12:] == b"a" * 640 for d in blocks)
        heard(s, now[0], "private transcript")
        assert s._capture()  # First eligible frame after the end of this utterance.
        now[0] = 1110
        s.on_act(1, s.n - 1, True, "«click!63,45»", now[0])
        s._commands()
        assert s.current == "009"
        now[0] = 1250
        s.on_act(2, s.n - 1, True, '«done!"private reply"»', now[0])
        s._commands()
        assert s.current == "011" and not s.ending
        now[0] = 1300
        s._commands()
        heard(s, now[0], "private transcript")
        assert s._capture()
        now[0] = 1330
        s.on_act(3, s.n - 1, True, '«type!"private content"»', now[0])
        s.on_act(4, s.n - 1, True, '«done!"private reply"»', now[0])
        assert s.ending == "done" and not s.mic and not s.pending
        s.log("closed", errors=0, status=s.ending, audio_packets=s.pieces)
    events = (tmp_path / "client/events.jsonl").read_text("utf-8")
    assert "private" not in events
    assert not any(k == wire.SAY for k, _ in s.link.rows)
    data = [d for k, d in s.link.rows if k == wire.AUDIO]
    assert [struct.unpack_from("<I", d)[0] for d in data] == list(range(len(data)))
    assert data[-1][12:] == b"b" * 640
    targets = [dict(kind="click", at=1112, first=True, hit=True),
               dict(kind="complete", at=1331, first=1, typed=True)]
    path = tmp_path / "targets.jsonl"
    path.write_text("".join(json.dumps(row)+"\n" for row in targets), "utf-8")
    summary = voice.report(tmp_path, False)
    assert summary["passed"] and summary["segments"][1]["first_input_ms"] == 50.
    targets[-1]["at"] = 1270
    path.write_text("".join(json.dumps(row)+"\n" for row in targets), "utf-8")
    assert not voice.report(tmp_path, False)["passed"]


def test_voice_observation_does_not_intercept_or_confirm(replay, tmp_path):
    s, now = replay("081")
    with (tmp_path / "client/events.jsonl").open("w", encoding="utf-8") as s.events:
        s._capture()
        s._commands()
        now[0] += 80
        s._commands()
        heard(s, now[0], "arbitrary")
        assert s.current == "081" and s.active
        now[0] += 100
        s._commands()
        heard(s, now[0], "another arbitrary sentence")
        assert s.active and not s.cancel.is_set() and s.result is None
        assert s._capture()
        now[0] += 20
        s.on_act(1, s.n - 1, True, "«click!63,45»", now[0])
        s.on_act(2, s.n - 1, True, "«done!»", now[0])
        s.log("closed", errors=0, status=s.ending, audio_packets=s.pieces)
    assert all(k != wire.SAY and not (k == wire.CTRL and "stop" in json.loads(d))
               for k, d in s.link.rows)
    (tmp_path / "targets.jsonl").write_text("", "utf-8")
    summary = voice.report(tmp_path, True)
    assert summary["observed"] and summary["active_at_second_start"]
    assert summary["segments"][1]["actions"] == ["click"]
    assert summary["old_actions_after_stop"] is None and summary["stop_confirmed"] is None


def test_escape_stops_audio(replay):
    s, now = replay("011")
    s._capture()
    s._commands()
    now[0] += 80
    s.stop()
    s._commands()
    assert s.result == "stopped" and not s.pieces
    assert [json.loads(d) for k, d in s.link.rows if k == wire.CTRL] == [{"stop": True}]


def test_clip_validation_and_padding(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "runs/asr-synthetic"
    path.mkdir(parents=True)
    for key, rate in [("009", 16000), ("011", 8000)]:
        with wave.open(str(path / (key + ".wav")), "wb") as f:
            f.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            f.writeframes(b"p" * 682)
    data = voice.clip("009")
    assert data.startswith(b"p" * 682) and not len(data) % 640 and data.endswith(bytes(10240))
    with pytest.raises(ValueError):
        voice.clip("011")
