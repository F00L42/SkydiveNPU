import json
import os
from pathlib import Path
import socket
import struct
import threading
import wave

import numpy as np
import pytest

from server.asr.__main__ import handle
from server.asr.stream import Paraformer, SileroOnset, Stream


class Engine:
    stride = 7680

    def __init__(self):
        self.calls = []

    def generate(self, pcm, cache, final):
        self.calls.append((len(pcm), cache, final))
        cache["seen"] = True
        return "止" if final else "停"


def feed(stream, end, level=0, duration=10):
    stream.feed(end, np.full(int(duration * 16), level, "<i2").tobytes())


def test_silence_is_idle_and_exact_endpoint():
    engine = Engine()
    events = []
    stream = Stream(engine, lambda **event: events.append(event))
    for t in range(10, 10010, 10):
        feed(stream, t)
    assert not engine.calls and not events
    feed(stream, 10320, 4096, 320)
    assert events[0]["words"] == "停" and engine.calls[0][0] == 7680
    feed(stream, 10510, 0, 190)
    assert len(events) == 1
    feed(stream, 10520)
    assert events[1]["words"] == "止"
    assert events[2]["sentence"] == "停止" and events[2]["last"] == 10320 and events[2]["end"] == 10520
    assert engine.calls[0][1] is engine.calls[1][1] and engine.calls[1][2]
    feed(stream, 11020, 4096, 500)
    feed(stream, 11220, 0, 200)
    assert engine.calls[2][1] is not engine.calls[0][1]
    assert len([e for e in events if "sentence" in e]) == 2


def test_partial_blocks_gap_and_new_connection():
    events = []
    stream = Stream(Engine(), lambda **event: events.append(event))
    for i in range(1, 9):
        feed(stream, 5 * i, 4096, 5)
    assert stream.active and not events
    feed(stream, 2000)
    assert not stream.active and not events
    feed(stream, 2020, 4096, 20)
    feed(stream, 2400, 0, 380)
    assert not events


@pytest.mark.parametrize("threshold, frames", [(0, 3), (1, 3), (float("nan"), 3), (.5, 0), (.5, 9)])
def test_silero_invalid_options(threshold, frames):
    with pytest.raises(ValueError):
        SileroOnset(lambda pcm: .8, lambda: None, threshold, frames)


def test_silero_requires_consecutive_high_scores_and_preserves_endpoint():
    scores = iter([.7, .95, .6999, .7, .7, .7])
    windows, events = [], []

    def probability(pcm):
        windows.append(pcm)
        return next(scores)

    onset = SileroOnset(probability, lambda: None, .7, 3)
    engine = Engine()
    stream = Stream(engine, lambda **e: events.append(e), onset=onset)
    pcm = np.arange(4000, 4000 + 16 * 500, dtype="<i2")
    # Fragmented PCM, 190 ms contains 5 full VAD windows. A single dip
    # resets the counter. The next 10 ms block completes the sixth.
    for i in range(38):
        stream.feed(5 * (i + 1), pcm[80*i:80*(i+1)].tobytes())
    assert not stream.active and not engine.calls and not events
    stream.feed(200, pcm[3040:3200].tobytes())
    assert stream.active and len(windows) == 6
    np.testing.assert_array_equal(np.concatenate(windows), pcm[:3072].astype(np.float32) / 32768)
    # No further VAD calls once active, including during trailing silence.
    stream.feed(500, pcm[3200:].tobytes())
    assert engine.calls[0][0] == 7680 and events[0]["words"] == "停"
    feed(stream, 690, 0, 190)
    assert len(events) == 1
    feed(stream, 700)
    assert events[-1]["sentence"] == "停止"
    assert events[-1]["last"] == 500 and events[-1]["end"] == 700
    assert len(windows) == 6 and not stream.active


def test_silero_rejects_spikes_and_resets_across_gaps():
    events, resets = [], []
    scores = iter([.95, .95, .1] * 20 + [.9] * 5)
    onset = SileroOnset(lambda pcm: next(scores), lambda: resets.append(True))
    engine = Engine()
    stream = Stream(engine, lambda **e: events.append(e), onset=onset)
    feed(stream, 1920, 4096, 1920)
    assert not stream.active and not events and not engine.calls
    feed(stream, 1990, 4096, 70)
    assert onset.hits == 2
    before = len(resets)
    feed(stream, 3600, 4096, 40)
    assert onset.hits == 1 and len(resets) == before + 1
    assert not stream.active and not engine.calls
    feed(stream, 3660, 4096, 60)
    assert stream.active and onset.hits == 0


def test_silero_reset_header_and_silence():
    onset = SileroOnset(lambda pcm: 1., lambda: None)
    server, client = socket.socketpair()
    with client, server:
        engine = Engine()
        client.sendall(bytes(4) + audio(70, 70, 4096))
        client.sendall(bytes(4) + audio(120, 50, 4096) + audio(420, 300, 0))
        client.shutdown(socket.SHUT_WR)
        handle(server, engine, 200, onset)
        assert not engine.calls


class ChunkRecorder:
    def __init__(self, stride):
        self.stride = stride
        self.chunks = []

    def generate(self, pcm, cache, final):
        self.chunks.append((pcm.tobytes(), final))
        return "ok" if final else ""


def trace_onset(gate, stride, data):
    recorder, segments = ChunkRecorder(stride), []

    def emit(**event):
        if "sentence" in event:
            segments.append((event["last"], event["end"]))

    stream = Stream(recorder, emit, onset=gate)
    first = None
    for offset in range(0, len(data), 320):
        block = data[offset:offset+320]
        end = (offset + len(block)) / 32
        stream.feed(end, block)
        if first is None and stream.active:
            first = end
    return first, recorder.chunks, segments


@pytest.mark.parametrize("stride", [7680, 9600])
def test_strict_vad_preserves_soft_window_and_chunk_boundaries(stride):
    def gate(threshold, frames):
        # First eligible window at 360 ms, strict confirmation at 710 ms.
        scores = iter([.1]*8 + [.7]*9 + [.95]*5)
        return SileroOnset(lambda pcm: next(scores, .1), lambda: None, threshold, frames)

    signal = np.arange(4000, 4000+16000, dtype="<i2")
    data = signal.tobytes() + bytes(200*32)
    soft = trace_onset(gate(.5, 3), stride, data)
    strict = trace_onset(gate(.9, 5), stride, data)
    assert soft[0] == 360 and strict[0] == 710
    assert strict[1:] == soft[1:] and strict[2] == [(1000, 1200)]
    assert all(len(chunk) == stride * 4 for chunk, final in strict[1] if not final)
    expected = np.frombuffer(data, dtype="<i2")[60*16:].astype(np.float32) / 32768
    assert b"".join(chunk for chunk, _ in strict[1]) == expected.tobytes()


def test_unconfirmed_onset_is_bounded_discarded_and_never_decoded():
    score = [.7]
    gate = SileroOnset(lambda pcm: score[0], lambda: None, .9, 5)
    recorder = ChunkRecorder(9600)
    events = []
    stream = Stream(recorder, lambda **e: events.append(e), onset=gate)
    for t in range(10, 4010, 10):
        feed(stream, t, 4096)
        assert len(stream.candidate or []) <= 80
    assert stream.candidate and not stream.active and not recorder.chunks
    score[0] = .1
    feed(stream, 4200, 0, 200)
    assert not stream.candidate and not events and not recorder.chunks
    score[0] = .95
    feed(stream, 4500, 8192, 300)
    feed(stream, 4700, 0, 200)
    assert events[-1]["end"] == 4700 and events[-1]["last"] == 4500
    pcm = np.frombuffer(b"".join(chunk for chunk, _ in recorder.chunks), np.float32)
    assert set(pcm) == {0., .25}


def test_candidate_reset_across_timestamp_gap_and_session_reset():
    gate = SileroOnset(lambda pcm: .7, lambda: None, .9, 5)
    stream = Stream(Engine(), lambda **e: None, onset=gate)
    feed(stream, 300, 4096, 300)
    assert stream.candidate and not stream.active
    feed(stream, 2100, 4096, 10)
    assert stream.candidate is None and not gate.early_hits
    feed(stream, 2400, 4096, 300)
    assert stream.candidate and not stream.active
    stream.reset()
    assert stream.candidate is None and not gate.early_hits


@pytest.mark.skipif(os.getenv("ASR_SYNTHETIC_REPLAY") != "1", reason="requires local SAPI corpus and Silero")
def test_silero_synthetic_preroll_equivalence():
    """Optional offline check. No ASR weights, live microphone or network."""
    import torch

    class WithoutCandidate(SileroOnset):
        def feed(self, block):
            confirmed = super().feed(block)
            self.early = False
            return confirmed

    threads = torch.get_num_threads()
    try:
        torch.set_num_threads(1)
        low = WithoutCandidate.load(.5, 3)
        high = WithoutCandidate.load(.9, 5)
        restored = SileroOnset.load(.9, 5)
        for number in range(1, 101):
            path = Path("runs/asr-synthetic") / f"{number:03}.wav"
            with wave.open(str(path), "rb") as w:
                assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
                data = w.readframes(w.getnframes()) + bytes(32000)
            soft = trace_onset(low, 9600, data)
            strict = trace_onset(high, 9600, data)
            actual = trace_onset(restored, 9600, data)
            assert len(actual[2]) == 1, path.name
            assert actual[0] == strict[0], path.name
            assert actual[1] == soft[1], path.name
            assert actual[2] == strict[2] == soft[2], path.name
    finally:
        torch.set_num_threads(threads)


def audio(end, n, level):
    data = np.full(n * 16, level, "<i2").tobytes()
    return struct.pack("<Id", len(data) + 8, end) + data


def test_socket_reset_discards_unfinished_utterance():
    server, client = socket.socketpair()
    with client, server:
        client.settimeout(2)
        engine = Engine()
        client.sendall(bytes(4) + audio(350, 350, 4096) + bytes(4))
        client.sendall(audio(500, 500, 4096) + audio(720, 220, 0))
        client.shutdown(socket.SHUT_WR)
        handle(server, engine, 200)
        server.shutdown(socket.SHUT_WR)
        with client.makefile("rb") as reader:
            lines = [json.loads(line) for line in reader]
        assert [e["words"] for e in lines if "words" in e] == ["停", "止"]
        assert lines[-1]["sentence"] == "停止"
        assert lines[-1]["last"] == 500 and lines[-1]["end"] == 700


@pytest.mark.parametrize("size", [1, 9, 11, 64009, 2**32-1])
def test_invalid_audio_is_not_processed(size):
    server, client = socket.socketpair()
    with server, client:
        client.sendall(bytes(4) + struct.pack("<I", size))
        client.shutdown(socket.SHUT_WR)
        engine = Engine()
        with pytest.raises(ValueError):
            handle(server, engine, 200)
        assert not engine.calls


def test_fun_asr_streaming_cache():
    calls = []

    class Backend:
        def generate(self, **kwargs):
            calls.append(kwargs)
            return [{"text": "你好"}]

    recognizer = Paraformer.__new__(Paraformer)
    recognizer.model = Backend()
    recognizer.stride, recognizer.chunk = 7680, [0, 8, 4]
    recognizer.warm()
    assert [c["is_final"] for c in calls] == [False, True]
    assert calls[0]["cache"] is calls[1]["cache"] and calls[1]["chunk_size"] == [0, 8, 4]
    assert calls[0]["input"].dtype == np.float32


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="Linux service uses Unix sockets")
def test_probe(tmp_path):
    from server.asr.probe import replay

    path = tmp_path / "ears.sock"
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        server.listen(1)

        def accept():
            conn, _ = server.accept()
            with conn:
                handle(conn, Engine(), 200)

        thread = threading.Thread(target=accept, daemon=True)
        thread.start()
        r = replay(path, np.full(8000, 4096, "<i2").tobytes())
        thread.join(1)
        assert r["segments"] == [{"sentence": "停止", "last": 500, "end": 700}]


def test_scoring_denominator_and_evidence():
    from server.asr.score import corpus, normalize, percentiles, score

    labels = list(corpus())
    assert len(labels) == 100 and sum(c["intent"] == "stop" for c in labels) == 20
    assert normalize(" 你好，世界！") == "你好世界"
    assert percentiles(range(1, 21), 20)["p95_ms"] == 19
    inputs = [dict(id=c["id"], transcript=c["reference"], source="replay",
                   last_sample_ms=20, heard_ms=140) for c in labels]
    _, summary = score(inputs)
    assert summary["intent_accuracy"] == 1 and summary["cer"] == 0
    assert summary["heard"]["measured"] == 0 and summary["first"]["expected"] == 80
    inputs[0].update(transcript="点击文件菜单")
    inputs[1].update(transcript="点击右下角确定", intent="click", slot="右下角确定")
    inputs[-2].update(source="mic", old_task_active=True, stop_kind="esc", released_ms=41,
                      stop_confirmed_ms=40, old_actions_after_stop=0)
    inputs[-3].update(source="mic", old_task_active=True, stop_kind="voice", released_ms=145,
                      stop_confirmed_ms=150, old_actions_after_stop=2)
    scores, summary = score(inputs[:-1])
    assert summary["correct"] == 98 and summary["missing"] == 1 and summary["review_needed"] == 1
    assert scores[-1]["errors"] == 2 and summary["cer"] > 0
    assert summary["voice_stop"] == dict(measured=1, expected=20, p50_ms=125, p95_ms=125)
    assert summary["old_actions_after_stop"] == 2 and summary["verified_old_action_counts"] == 1
    with pytest.raises(ValueError):
        score([inputs[0], inputs[0]])
