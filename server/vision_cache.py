"""Optional vLLM V1 encoder-cache policy for concurrent desktop sessions.

All allocations, references, accounting and physical evictions stay in vLLM.
Prefer retaining each speaker's latest prefilled screen until the foreground
request arrives. No entry is pinned and no pixels or prompts enter the logs.
"""
import json
import re
import time

from vllm.v1.core.encoder_cache_manager import EncoderCacheManager


# vLLM may append an eight-digit random suffix to the external request ID.
_DESKTOP = re.compile(r"((?:live|warm)[0-9a-f]{32})-(\d+)(?:-(prime|observe))?(?:-[0-9a-f]{8})?")
_MAX_HINTS = 16  # 5 active seats plus recently disconnected or aborted requests.
_TTL = 8.0


class DesktopEncoderCache(EncoderCacheManager):
    """Keep priority hints only for the newest, not-yet-consumed view."""

    def __init__(self, cache_size, enable_events=False):
        super().__init__(cache_size, enable_events)
        self.pending = {}
        print("vision_cache", json.dumps({"capacity": cache_size}), flush=True)

    def reset(self):
        self.pending.clear()
        super().reset()

    def _expire(self):
        now = time.monotonic()
        for session, (key, when, mode) in list(self.pending.items()):
            if key not in self.cached or now - when > _TTL:
                del self.pending[session]

    def _access(self, request, input_id, hit):
        match = _DESKTOP.fullmatch(request.request_id)
        if not match:
            return
        session, sequence, mode = match.groups()
        key = request.mm_features[input_id].identifier
        latest = input_id == len(request.mm_features) - 1
        matched = False
        if latest:
            self._expire()
            previous = self.pending.pop(session, None)
            matched = bool(previous and previous[0] == key and hit)
            if mode:
                if len(self.pending) >= _MAX_HINTS:
                    del self.pending[next(iter(self.pending))]
                self.pending[session] = (key, time.monotonic(), mode)
        print("vision_cache", json.dumps(dict(
            session=session, request=int(sequence), kind="prewarm_request" if mode else "request",
            item=input_id, latest=latest, hit=hit, prewarm_hit=matched and not mode,
            embeds=request.get_num_encoder_embeds(input_id),
        )), flush=True)

    def check_and_update_cache(self, request, input_id):
        # Count the first claim only. A chunked prefill can revisit an input
        # that is already owned by this request.
        owned = input_id in self.get_cached_input_ids(request)
        hit = super().check_and_update_cache(request, input_id)
        if hit and not owned:
            self._access(request, input_id, True)
        return hit

    def allocate(self, request, input_id):
        # Failed admission attempts do not correspond to a fresh encoding.
        super().allocate(request, input_id)
        self._access(request, input_id, False)

    def _victims(self, keys, needed):
        victims = []
        available = self.num_free_slots
        for key in keys:
            victims.append(key)
            available += self.freeable[key]
            if available >= needed:
                break
        return victims

    def can_allocate(self, request, input_id, encoder_compute_budget, num_embeds_to_schedule):
        count = request.get_num_encoder_embeds(input_id)
        needed = count + num_embeds_to_schedule
        if count > encoder_compute_budget or not self.num_free_slots < needed <= self.num_freeable_slots:
            return super().can_allocate(request, input_id, encoder_compute_budget, num_embeds_to_schedule)
        # Preserve the relative LRU order of all survivors. Promote only
        # reclaimable victims that vLLM will immediately remove.
        original = self._victims(self.freeable, needed)
        if self.pending:
            self._expire()
            preferred = {key for key, _, mode in self.pending.values() if mode == "prime"}
            if preferred.intersection(original):
                order = sorted(self.freeable, key=preferred.__contains__)
                for key in reversed(self._victims(order, needed)):
                    self.freeable.move_to_end(key, last=False)
        before = len(self.freed)
        outcome = super().can_allocate(request, input_id, encoder_compute_budget, num_embeds_to_schedule)
        evicted = self.freed[before:]
        print("vision_cache", json.dumps(dict(
            kind="eviction", count=len(evicted), lru_count=len(original),
            changed=set(original) != set(evicted),
        )), flush=True)
        return outcome

    def get_freed_mm_hashes(self):
        # vLLM filters out evictions reallocated within the same step.
        released = super().get_freed_mm_hashes()
        if released:
            print("vision_cache", json.dumps(dict(kind="release", count=len(released))), flush=True)
        return released
