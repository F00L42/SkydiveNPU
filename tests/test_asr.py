from contextlib import ExitStack, closing, contextmanager
import json
import os
from pathlib import Path
import queue
import socket
import struct
import threading
import wave

import numpy as np
import pytest

from server.asr.__main__ import handle, multiplex
from server.asr.worker import RecognizerWorker, Voice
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


def test_asr_socket_onset_only_once_per_requested_utterance():
    from server.asr import ONSET_HEADER

    for header in (0, ONSET_HEADER):
        server, client = socket.socketpair()
        with client, server:
            client.settimeout(2)
            client.sendall(struct.pack("<I", header) + audio(500, 500, 4096) + audio(720, 220, 0)
                           + audio(1220, 500, 4096) + audio(1440, 220, 0))
            client.shutdown(socket.SHUT_WR)
            handle(server, Engine(), 200)
            server.shutdown(socket.SHUT_WR)
            with client.makefile("rb") as reader:
                lines = [json.loads(line) for line in reader]
            assert len([e for e in lines if "sentence" in e]) == 2
            assert [e["speech_start"] for e in lines if "speech_start" in e] == (
                [30, 750] if header else [])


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


@pytest.mark.parametrize("fail", [False, True])
def test_shared_backend_does_not_retain_the_last_stream(fail):
    class Backend:
        kwargs = {"device": "npu:0"}

        def generate(self, **kwargs):
            assert "cache" not in self.kwargs
            self.kwargs["cache"] = kwargs["cache"]
            self.kwargs["cache"]["frontend"] = {"waveforms": kwargs["input"]}
            if fail:
                raise ValueError
            return [{"text": "ok"}]

    recognizer = Paraformer.__new__(Paraformer)
    recognizer.model, recognizer.chunk = Backend(), [0, 8, 4]
    caches = [{}, {}]
    for i, cache in enumerate(caches):
        pcm = np.full(128, i, np.float32)
        if fail:
            with pytest.raises(ValueError):
                recognizer.generate(pcm, cache, False)
        else:
            assert recognizer.generate(pcm, cache, False) == "ok"
        assert recognizer.model.kwargs == {"device": "npu:0"}
        assert cache["frontend"]["waveforms"] is pcm
    assert caches[0]["frontend"] is not caches[1]["frontend"]


class TaggedEngine:
    stride = 7680  # 480 ms

    def __init__(self):
        self.threads = set()
        self.calls = []

    def generate(self, pcm, cache, final):
        self.threads.add(threading.get_ident())
        tag = cache.setdefault("tag", round(float(np.max(pcm)) * 8))
        # Each socket sends its own constant level plus silence.
        assert tag and set(pcm * 8) <= {0, tag}
        self.calls.append((tag, cache, final))
        return str(tag)

    def peak(self):
        return 0


@contextmanager
def audio_clients(engine, onsets):
    """Exercise the real selector on Windows too, without a TCP listener."""
    pending = queue.SimpleQueue()
    errors = []

    class StopServer(Exception):
        pass

    class Listener:
        def fileno(self):
            return notify.fileno()

        def setblocking(self, flag):
            notify.setblocking(flag)

        def accept(self):
            if notify.recv(1) == b"X":
                raise StopServer
            return pending.get_nowait(), None

    def serve():
        try:
            multiplex(Listener(), engine, 200, onsets)
        except StopServer:
            pass
        except BaseException as exc:
            errors.append(exc)

    def connect():
        peer, client = socket.socketpair()
        sockets.enter_context(client)
        client.settimeout(3)
        pending.put(peer)
        wake.sendall(b"C")
        reader = sockets.enter_context(client.makefile("rb"))
        return client, lambda: json.loads(reader.readline())

    notify, wake = socket.socketpair()
    with notify, wake:
        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            with ExitStack() as sockets:
                yield connect
        finally:
            wake.sendall(b"X")
            thread.join(5)
            assert not thread.is_alive()
            if errors:
                raise errors[0]


class WorkerEngine(TaggedEngine):
    device = "cpu"
    chunk = [0, 8, 4]

    def warm(self):
        self.threads.add(threading.get_ident())


def test_six_clients_keep_separate_cache_on_shared_worker():
    model = WorkerEngine()
    with closing(RecognizerWorker(lambda: model)) as engine, audio_clients(engine, [None]*6) as connect:
        streams = [connect() for _ in range(6)]
        for i, (client, _) in enumerate(streams, 1):
            client.sendall(bytes(4) + audio(480, 480, i * 4096) + audio(680, 200, 0))
        for i, (_, read) in enumerate(streams, 1):
            assert [read()["words"], read()["words"]] == [str(i), str(i)]
            assert read()["sentence"] == str(i) * 2
        assert len({id(cache) for _, cache, _ in model.calls}) == 6
        assert len(model.threads) == 1 and threading.get_ident() not in model.threads


def test_worker_fairness_overflow_and_cancel_while_decoding():
    blocked, release, done = threading.Event(), threading.Event(), threading.Event()

    class Controlled(WorkerEngine):
        def generate(self, pcm, cache, final):
            tag = super().generate(pcm, cache, final)
            if tag == "1":
                blocked.set()
                assert release.wait(3)
            if tag == "4":
                done.set()
            return tag

    model = Controlled()
    events = []
    with closing(RecognizerWorker(lambda: model)) as worker:
        a, b, c, d = [Voice(worker, lambda **kw: events.append(kw)) for _ in range(4)]

        def send(voice, tag, cache=None):
            voice.submit(np.full(7680, tag / 8), {} if cache is None else cache, [], True, 1, 2)

        send(a, 1)
        try:
            assert blocked.wait(2)
            a.invalidate()
            send(b, 2)
            send(b, 4)
            send(c, 3)
            cache = {}
            for _ in range(4):
                send(d, 5, cache)
            assert events == [dict(busy=True)] and not d.jobs
        finally:
            release.set()
        assert done.wait(2)
        # Wait until the result has actually been published to the selector.
        import time
        limit = time.monotonic() + 2
        while time.monotonic() < limit and not any(e.get("sentence") == "4" for e in events):
            worker.deliver()
            time.sleep(.005)
        assert [e["sentence"] for e in events if "sentence" in e] == ["2", "3", "4"]
        assert [tag for tag, *_ in model.calls] == [1, 2, 3, 4]


def test_five_live_streams_share_one_inference_thread_and_isolate_stop():
    engine = TaggedEngine()
    with audio_clients(engine, [None] * 5) as connect:
        streams = [connect() for _ in range(5)]
        # A partial length field on one stream cannot stall the other four.
        stalled, receive = streams[0]
        stalled.sendall(bytes(2))
        for i, (client, _) in enumerate(streams[1:], 2):
            client.sendall(bytes(4) + audio(480, 480, i * 4096))
        for i, (_, read) in enumerate(streams[1:], 2):
            assert read()["words"] == str(i)
        stalled.sendall(bytes(2) + audio(480, 480, 4096))
        assert receive()["words"] == "1"
        # Stop stream 1 before finalization. A replacement must not inherit
        # the first client's partial transcript, timestamp or inference cache.
        stalled.shutdown(socket.SHUT_RDWR)
        replacement, new_read = connect()
        replacement.sendall(bytes(4) + audio(1480, 480, 6 * 4096) + audio(1680, 200, 0))
        assert [new_read()["words"], new_read()["words"]] == ["6", "6"]
        assert new_read()["sentence"] == "66"
        for i, (client, read) in enumerate(streams[1:], 2):
            client.sendall(audio(680, 200, 0))
            assert read()["words"] == str(i)
            result = read()
            assert (result["sentence"], result["last"], result["end"]) == (str(i) * 2, 480, 680)
        assert len(engine.threads) == 1 and len(engine.calls) == 11
        assert len({id(cache) for _, cache, _ in engine.calls}) == 6
        assert not any(tag == 1 and final for tag, _, final in engine.calls)


def test_partial_vad_reset_and_malformed_connection_do_not_affect_other_client():
    engine = TaggedEngine()
    two_windows = threading.Event()

    def gate():
        scores = []

        def probability(block):
            scores.append(1)
            if len(scores) == 2:
                two_windows.set()
            return float(np.mean(block) > .05)

        return SileroOnset(probability, scores.clear)

    with audio_clients(engine, [gate(), gate()]) as connect:
        a, read_a = connect()
        b, read_b = connect()
        a.sendall(bytes(4) + audio(70, 70, 4096))
        assert two_windows.wait(3)
        # Reset, then disconnect B mid-command with an invalid length.
        b.sendall(bytes(4) + audio(70, 70, 8192) + bytes(4) + audio(550, 480, 8192))
        assert read_b()["words"] == "2"
        b.sendall(struct.pack("<I", 9))
        assert b.recv(1) == b""
        # A needs only one more Silero window. No onset would be confirmed
        # within the remaining 30 ms if B had reset A's hidden state.
        a.sendall(audio(100, 30, 4096) + audio(300, 200, 0))
        a.shutdown(socket.SHUT_WR)
        assert read_a()["words"] == "1"
        assert read_a()["sentence"] == "1"
        assert [tag for tag, _, _ in engine.calls] == [2, 1]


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


def test_replay_waits_for_a_delayed_final_and_handles_empty_intermediate_chunks():
    import time
    from server.asr.probe import replay_connected

    class Slow(WorkerEngine):
        def generate(self, pcm, cache, final):
            time.sleep(.035)
            label = super().generate(pcm, cache, final)
            return label if final else ""

    model = Slow()
    with closing(RecognizerWorker(lambda: model)) as worker, audio_clients(worker, [None]) as connect:
        client, _ = connect()
        info = replay_connected(client, np.full(8000, 4096, "<i2").tobytes(), asynchronous=True)
        assert info["segments"] == [dict(sentence="1", last=500, end=700)]
        assert info["word_updates"] == 1
    assert [final for _, _, final in model.calls] == [False, True]


def test_fast_replay_with_multiple_sentences_stays_within_the_live_queue_budget():
    from server.asr.probe import replay_connected

    model = WorkerEngine()
    data = b"".join(np.full(32000, i * 4096, "<i2").tobytes() + bytes(16000) for i in range(1, 5))
    # Later utterances also carry preroll from the preceding gap.
    reference = []
    stream = Stream(WorkerEngine(), lambda **event: reference.append(event))
    stream.feed(len(data) / 32, data)
    with closing(RecognizerWorker(lambda: model)) as worker, audio_clients(worker, [None]) as connect:
        client, _ = connect()
        info = replay_connected(client, data, asynchronous=True)
        assert [s["sentence"] for s in info["segments"]] == [r["sentence"] for r in reference if "sentence" in r]
        assert [s["last"] for s in info["segments"]] == [2000, 4500, 7000, 9500]
        assert info["word_updates"] == sum("words" in r for r in reference)


def test_replay_drain_does_not_block_a_second_client_and_disconnect_still_cancels():
    from server.asr import PROBE_DRAIN
    from server.asr.probe import replay_connected

    waiting, resume = threading.Event(), threading.Event()

    class Delayed(WorkerEngine):
        def generate(self, pcm, cache, final):
            waiting.set()
            assert resume.wait(2)
            return super().generate(pcm, cache, final)

    model = Delayed()
    with closing(RecognizerWorker(lambda: model)) as worker, audio_clients(worker, [None]*2) as connect:
        a, _ = connect()
        b, read_b = connect()
        marker = struct.pack("<I", PROBE_DRAIN)
        try:
            a.sendall(bytes(4) + audio(480, 480, 4096) + marker)
            assert waiting.wait(1)
            b.sendall(bytes(4) + marker)
            assert read_b() == {"drained": True}
            # A live close is a cancellation, even mid-compute.
            a.shutdown(socket.SHUT_WR)
            assert not a.recv(100)
        finally:
            resume.set()
        assert not worker.results
        c, _ = connect()
        result = replay_connected(c, np.full(8000, 8192, "<i2").tobytes(), asynchronous=True)
        assert result["segments"] == [dict(sentence="22", last=500, end=700)]


def test_drain_busy_counts_as_failure_instead_of_silence():
    from server.asr.probe import ReplayBusy, replay_connected

    class Broken(WorkerEngine):
        def generate(self, pcm, cache, final):
            raise RuntimeError("fail")

    with closing(RecognizerWorker(Broken)) as worker, audio_clients(worker, [None]) as connect:
        client, _ = connect()
        with pytest.raises(ReplayBusy):
            replay_connected(client, np.full(8000, 4096, "<i2").tobytes(), asynchronous=True)


def test_old_async_runtime_cannot_silently_lose_endpoints(tmp_path):
    from server.asr.probe import replay
    (tmp_path / "ears.ready").write_text(json.dumps(dict(admission="request-fifo-v1")))
    with pytest.raises(RuntimeError, match="matching"):
        replay(tmp_path / "ears.sock", bytes(32000))
