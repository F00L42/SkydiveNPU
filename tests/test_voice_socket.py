"""The local AF_UNIX exercise must keep PCM, cache, completion, and scope separate."""
import struct

import numpy as np
import pytest

from bench import voice_socket as lab


def test_marker_detects_crossed_cache_mixed_chunks_and_missing_initialization():
    engine = lab.Marker()
    engine.warm()
    first = np.full(engine.stride, 1/32, dtype=np.float32)
    last = np.full(320, 1/32, dtype=np.float32)
    cache = {}
    assert engine.generate(first, cache, False) == ""
    assert engine.generate(last, cache, True) == "1"
    assert engine.calls == 2
    for chunk, state, flag in [
        (first, cache, False), (last, {}, True), (last*2, cache, True),
        (first, {}, True), (last, {}, False), (first*0, {}, False),
        (np.concatenate([first[:128], first[128:]*2]), {}, False),
    ]:
        with pytest.raises(ValueError):
            engine.generate(chunk, state, flag)
    assert engine.calls == 2


def test_replay_fixture_contains_two_distinct_utterances(monkeypatch):
    def play(sock, pcm):
        assert len(pcm) == 41600 and pcm[16000:25600] == bytes(9600)
        label = struct.unpack("<h", pcm[:2])[0] // 1024
        assert pcm[:16000] == struct.pack("<h", label*1024) * 8000
        assert pcm[25600:] == struct.pack("<h", (label+8)*1024) * 8000
        return dict(segments=[dict(sentence=str(label), last=500, end=700),
                              dict(sentence=str(label+8), last=1300, end=1500)],
                    word_updates=2, audio_ms=1300)

    monkeypatch.setattr(lab.probe, "replay", play)
    for slot in range(1, 9):
        lab.replay(None, slot, True, lab.threading.Barrier(1))
    monkeypatch.setattr(lab.probe, "replay", lambda *a: {"segments": []})
    with pytest.raises(ValueError, match="replay result"):
        lab.replay(None, 1, True, lab.threading.Barrier(1))


def test_no_reused_output_or_invalid_run_size(tmp_path):
    for count in [0, 101]:
        with pytest.raises(ValueError):
            lab.run(tmp_path / "wrong", count)
        assert not (tmp_path / "wrong").exists()
    if lab.WINDOWS_ADAPTER or hasattr(lab.socket, "AF_UNIX"):
        with pytest.raises(FileExistsError):
            lab.run(tmp_path, 1)
