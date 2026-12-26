"""Reproducible evaluation on explicitly prepared test clips, never live traffic."""
import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import unicodedata


def corpus():
    with Path(__file__).with_name("commands.tsv").open(encoding="utf-8") as f:
        for i, item in enumerate(csv.DictReader(f, delimiter="\t")):
            yield dict(**item, speaker=f"S{i % 4 + 1}", noise="quiet" if i % 8 < 4 else "office")


def normalize(s):
    s = unicodedata.normalize("NFKC", s).casefold()
    return "".join(c for c in s if not c.isspace() and not unicodedata.category(c).startswith("P"))


def edits(ref, hyp):
    prev = list(range(len(hyp) + 1))
    for i, x in enumerate(ref):
        row = [i + 1]
        for j, y in enumerate(hyp):
            row.append(min(row[-1] + 1, prev[j+1] + 1, prev[j] + (x != y)))
        prev = row
    return prev[-1]


def percentiles(values, total):
    values = sorted(x for x in values if x is not None)
    def q(f):
        return values[math.ceil(f * len(values)) - 1] if values else None
    return dict(measured=len(values), expected=total, p50_ms=q(.5), p95_ms=q(.95))


def elapsed(row, field):
    start, end = row.get("last_sample_ms"), row.get(field)
    if (row.get("source") == "mic" and type(start) in (int, float) and type(end) in (int, float)
            and math.isfinite(start) and math.isfinite(end) and 0 <= start <= end):
        return round(end - start, 3)
    return None


def score(rows):
    cases = list(corpus())
    refs = {case["id"] for case in cases}
    result = {}
    for row in rows:
        key = row["id"]
        if key not in refs or key in result:
            raise ValueError(f"invalid or duplicate id {key}")
        result[key] = row
    scored, confirm, first, stop, stale = [], [], [], [], []
    for case in cases:
        row = result.get(case["id"], {})
        ref = normalize(case["reference"])
        hyp = normalize(row.get("transcript", ""))
        complete = bool(hyp) and row.get("status", "ok") == "ok"
        # Only exact transcripts with one endpoint can be auto-approved.
        # For differences require an independent annotation of both fields.
        reviewed = "intent" in row and "slot" in row
        exact = ref == hyp and row.get("sentence_count", 1) == 1
        ok = complete and ((row["intent"], row["slot"]) == (case["intent"], case["slot"])
                           if reviewed else exact)
        action = case["intent"] != "stop"
        confirm.append(elapsed(row, "heard_ms"))
        if action:
            first.append(elapsed(row, "first_input_ms"))
        else:
            verified = row.get("stop_kind") == "voice" and row.get("old_task_active") is True
            release = elapsed(row, "released_ms") if verified else None
            ack = elapsed(row, "stop_confirmed_ms") if verified else None
            stop.append(release if ack is not None else None)
            old = row.get("old_actions_after_stop")
            if ack is not None and type(old) is int and old >= 0:
                stale.append(old)
        scored.append(dict(**case, transcript=row.get("transcript", ""), source=row.get("source"),
                           status=row.get("status", "ok" if row else "missing"),
                           review_needed=complete and not exact and not reviewed,
                           actual_intent=row.get("intent", case["intent"] if ok else None),
                           actual_slot=row.get("slot", case["slot"] if ok else None),
                           review_note=row.get("review_note"),
                           correct=ok, errors=edits(ref, hyp), characters=len(ref)))
    status_counts = Counter(r["status"] for r in scored)
    summary = dict(
        count=len(cases), missing=status_counts["missing"] + status_counts["missing_audio"],
        statuses=dict(status_counts),
        review_needed=sum(r["review_needed"] for r in scored),
        correct=sum(r["correct"] for r in scored),
        intent_accuracy=sum(r["correct"] for r in scored) / len(scored),
        cer=sum(r["errors"] for r in scored) / sum(r["characters"] for r in scored),
        heard=percentiles(confirm, len(confirm)), first=percentiles(first, len(first)),
        voice_stop=percentiles(stop, len(stop)), verified_old_action_counts=len(stale),
        old_actions_after_stop=sum(stale) if stale else None,
    )
    return scored, summary


def collect(run, recordings):
    import soundfile as sf
    from .probe import replay

    for case in corpus():
        key = case["id"]
        p = recordings / f"{key}.wav"
        row = dict(id=key, source="replay", transcript="", status="missing_audio")
        if p.is_file():
            try:
                audio, fs = sf.read(p, dtype="int16")
                if fs != 16000 or audio.ndim != 1:
                    raise ValueError("expected 16 kHz mono")
                info = replay(run / "ears.sock", audio.astype("<i2").tobytes())
                segments = info["segments"]
                row.update(status="ok" if segments else "missed",
                           transcript="".join(m["sentence"] for m in segments),
                           sentence_count=len(segments), **info)
            except (ValueError, RuntimeError, OSError) as exc:
                row["status"] = type(exc).__name__
        yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--run", type=Path)
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--recordings", type=Path)
    g.add_argument("--results", type=Path)
    a = parser.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    if a.recordings:
        if not a.run:
            parser.error("--recordings needs --run")
        a.results = a.out / "results.jsonl"
        with a.results.open("x", encoding="utf-8", buffering=1) as f:
            for row in collect(a.run, a.recordings):
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    with a.results.open(encoding="utf-8-sig") as f:
        scored, summary = score(json.loads(line) for line in f if line.strip())
    with (a.out / "scores.jsonl").open("w", encoding="utf-8") as f:
        for row in scored:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    (a.out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
