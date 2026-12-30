"""Run the synthetic pilot through CPU Silero + the real TEAM audio selector.

Inspect sentence boundaries independently from transport and recognition.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

from bench.asr_delivery import Digest, SileroOnset, reference, trial
from . import manifest
from .audio import RATE, THRESHOLD, bounds, read_pcm, script


def load(folder):
    meta = json.loads((folder / "clips.json").read_bytes())
    keys = set(script()[1])
    if (meta["plan"] != manifest()["sha256"] or meta["threshold"] != THRESHOLD
            or meta["sample_rate"] != RATE or set(meta["clips"]) != keys):
        raise ValueError("expected every clip in the paired synthetic pilot")
    clips = {}
    for key in sorted(keys):
        clip = meta["clips"][key]
        pcm = read_pcm(folder / (key + ".wav"))
        if (hashlib.sha256(pcm).hexdigest() != clip["pcm_sha256"]
                or (clip["first"], clip["end_exclusive"]) != bounds(pcm)
                or clip["samples"] * 2 != len(pcm)):
            raise ValueError("clip changed since generation")
        clips[key] = pcm
    return clips


def category(key):
    if key.endswith(".cue"):
        return "stop" if ".stop." in key else "other_cue"
    return "pause" if ".pause." in key else "other_opening"


def split(clips, onset, silence_ms):
    counts = defaultdict(Counter)
    sync = Digest()
    expected = {}
    for key, pcm in clips.items():
        expected[key] = rows = reference(pcm, sync, onset, silence_ms)
        counts[category(key)][len(rows)] += 1
    return expected, dict(silence_ms=silence_ms, segment_counts=counts,
                          finals=sync.finals, chunks=sync.calls,
                          by_id={key: len(rows) for key, rows in expected.items()})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--clips", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    clips = load(args.clips)
    import torch
    from importlib.metadata import version
    torch.set_num_threads(1)
    sweeps = []
    checks = []
    for threshold, start in ((.9, 5), (.5, 3)):
        onset = SileroOnset.load(threshold, start)
        for silence in (200, 320, 480, 600):
            segments, report = split(clips, onset, silence)
            report.update(threshold=threshold, start_frames=start)
            sweeps.append(report)
            print(threshold, start, silence, json.dumps(report["segment_counts"]), flush=True)
            if (threshold, start, silence) == (.9, 5, 200):
                onsets = [onset] + [SileroOnset.load(threshold, start) for _ in range(7)]
                for width in (1, 4, 8):
                    result = trial(clips, segments, width, 2, onsets, single=False)
                    result["passed"] = (len(clips) == result["cases"] == result["matched"]
                                        and result["finals"] == report["finals"]
                                        and result["chunks"] == report["chunks"]
                                        and not result["selector_errors"])
                    result["failed"] = [r["id"] for r in result.pop("outcomes") if not r["match"]]
                    checks.append(result)
    report = dict(mode="synthetic PCM, CPU Silero and deterministic chunk digest; no speech recognition",
                  silero=version("silero-vad"), torch=torch.__version__, plan=manifest()["sha256"],
                  clips=len(clips), sweeps=sweeps, selector=checks,
                  pcm_sha256={k: hashlib.sha256(v).hexdigest() for k, v in clips.items()})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2)
        f.write("\n")
    return int(not all(r["passed"] for r in checks))


if __name__ == "__main__":
    raise SystemExit(main())
