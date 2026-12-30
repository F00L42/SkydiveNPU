"""Display tool has a separate entry point and never starts the live client."""
from copy import deepcopy
import json
from pathlib import Path, PureWindowsPath
from unittest.mock import Mock

import pytest

from bench import display_probe as probe
from deploy import portable


@pytest.mark.parametrize("args", [
    ["--mic"], ["--task", "demo"], ["--offline-demo"], ["--out"],
    ["--out", "file.json", "--mic"], ["--out", "one.json", "--out", "two.json"],
])
def test_refuse_other_entry_points(args, monkeypatch):
    call = Mock(side_effect=AssertionError("unexpected initialization"))
    monkeypatch.setattr(probe, "bootstrap", call)
    assert probe.main(args) == 2
    call.assert_not_called()


@pytest.mark.parametrize("options", [
    {"pilot": True, "display": True}, {"demo": True, "display": True}, {"demo": True, "pilot": True},
])
def test_launcher_cannot_mix_modes(tmp_path, options):
    with pytest.raises(ValueError):
        portable.launcher(tmp_path, **options)


def test_output_create_only(tmp_path):
    p = tmp_path/"新 目录.json"
    probe.write(p, {"ok": True})
    with pytest.raises(FileExistsError):
        probe.write(p, {"ok": False})
    assert json.loads(p.read_bytes()) == {"ok": True}
    with pytest.raises(ValueError):
        probe.write(tmp_path/"file.ini", {})
    assert list(tmp_path.iterdir()) == [p]


@pytest.mark.parametrize("name", [r"\\example.invalid\share\report.json", "result:extra.json"])
def test_reject_nonlocal_or_stream_before_file_io(name):
    with pytest.raises(ValueError, match="local path"):
        probe.check_output(PureWindowsPath(name))


@pytest.mark.parametrize("expect", [True, False])
def test_headless_exit_code_and_silent_export(tmp_path, monkeypatch, expect):
    for name in ("bootstrap", "windows", "offline_widgets"):
        monkeypatch.setattr(probe, name, lambda: None)
    data = dict(ok=expect)
    measure = Mock(return_value=data)
    monkeypatch.setattr(probe, "measure", measure)
    file = tmp_path/"layout.json"
    assert probe.main(["--out", str(file)]) == (0 if expect else 3)
    assert json.loads(file.read_bytes()) == data
    with pytest.raises(FileExistsError):
        probe.main(["--out", str(file)])
    measure.assert_called_once_with(None, None, None)


def test_margins_include_all_edges_and_nonempty_inner_box():
    box = (-30, 25, 100, 90)
    assert probe.borders(box, (-28, 40, 80, 88)) == 2
    assert probe.borders(box, (-30, 40, 80, 80)) == 0
    for escaped in [(-31, 40, 80, 80), (0, 24, 80, 80), (0, 40, 101, 80), (0, 40, 80, 91),
                    (0, 40, 0, 80), (0, 80, 80, 80)]:
        assert probe.borders(box, escaped) < 0


def test_fixed_probe_data_matches_the_checked_in_controls():
    root = Path(__file__).resolve().parents[1]
    data = json.loads((root/"docs/evidence/windows-display-v1.json").read_bytes())
    source = json.loads((root/"docs/evidence/offline-windows-v1.json").read_bytes())
    assert data["version"]["package"] == source["packages"]["Skydive-Windows-x64-team.zip"]
    assert data["schema"] == probe.SCHEMA and data["ok"]
    cases = data["cases"]
    assert cases[0]["label"] == "native"
    assert [row["label"] for row in cases[-8:]] == [f"reference-{i}" for i in probe.SCALES]
    assert probe.summarize(cases) == data["summary"]
    for key, count in (("notice", 16), ("note", 15), ("strip", 12)):
        assert data["summary"][key]["checked"] == count*len(cases)
        assert data["summary"][key]["failed"] == 0
    for row in cases:
        assert not row["groups"]["notice"]["hold_timeout"]["folded"]
        assert row["groups"]["notice"]["long"]["folded"]
        assert row["groups"]["note"]["long-1"]["padding"] > 0
    trial = deepcopy(cases)
    trial[-1]["groups"]["strip"]["on-2"]["ok"] = False
    trial[0]["groups"]["note"]["long-3"] = dict(ok=False, missing=True)
    bad = probe.summarize(trial)
    assert bad["note"]["issues"] == [["native", "long-3"]]
    assert bad["strip"]["issues"] == [["reference-300", "on-2"]]
    assert bad["notice"] == data["summary"]["notice"]


def test_ui_source_is_exactly_the_fixed_examples():
    import ast

    tree = ast.parse((Path(__file__).resolve().parents[1]/"client/demo.py").read_text("utf8"))
    assert probe.LONG in [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)]
    assert "session" not in probe.UI_FILES and "desktop" not in probe.UI_FILES
