"""Entry point for the stand-alone evaluator, independent of both assistants."""
import hashlib
import json
import os
from pathlib import Path
import sys


def setup(root):
    for key in list(os.environ):
        if key.startswith(("SKYDIVE_", "LIVENET", "LIVE_", "BLUE_", "TCL_", "TK_")):
            del os.environ[key]
    for key, lib in (("TCL_LIBRARY", "tcl8.6"), ("TK_LIBRARY", "tk8.6")):
        os.environ[key] = str(root/"runtime/tcl"/lib)
    if not sys.flags.isolated or any(not Path(s).resolve().is_relative_to(root/"runtime") for s in sys.path):
        raise RuntimeError("non-portable Python path")


def self_test(root):
    import tkinter
    import winsound  # noqa: F401
    from . import annotate, station, targets
    from .calibration import calibrate
    from bench import edge_review, windows_practice

    tcl = tkinter.Tcl()
    if not Path(tcl.eval("info library")).is_relative_to(root):
        raise RuntimeError("missing bundled Tcl")
    info, _ = station.load(root/"clips", "synthetic")
    for name, expected in (("plan.json", station.manifest()), ("recordings.json", station.recording_script()),
                           ("audio.json", info)):
        if json.loads((root/name).read_bytes()) != expected:
            raise ValueError("package mismatch")
    if (root/"review.html").read_text("utf-8") != annotate.page():
        raise ValueError("different annotation page")
    if (root/"Edge_Review.html").read_bytes() != edge_review.page().encode("utf8"):
        raise ValueError("different observation page")
    practice = (root/"Windows_Check.html").read_bytes()
    if windows_practice.SCHEMA.encode() not in practice:
        raise ValueError("practice schema mismatch")
    missing = edge_review.score(edge_review.empty("A"))
    if (missing["safety"] != "incomplete" or missing["main"]["counts"]["missing"] != 60
            or missing["challenges"]["counts"]["missing"] != 8):
        raise ValueError("missing observations were counted")
    for task in ("T2", "K1", "D1"):
        if f'const task = "{task}"' not in targets.page(task):
            raise ValueError("missing application page")
    check = calibrate()
    return dict(**info, python=sys.version.split()[0], tcl=tcl.eval("info patchlevel"),
                edge_plan=missing["plan"], practice_sha256=hashlib.sha256(practice).hexdigest(),
                negative_controls=len(check["negative_controls"]),
                positive_controls=sum(check["controls_accepted"].values()), playback=False)


def main():
    root = Path(sys.executable).resolve().parent
    setup(root)
    if sys.argv[1:] == ["--self-test"]:
        print(json.dumps(self_test(root)))
        return 0
    if sys.argv[1:2] and sys.argv[1] in {"score", "compare", "calibrate", "plan", "annotate"}:
        from .__main__ import main as execute
    elif sys.argv[1:2] and sys.argv[1] in {"run", "check", "sheet", "draft"}:
        from .station import main as execute
    elif sys.argv[1:2] == ["edge"]:
        from bench.edge_review import main as execute
        del sys.argv[1]
    elif sys.argv[1:2] == ["practice"]:
        # bundle.py includes only the self-contained practice.py from deploy.
        from bench.windows_practice import main as execute
        del sys.argv[1]
    else:
        print("Pilot.exe --self-test | check | run | sheet | draft | score | compare | calibrate | plan | annotate | edge | practice")
        print("Use Pilot.exe <command> --help for options. See README.txt for the field procedure.")
        return 0 if not sys.argv[1:] or sys.argv[1:] == ["--help"] else 2
    return execute()


if __name__ == "__main__":
    raise SystemExit(main())
