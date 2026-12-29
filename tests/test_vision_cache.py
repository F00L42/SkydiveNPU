"""Exercise the real vLLM V1 encoder cache with small CPU-only requests."""
import importlib.util
import json
import sys
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

import pytest


def load_file(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def plugin(monkeypatch):
    # Windows has vLLM source, the service image has the package. Avoid loading
    # an accelerator runtime just to test its dependency-free cache manager.
    root = Path(__file__).resolve().parents[1]
    source = root / "upstream/vllm/vllm/v1/core/encoder_cache_manager.py"
    if not source.exists():
        spec = importlib.util.find_spec("vllm")
        if not spec:
            pytest.skip("no vLLM source or package")
        source = Path(spec.origin).parent / "v1/core/encoder_cache_manager.py"
    event = namedtuple("ECEvent", "mm_hashes medium")
    for name, values in {
        "vllm.config": dict(VllmConfig=object),
        "vllm.distributed.ec_transfer.ec_events": dict(
            AllECCleared=tuple, ECCacheEvent=event, ECRemoved=event, ECStored=event),
        "vllm.distributed.kv_events": dict(MEDIUM_GPU="gpu"),
        "vllm.logger": dict(init_logger=lambda _: None),
        "vllm.v1.request": dict(Request=object),
    }.items():
        monkeypatch.setitem(sys.modules, name, SimpleNamespace(**values))
    monkeypatch.setitem(sys.modules, "vllm.v1.core.encoder_cache_manager", load_file(source))
    return load_file(root / "server/vision_cache.py")


def req(owner, sequence, *items, mode=""):
    key = "live" + owner * 32 + f"-{sequence}{mode}-01234567"
    return SimpleNamespace(request_id=key, mm_features=[
        SimpleNamespace(identifier=owner + name) for name, size in items
    ], get_num_encoder_embeds=lambda i: items[i][1])


def access(cache, r):
    # The scheduler checks every item before it allocates new ones.
    hits, missing = [], 0
    for i in range(len(r.mm_features)):
        hit = cache.check_and_update_cache(r, i)
        if not hit:
            assert cache.can_allocate(r, i, 4096 - missing, missing)
            missing += r.get_num_encoder_embeds(i)
        hits.append(hit)
    for i, hit in enumerate(hits):
        if not hit:
            cache.allocate(r, i)
    cache.free(r)
    return hits


@pytest.mark.parametrize("mode,hits", [("-observe", 0), ("-prime", 4)])
def test_four_speakers_keep_latest_views_without_overcommitting(plugin, mode, hits, capsys):
    cache = plugin.DesktopEncoderCache(4096)
    # 4 * (112 thumbnail + 920 desktop) exceeds capacity by 32 embeddings.
    for owner in "abcd":
        access(cache, req(owner, 1, ("small", 112), ("new", 920), mode=mode))
    current = [access(cache, req(owner, 2, ("small", 112), ("new", 920)))[-1]
               for owner in "abcd"]
    assert sum(current) == hits
    assert cache.num_freeable_slots == 4096
    assert cache.num_free_slots + sum(cache.num_embeds_by_hash.values()) == 4096
    log = [json.loads(line.removeprefix("vision_cache ")) for line in capsys.readouterr().out.splitlines()]
    assert log[0] == {"capacity": 4096}
    assert sum(row.get("prewarm_hit", False) for row in log[1:]) == hits
    assert any(row.get("changed") for row in log[1:]) == bool(hits)
    assert not cache.pending


def test_miss_and_expiry_never_pin_unreferenced_data(plugin, monkeypatch):
    cache = plugin.DesktopEncoderCache(2)
    monkeypatch.setattr(plugin, "time", SimpleNamespace(monotonic=lambda: 0))
    access(cache, req("a", 1, ("old", 1), mode="-prime"))
    access(cache, req("b", 1, ("other", 1)))
    monkeypatch.setattr(plugin, "time", SimpleNamespace(monotonic=lambda: 9))
    access(cache, req("c", 1, ("new", 1)))
    assert cache.get_freed_mm_hashes() == ["aold"]
    access(cache, req("a", 2, ("latest", 2), mode="-prime"))
    assert access(cache, req("b", 2, ("latest", 2))) == [False]
    assert cache.get_freed_mm_hashes() == ["bother", "cnew", "alatest"]
    cache.reset()
    assert not cache.pending and not cache.cached


def test_active_reference_wins_even_over_other_sessions_prime(plugin, capsys):
    cache = plugin.DesktopEncoderCache(2)
    access(cache, req("b", 1, ("active", 1)))
    active = req("b", 2, ("active", 1))
    assert cache.check_and_update_cache(active, 0)
    access(cache, req("a", 1, ("prime", 1), mode="-prime"))
    assert not cache.can_allocate(req("c", 1, ("full", 2)), 0, 4096, 0)
    access(cache, req("d", 1, ("new", 1)))
    assert cache.get_freed_mm_hashes() == ["aprime"]
    assert cache.cached["bactive"] == {active.request_id}
    log = [json.loads(line.removeprefix("vision_cache ")) for line in capsys.readouterr().out.splitlines()]
    assert log[-1] == {"kind": "release", "count": 1}
    assert log[-3] == {"kind": "eviction", "count": 1, "lru_count": 1, "changed": False}


def test_untrusted_ids_never_reach_log(plugin, capsys):
    cache = plugin.DesktopEncoderCache(1)
    item = req("a", 1, ("screen", 1), mode="-prime")
    item.request_id = "user-provided prompt"
    access(cache, item)
    assert not cache.pending
    assert capsys.readouterr().out.splitlines() == ['vision_cache {"capacity": 1}']


def test_disconnected_speakers_hints_are_bounded_without_eviction(plugin, monkeypatch):
    cache = plugin.DesktopEncoderCache(4096)
    for i in range(50):
        item = req("a", 1, (str(i), 1))
        item.request_id = f"live{i:032x}-1-prime"
        access(cache, item)
    assert len(cache.pending) == plugin._MAX_HINTS
    assert len(cache.cached) == 50
    assert not cache.get_freed_mm_hashes()
    future = plugin.time.monotonic() + 60
    monkeypatch.setattr(plugin, "time", SimpleNamespace(monotonic=lambda: future))
    access(cache, req("b", 1, ("now", 1)))
    assert not cache.pending


def test_full_sized_cache_separates_session_hits_and_changed_views(plugin, capsys):
    cache = plugin.DesktopEncoderCache(16384)
    for owner in "abcde":
        access(cache, req(owner, 1, ("old", 112), ("screen", 920), mode="-prime"))
    for owner in "abcd":
        assert access(cache, req(owner, 2, ("screen", 920))) == [True]
    assert access(cache, req("e", 2, ("changed", 920))) == [False]
    assert not cache.get_freed_mm_hashes()
    assert not cache.pending
    log = [json.loads(line.removeprefix("vision_cache ")) for line in capsys.readouterr().out.splitlines()]
    assert sum(row.get("prewarm_hit", False) for row in log) == 4
