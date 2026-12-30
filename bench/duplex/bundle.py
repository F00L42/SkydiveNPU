"""Build a Windows x64 evaluation kit containing only the published synthetic PCM set."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import wave
import zipfile

from deploy import portable
from bench import edge_review
from . import manifest
from .annotate import page
from .audio import RATE, THRESHOLD, script
from .calibration import control_run
from .station import load, recording_script, write


FILES = ("bench/__init__.py", "bench/windows/__init__.py", "bench/edge_review.py", "bench/edge_review.html",
         *("bench/duplex/"+name for name in
           ("__init__.py", "__main__.py", "entry.py", "audio.py", "calibration.py", "judge.py", "score.py",
            "station.py", "targets.py", "target.html", "annotate.py", "annotate.html")))
ROOT = portable.ROOT


def encode(raw):
    return json.dumps(raw, ensure_ascii=False, indent=2, allow_nan=False)+"\n"


def media(folder):
    identity, clips = load(folder, "synthetic")
    prompts, jobs = script()
    reference = json.loads((ROOT/"docs/evidence/windows-interruption-vad-v1.json").read_bytes())
    if reference["plan"] != identity["plan"] or set(reference["pcm_sha256"]) != set(clips):
        raise ValueError("expected the frozen VAD set")
    metadata = {}
    for key, clip in clips.items():
        with wave.open(io.BytesIO(clip.data), "rb") as f:
            digest = hashlib.sha256(f.readframes(clip.samples)).hexdigest()
        if digest != reference["pcm_sha256"][key]:
            raise ValueError("unrecognized samples, refusing to package audio")
        metadata[key] = dict(first=clip.first, end_exclusive=clip.end, samples=clip.samples,
                             voice=prompts[jobs[key][0]]["voice"], pcm_sha256=digest)
        yield "clips/"+key+".wav", clip.data
    yield "audio.json", encode(identity)
    yield "clips/clips.json", encode(dict(plan=identity["plan"], threshold=THRESHOLD,
                                         sample_rate=RATE, clips=metadata))


def build(folder, output, launcher):
    with zipfile.ZipFile(output, "x") as z:
        def add(name, data):
            info = zipfile.ZipInfo("Pilot/"+name)
            info.create_system = 3
            info.external_attr = (0o100755 if name.endswith(".exe") else 0o100644) << 16
            z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=5)

        def include(name, path):
            if path.is_symlink() or not path.is_file():
                raise ValueError("expected a regular file")
            add(name, path.read_bytes())

        for name, data in media(folder):
            add(name, data)
        add("plan.json", encode(manifest()))
        add("recordings.json", encode(recording_script()))
        add("review.html", page())
        add("Edge_Review.html", edge_review.page())
        include("Windows_Check.html", ROOT/"docs/Windows_Check.html")
        # Ship the standalone offline scorer without any deployment modules.
        include("runtime/app/bench/windows_practice.py", ROOT/"deploy/practice.py")
        add("Edge_Review.txt", "\ufeff"+(ROOT/"docs/Edge_Review.md").read_text("utf8"))
        add("README.txt", "\ufeff"+Path(__file__).with_name("PORTABLE.md").read_text("utf-8"))
        include("Pilot.exe", launcher)
        for path, name in portable.python_files(stdlib_only=True):
            include("runtime/"+Path(name).as_posix(), path)
        add("runtime/python312._pth", "Lib\nDLLs\napp\n")
        for name in FILES:
            include("runtime/app/"+name, ROOT/name)
        include("third_party/Zig.txt", portable.TOOLS/"zig/ziglang/LICENSE")
        include("third_party/MinGW.txt", portable.TOOLS/"zig/ziglang/lib/libc/mingw/COPYING")


def check_forms(work, run):
    """Exercise both stand-alone scorers with explicit synthetic controls only."""
    from bench.check_edge_review import examples
    from deploy.practice import SCHEMA

    left, right = (examples(name) for name in ("A","B"))
    a, b = work/"观察 A.json", work/"观察 B.json"
    write(a, left)
    write(b, right)
    result = run("edge", "score", a, "--out", work/"A.json", "--html", work/"A.html")
    if result["arms"] != [dict(version="A", first=60, complete=60, safety="observed_clear")]:
        raise ValueError("edge positives were not preserved")
    pair = run("edge", "compare", a, b, "--out", work/"pair.json", "--html", work/"pair.html", code=1)
    if pair["arms"][1]["safety"] != "violation":
        raise ValueError("edge risks were lost")
    data = json.loads((work/"pair.json").read_bytes())
    if data != edge_review.paired(left, right):
        raise ValueError("different paired score")
    reports = [edge_review.score(left), edge_review.score(right)]
    if (work/"pair.html").read_text("utf8") != edge_review.render(reports, data):
        raise ValueError("different paired report")
    tests = dict(select=["a","b","number.ok","final.ok"],
                 pointer=["single","double.click","double.click","double","drag","land"],
                 text=["edit","ime","edit","save.ok","final.ok"], aim=["hit"]*30)
    samples = [dict(mode=key, overflow=False, scripted=True, passed=True,
                    duration_ms=len(codes)*10, events=[[i*10,k] for i,k in enumerate(codes)])
               for key,codes in tests.items()]
    practice = work/"practice.json"
    write(practice, dict(schema=SCHEMA, trials=samples))
    result = run("practice", practice, "--require-complete", code=1)
    if result["unmarked"]["attempts"] or result["scripted"]["passed"] != 4:
        raise ValueError("practice grouping changed")


def verify(archive, work):
    with zipfile.ZipFile(archive) as z:
        names = [n.casefold() for n in z.namelist()]
        if (len(set(names)) != len(names) or any(not n.startswith("pilot/") or
               set(Path(n).parts) & {".local", "..", "server", "deploy", "site-packages"}
               or ":" in n or "\\" in n for n in names)
               or sum(n.endswith(".wav") for n in names) != 48
               or [n for n in names if n.endswith(".exe")] != ["pilot/pilot.exe"]):
            raise ValueError("unexpected pilot archive")
        z.extractall(work)
    root = work/"Pilot"
    cli = root/"Pilot.exe"

    def run(*args, code=0):
        result = subprocess.run([cli, *args], cwd=work, capture_output=True, timeout=30)
        if result.returncode != code:
            raise RuntimeError((args[0], result.returncode, result.stderr.decode("utf-8", "replace")[-500:]))
        return json.loads(result.stdout)

    info = run("--self-test")
    if (info["count"] != 48 or info["positive_controls"] != 96 or info["negative_controls"] < 14
            or info["playback"] is not False):
        raise ValueError("incomplete calibration")
    check = run("check", "--clips", root/"clips", "--source", "synthetic")
    if check["audio_sha256"] != info["audio_sha256"]:
        raise ValueError("packaged clip mismatch")
    source = work/"ideal.json"
    write(source, control_run("synthetic"))
    totals = run("score", "--run", source, "--out", work/"ideal-report.json")
    if totals["task_success"]["n"] != 48:
        raise ValueError("incomplete positive control")
    pair = run("compare", "--pair", source, source, "--out", work/"paired.json")
    if pair["both_pass"] != 48:
        raise ValueError("incomplete paired control")
    missing = work/"partial.json"
    write(missing, dict(plan=info["plan"], source="synthetic", calls_observed=False, rows=[]))
    if run("score", "--run", missing, "--out", work/"missing.json", code=1)["status"] != "incomplete":
        raise ValueError("silently dropped missing assignments")
    if (info["edge_plan"] != edge_review.plan()["sha256"] or
            info["practice_sha256"] != hashlib.sha256((ROOT/"docs/Windows_Check.html").read_bytes()).hexdigest()):
        raise ValueError("incorrect field pages")
    check_forms(work, run)
    print(encode(info), end="")


def package(folder, out):
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise ValueError("use Windows x64 Python 3.12")
    if out.exists() or out.is_symlink():
        raise FileExistsError("use a new output path")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix="pilot-") as tmp:
        work = Path(tmp)
        archive = work/"pilot.zip"
        build(folder, archive, portable.launcher(work, pilot=True))
        verify(archive, work/"独立 核验")
        archive.rename(out)
    with out.open("rb") as f:
        print(hashlib.file_digest(f, "sha256").hexdigest(), out.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clips", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    package(a.clips.resolve(strict=True), a.out.absolute())
