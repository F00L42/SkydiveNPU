"""Run the full Windows offline protocol against a trusted local deploy.kit.

Requires the matching source tree and local development dependencies. Uses no
live site, recordings, desktop input, microphone or NPU. Outputs are isolated
under an exclusive run directory. Keep raw diagnostics private.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import zipfile

from . import offline_report as report
from deploy import layout, release

ROOT = Path(__file__).resolve().parents[1]


def source_check(folder):
    """The loopback service runs from source. Never mix it with a stale build."""
    from deploy.kit import SUPPORT
    from deploy.transfer import check

    check(folder)
    for name in SUPPORT:
        if (folder/name).read_bytes() != (ROOT/name).read_bytes():
            raise ValueError(f"Rebuild the kit to match {name}")
    server = release.server_files(folder/layout.SERVER_NAME)
    for name in (*layout.SERVER, *layout.TESTS):
        if server[name] != (ROOT/name).read_bytes():
            raise ValueError(f"Rebuild the kit to match {name}")
    with zipfile.ZipFile(folder/layout.CLIENT_NAME) as z:
        for pkg, names in layout.MODULES.items():
            for module in names:
                rel = f"{pkg}/{module}.py"
                if z.read(release.APP+rel) != (ROOT/rel).read_bytes():
                    raise ValueError(f"Rebuild the kit to match {rel}")
        for name in ("live/wire.py", "live/ril.py", "ril/frame_codec.py"):
            rel = "upstream/FlashCUA/"+name
            if z.read(release.APP+rel) != (ROOT/rel).read_bytes():
                raise ValueError(f"Check the pinned checkout for {name}")
    subprocess.run(["git", "cat-file", "-e", report.BASE+"^{commit}"], cwd=ROOT, check=True)
    return report.packages(folder)


def plan(root, folder, audio=None, clips=None):
    def run(name, module, *args):
        return name, list(map(str, (sys.executable, "-m", "bench."+module, *args)))

    def speak(name, source, flag, path):
        return name, ["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                      str(ROOT/source), flag, str(path)]

    if audio is None:
        audio = root/"board-audio"
        yield speak("board-audio", "bench/parallel_voice.ps1", "-OutDir", audio)
    if clips is None:
        dest = root/"vad-audio"
        yield speak("vad-audio", "server/asr/synthetic.ps1", "-OutRoot", dest)
        clips = dest/"asr-synthetic"
    client = ("--client", folder/layout.CLIENT_NAME)
    yield run("demo", "demo_check", *client, "--out", root/"release-demo.json")
    for k, (width, height) in report.AREAS.items():
        flags = ["--native", "--dense"] if k == "ui-release" else []
        yield run(k, "ui_check", "--out", root/k, "--scales", *report.SCALES,
                  "--work-area", width, height, "--snapshots", *flags)
    yield run("paired", "offline_compare", "--out", root/"paired")
    yield run("speed", "action_speed", "--repeat", 32, "--out", root/"speed.json")
    yield run("pixels", "pixel_cost", "--repeat", 5, "--random-check", "--out", root/"pixels-final.json")
    yield run("frames", "frame_control", "--paired", "--repeat", 24, "--out", root/"frames.json")
    yield run("audio", "audio_cost", "--chunks", 1200, "--out", root/"audio-final.json")
    yield run("voice", "asr_delivery", "--clips", clips, "--streams", 1, 2, 4, 8,
              "--delay-ms", 2, "--out", root/"asr-delivery-1.json")
    yield run("voice-busy", "asr_delivery", "--clips", clips, "--streams", 6, 12, 16,
              "--delay-ms", 15, "--out", root/"asr-delivery-busy.json")
    yield run("cancel", "cancel_lab", "--clients", 8, 16, "--repeat", 24, "--timeout-case",
              "--out", root/"cancel-extended.json")
    from .turn_order import VERSIONS
    for tag, base in VERSIONS.items():
        flags = ("--baseline", base) if base else ()
        yield run("reply-"+tag, "turn_order", "--out", root/("reply-"+tag+".json"), *flags)
    packaged = (*client, "--audio", audio)
    yield run("smoke", "team_smoke", *packaged, "--out", root/"release-smoke")
    for n in report.WIDTHS:
        yield run(f"matrix-{n}", "team_soak", *packaged, "--clients", n, "--rounds", 12,
                  "--min-steps", 12, "--min-minutes", 0, "--out", root/f"release-matrix-{n}",
                  *(["--timeline"] if n == 8 else []))
    yield run("soak", "team_soak", *packaged, "--clients", 8, "--rounds", 540, "--min-steps", 500,
              "--min-minutes", 30, "--out", root/"release-soak")


def execute(root, folder, audio=None, clips=None, *, asr_deps=()):
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Use the repository Windows Python 3.12 environment")
    if root.exists() or root.is_symlink():
        raise FileExistsError("Choose a new run directory")
    expected = source_check(folder)
    steps = list(plan(root, folder, audio, clips))
    env = {k:v for k,v in os.environ.items()
           if not k.startswith(("LIVE_", "SKYDIVE_", "BLUE_", "LIVENET")) and
           k not in ("PYTHONPATH", "PYTHONHOME", "PYTHONOPTIMIZE")}
    env["PYTHONUTF8"] = "1"
    vad_env = env.copy()
    if asr_deps:
        if any(not path.is_dir() or os.pathsep in str(path) for path in asr_deps):
            raise ValueError("Expected trusted local CPU dependency directories")
        vad_env["PYTHONPATH"] = os.pathsep.join(map(str, asr_deps))
    # Detect missing optional VAD dependencies before any timed measurement.
    if subprocess.run([sys.executable, "-c",
                      "from importlib.util import find_spec; "
                      "raise SystemExit(not (find_spec('torch') and find_spec('silero_vad')))"],
                      cwd=ROOT, env=vad_env).returncode:
        raise RuntimeError("Missing CPU Torch or Silero VAD. Use --asr-deps with local packages.")
    root.mkdir(parents=True, exist_ok=False)
    with (root/"progress.jsonl").open("x", encoding="utf-8") as f:
        for i, (label, command) in enumerate(steps, 1):
            print(f"[{i}/{len(steps)}] {label}", flush=True)
            start = time.monotonic()
            with (root/(label+".log")).open("xb") as log:
                child = vad_env if label in ("voice", "voice-busy") else env
                process = subprocess.run(command, cwd=ROOT, env=child, stdout=log, stderr=subprocess.STDOUT)
            record = dict(stage=label, elapsed_s=round(time.monotonic()-start, 3), exit=process.returncode)
            f.write(json.dumps(record)+"\n")
            f.flush()
            if process.returncode:
                raise RuntimeError(f"Failed at {label}. Inspect the local {label}.log")
    if source_check(folder) != expected:
        raise ValueError("The kit changed during evaluation")
    report.export(root/"summary", report.collect(root, folder), runs=root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, required=True, help="trusted, unconfigured local build")
    parser.add_argument("--out", type=Path, required=True, help="fresh directory")
    parser.add_argument("--audio", type=Path, help="reuse 8 synthetic files from bench/parallel_voice.ps1")
    parser.add_argument("--clips", type=Path, help="reuse 100 synthetic files from server/asr/synthetic.ps1")
    parser.add_argument("--asr-deps", type=Path, nargs="+", default=[],
                        help="trusted local CPU Torch and Silero packages, only visible to VAD checks")
    parser.add_argument("--plan", action="store_true", help="print the stages without executing")
    a = parser.parse_args()
    args = (a.out.absolute(), a.kit.resolve(), a.audio and a.audio.resolve(), a.clips and a.clips.resolve())
    if a.plan:
        for _, command in plan(*args):
            print(subprocess.list2cmdline(command))
        return
    execute(*args, asr_deps=[path.resolve() for path in a.asr_deps])


if __name__ == "__main__":
    main()
