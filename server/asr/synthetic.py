"""Package the local synthetic SAPI samples. Never read the microphone."""
import argparse
import json
from pathlib import Path
import tarfile
import wave

import numpy as np

from .score import corpus


def load(path):
    with wave.open(str(path), "rb") as w:
        if (w.getsampwidth(), w.getnchannels(), w.getframerate()) != (2, 1, 16000):
            raise ValueError(f"expected 16 kHz mono int16: {path.name}")
        pcm = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float64)
    if len(pcm) < 1600 or np.max(np.abs(pcm)) < 128:
        raise ValueError(f"empty or silent synthetic clip {path.name}")
    return pcm


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("runs"))
    root = parser.parse_args().root
    source, folder = root/"asr-synthetic-source", root/"asr-synthetic"
    folder.mkdir(parents=True, exist_ok=True)
    voices = json.loads((source / "voices.json").read_text(encoding="utf-8-sig"))
    rng = np.random.default_rng(20261226)
    manifest = []
    for case, voice in zip(corpus(), voices, strict=True):
        key = case["id"]
        if key != voice["id"]:
            raise ValueError("voice manifest does not match corpus")
        pcm = load(source / f"{key}.wav")
        snr = None
        if case["noise"] == "office":
            # Reproducible additive noise. No recorded office audio is used.
            snr = 20
            noise = rng.normal(size=pcm.shape)
            noise = np.convolve(noise, [.1, .2, .4, .2, .1], mode="same")
            pcm += noise * np.sqrt(np.mean(pcm**2) / np.mean(noise**2)) / 10**(snr / 20)
        with wave.open(str(folder / f"{key}.wav"), "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            w.writeframes(np.clip(np.rint(pcm), -32768, 32767).astype("<i2").tobytes())
        manifest.append(dict(**voice, source="synthetic", duration_ms=len(pcm) / 16,
                             synthetic_snr_db=snr, short_pause=case["scenario"] == "short_pause"))
    (root/"asr-synthetic-manifest.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in manifest), encoding="utf-8")
    archive = root/"asr-synthetic.tar.gz"
    with tarfile.open(archive, "w:gz") as out:
        for row in manifest:
            path = folder / (row["id"] + ".wav")
            out.add(path, arcname=f"{folder.name}/{path.name}")
    with tarfile.open(archive) as inp:
        if len(inp.getmembers()) != 100:
            raise ValueError("expected 100 clips")
    print(json.dumps(dict(count=len(manifest), bytes=archive.stat().st_size,
                          voices=sorted({r["voice"] for r in manifest}),
                          duration_s=round(sum(r["duration_ms"] for r in manifest)/1000, 2))))


if __name__ == "__main__":
    main()
