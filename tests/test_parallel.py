"""Headless benchmark regressions. The wire peer and ASR are scripted in memory."""
import json
import os
import queue
import struct
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch
import wave

import pytest

from bench import parallel
from client.reference import wire
from client.session import ms
from deploy import portable, portable_entry
from server.frames import Decoder


class Peer:
    def __init__(self, slot, *, transcript=None, stop=False, after_frames=3):
        self.inbox = queue.Queue()
        self.slot, self.transcript, self.stop = slot, transcript, stop
        self.act = self.audio = self.say = self.stops = 0
        self.heard = False
        self.after_frames = after_frames
        self.decoder = Decoder(self, lambda *args, **kwargs: None)

    def reply(self, command):
        self.act += 1
        packet = wire.tokens([(self.act, self.frame.n, 1, command.encode())])
        self.inbox.put((wire.TOKENS, packet))

    def click(self):
        if not self.stop:
            index = (2 * (self.slot - 1) + self.act // 2) % 5
            x, y, r, b = parallel.BOXES[index]
            self.reply(f"«click!{(x+r)//2},{(y+b)//2}»")

    def send(self, kind, data):
        if kind == wire.LOG:
            self.inbox.put((kind, data))
        elif kind == wire.CTRL:
            ctrl = json.loads(data)
            if "ping" in ctrl:
                self.send(wire.LOG, wire.ctrl(pong=ctrl["ping"], at=ms(), units=[1279, 735]))
            if ctrl.get("stop"):
                self.stops += 1
        elif kind == wire.FRAME:
            self.frame = self.decoder.parse(ms(), data)
            assert self.frame is not None
            if self.heard:
                self.heard = False
                self.click()
            elif self.act % 2 and self.frame.acted == self.act:
                self.reply("«done!»")
        elif kind == wire.SAY:
            self.say += 1
            self.click()
        elif kind == wire.AUDIO:
            number, end = struct.unpack_from("<Id", data)
            assert number == self.audio and len(data) == 652
            self.audio += 1
            if self.audio == self.after_frames:
                self.send(wire.LOG, wire.ctrl(heard=self.transcript, last=end - 20, end=end))
                self.heard = True  # Wait for a frame taken after the sentence ends.

    def recv(self, wait):
        try:
            return self.inbox.get(timeout=wait / 1000)
        except queue.Empty:
            return None

    def waiting(self):
        return 0

    def close(self):
        pass


@pytest.fixture
def exercise(tmp_path, monkeypatch):
    root = tmp_path / "模拟 1"
    (root / ".local").mkdir(parents=True)
    (root / ".local/ssh.json").write_text(json.dumps(portable.EXAMPLE))
    monkeypatch.setattr(sys, "executable", str(root / "Skydive.exe"))
    path, out = tmp_path / "plan.json", tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["Skydive.exe", "--bench-plan", str(path)])
    if sys.platform != "win32":
        font = parallel.ImageFont.load_default()
        monkeypatch.setenv("SystemRoot", str(tmp_path))
        (tmp_path / "Fonts").mkdir()
        (tmp_path / "Fonts/msyh.ttc").touch()
        monkeypatch.setattr(parallel.ImageFont, "truetype", lambda *args: font)

    def run(peer, **options):
        def fake_gateway(session, server):
            assert server == "yellow" and session.hands is session.desk
            session.relay = "127.0.0.1:9000"
            os.environ["LIVE_KEY"] = "fixture"
            return session.run()

        monkeypatch.setattr(parallel, "run_session", fake_gateway)
        monkeypatch.setattr(wire, "Net", lambda _: SimpleNamespace(connect=lambda relay: peer))
        if peer.transcript:
            audio = tmp_path / "input.wav"
            with wave.open(str(audio), "wb") as w:
                w.setparams((1, 2, 16000, 0, "NONE", ""))
                w.writeframes(bytes(640 * (peer.after_frames - 1)))
            options["wav"] = str(audio)
        path.write_text(json.dumps(dict(slot=1, out=str(out), timeout=3, **options)))
        with patch.dict(os.environ):
            code = portable_entry.main()
        report = json.loads((out / "result.json").read_text())
        assert code == int(not report["ok"])
        assert (out / "ready.json").exists()
        for item in out.iterdir():
            assert "苹果" not in item.read_text("utf8") and "fixture" not in item.read_text("utf8")
        return report

    return run


@pytest.mark.parametrize("sync", [False, True])
def test_multiple_rounds_same_session_and_barrier(exercise, tmp_path, monkeypatch, sync):
    peer = Peer(1)
    go = tmp_path / "go.json"
    times = []
    publish = parallel.publish

    def release(path, row):
        publish(path, row)
        if path.name.startswith("ready"):
            times.append(time.time() + .1)
            publish(tmp_path / path.name.replace("ready", "go"), {"at": times[-1]})

    monkeypatch.setattr(parallel, "publish", release)
    result = exercise(peer, rounds=2, go=str(go), sync_rounds=sync)
    assert result["ok"] and peer.say == 2 and not peer.audio
    assert result["ready_at"] <= times[0] <= result["start_at"]
    assert all(row["hits"] == 1 and row["wrong"] == 0 for row in result["rounds"])
    assert peer.frame.view >= 4  # original, selected, reordered, selected
    if sync:
        assert (tmp_path / "out/ready-2.json").exists()
        assert result["rounds"][1]["start_at"] >= times[1]


def test_retry_temporarily_locked_signal(exercise, tmp_path, monkeypatch):
    go = tmp_path / "go.json"
    read = type(go).read_text
    tries = []

    def reading(path, *args, **kwargs):
        if path == go:
            tries.append(time.time())
            if len(tries) == 1:
                raise PermissionError("signal is being renamed")
            return json.dumps({"at": time.time() + .05})
        return read(path, *args, **kwargs)

    monkeypatch.setattr(type(go), "read_text", reading)
    peer = Peer(1)
    result = exercise(peer, go=str(go))
    assert result["ok"] and len(tries) == 2 and peer.say == 1
    assert result["start_at"] >= tries[1]


def test_five_unique_desktops_and_coordinates(exercise):
    boards = [parallel.Board(i) for i in range(1, 6)]
    for number in (1, 2):
        for board in boards:
            board.reset(number)
        assert len({tuple(b.order) for b in boards}) == len(boards)
        assert len({b.order.index(b.target) for b in boards}) == len(boards)
        for fruit in range(5):
            assert len({b.order.index(fruit) for b in boards}) == len(boards)


@pytest.mark.parametrize("text,ok", [("点击苹果按钮", True), ("点击香蕉按钮", False)])
def test_wav_only_real_session_synthetic_asr(exercise, text, ok):
    peer = Peer(1, transcript=text)
    result = exercise(peer)
    assert result["ok"] is ok and result["asr_match"] is ok
    assert peer.say == 0 and peer.audio >= 3
    assert result["audio_ms"] == 40
    assert result["first_action_ms"] >= result["heard_ms"] >= 0
    assert result["last_sound_ms"] == 40 and result["heard_count"] == 1


def test_other_desktop_coordinates_fail_even_on_done(exercise):
    result = exercise(Peer(2))
    assert not result["ok"] and result["status"] == "done" and result["wrong"] == 1


@pytest.mark.parametrize("slot,ok", [(1, False), (4, True)])
def test_shift_during_speech_requires_new_position(exercise, slot, ok):
    # The old target was in box 0. The shifted target is in box 1.
    result = exercise(Peer(slot, transcript="点击苹果按钮", after_frames=23), shift_ms=100)
    assert result["ok"] is ok and result["asr_match"]
    assert result["wrong"] == int(not ok)
    assert 100 <= result["shift_at_ms"] < result["last_sound_ms"]


def test_stop_only_after_submission(exercise):
    peer = Peer(1, stop=True)
    result = exercise(peer, stop_ms=100)
    assert result["ok"] and result["stopped"] and peer.stops == peer.say == 1
    assert not result["actions"]


def test_invalid_benchmark_never_opens_real_desktop(monkeypatch):
    start = Mock()
    monkeypatch.setattr(portable_entry, "start", start)
    monkeypatch.setattr(sys, "argv", ["Skydive.exe", "--gui", "--bench-plan", "plan.json"])
    with patch.dict(os.environ):
        assert portable_entry.main() == 1
    start.assert_not_called()
