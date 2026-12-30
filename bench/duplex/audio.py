"""Build paired synthetic PCM for the Windows pilot with installed SAPI voices.

No connection, model, microphone, loudspeaker or input injection. The energy
bounds are engineering timing marks, NOT human phonetic annotations.
"""

import argparse
from array import array
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import wave

from . import cases, manifest


VOICES = ("Huihui", "Kangkang", "Yaoyao")
RATE = 16000
THRESHOLD = 100


def script():
    prompts, jobs = {}, {}
    for case in cases(("synthetic",)):
        spec = case.spec()
        base = case.control if case.interrupt else case.key
        opening = base + ".open"
        if opening not in jobs:
            jobs[opening] = []
            for i, line in enumerate(spec["opening"]):
                key = f"{opening}.{i}"
                prompts[key] = dict(id=key, voice=VOICES[case.take-1], text=line)
                jobs[opening].append(key)
        if case.interrupt:
            cue = case.key + ".cue"
            speaker = VOICES[(case.take-1+int(spec["other_speaker"])) % len(VOICES)]
            prompts[cue] = dict(id=cue, voice=speaker, text=spec["cue"])
            jobs[cue] = [cue]
    return prompts, jobs


def read_pcm(path):
    with wave.open(str(path), "rb") as w:
        if (w.getnchannels(), w.getframerate(), w.getsampwidth()) != (1, RATE, 2):
            raise ValueError("expected mono 16 kHz PCM16")
        pcm = w.readframes(w.getnframes())
        if len(pcm) != w.getnframes() * 2 or not 0 < len(pcm) <= RATE * 60:
            raise ValueError("unexpected PCM length")
    return pcm


def bounds(pcm):
    samples = array("h", pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    first = next((i for i, sample in enumerate(samples) if abs(sample) >= THRESHOLD), None)
    if first is None:
        raise ValueError("silent clip")
    tail = next(i for i, sample in enumerate(reversed(samples)) if abs(sample) >= THRESHOLD)
    return first, len(samples) - tail


def join(parts):
    if len(parts) == 1:
        return parts[0]
    a, b = parts
    _, last = bounds(a)
    first, _ = bounds(b)
    return a[:last * 2] + bytes(2 * RATE * 2) + b[first * 2:]


def generate(out):
    out.mkdir(parents=True, exist_ok=False)
    prompts, jobs = script()
    result = dict(plan=manifest()["sha256"], threshold=THRESHOLD, sample_rate=RATE, clips={})
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        req = root / "jobs.json"
        req.write_text(json.dumps(list(prompts.values()), ensure_ascii=False), encoding="utf-8")
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                        str(Path(__file__).with_name("voices.ps1")), "-Manifest", str(req)],
                       check=True, timeout=180)
        for name, keys in jobs.items():
            pcm = join([read_pcm(root / (key + ".wav")) for key in keys])
            first, last = bounds(pcm)
            path = out / (name + ".wav")
            with wave.open(str(path), "wb") as w:
                w.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                w.writeframes(pcm)
            if read_pcm(path) != pcm:
                raise ValueError("written audio mismatch")
            result["clips"][name] = dict(voice=prompts[keys[0]]["voice"], first=first,
                                         end_exclusive=last, samples=len(pcm)//2,
                                         pcm_sha256=hashlib.sha256(pcm).hexdigest())
    with (out / "clips.json").open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = generate(args.out.resolve())
    print(f"{len(result['clips'])} unique clips; three synthetic voices; 48 assignments")


if __name__ == "__main__":
    main()
