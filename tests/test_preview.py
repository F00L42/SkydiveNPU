"""UI-only handoff boundaries and observation data contract."""
import ast
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from bench import preview_entry, preview_pack as kit
from bench.check_display_review import FIXTURES


def test_adapter_never_dispatches_a_normal_client_or_imports_a_transport():
    for args in ([], ["--demo"], ["--check"], ["--mic"], ["--help"],
                 ["--offline-demo", "--mic"], ["--diagnose"], ["--bench-plan", "jobs"]):
        assert preview_entry.main(args) == 1
    data = Path(preview_entry.__file__).read_text("utf8")
    tree = ast.parse(data)
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.add(node.module)
        elif isinstance(node, ast.Import):
            names.update(i.name for i in node.names)
    assert names == {"ctypes", "sys", "hashlib", "json", "pathlib", "bench", "client"}
    for entry in ("SendInput", "GetWindowText", "SetWindowsHook", "BitBlt", "Record", "ShellExecute",
                  "startfile", "subprocess", "socket", "waveIn", "clipboard"):
        assert entry not in data
    assert "display_probe.offline_widgets()" in data


def test_wrong_input_and_existing_zip_refused_before_any_output(tmp_path):
    source = tmp_path / "wrong.zip"
    source.write_bytes(b"not a package")
    dest = tmp_path / "existing.zip"
    dest.write_bytes(b"prior")
    with pytest.raises(FileExistsError):
        kit.package(source, dest)
    assert dest.read_bytes() == b"prior"
    with pytest.raises(ValueError, match="length"):
        kit.package(source, tmp_path / "new.zip")
    assert not (tmp_path / "new.zip").exists()


def test_whitelist_excludes_the_live_launcher_and_client():
    names = [kit.PROBE, kit.DEMO, kit.CARD, "Display_Review.html", "README.txt"]
    names += [kit.APP+p for p in (
        "client/__init__.py", "client/demo.py", "client/activity.py", "client/panel.py", "client/strip.py",
        "client/panel_widgets.py", "client/overlay.py", "bench/__init__.py", "bench/display_probe.py",
        "bench/display_view.py", "bench/display.json", "bench/preview.json", "deploy/__init__.py",
        "deploy/portable_entry.py")]
    names += [f"runtime/Lib/item{i}.py" for i in range(1688-len(names))]
    kit.review_names(names)
    for extra in ["Skydive.exe", kit.DEMO.upper(), kit.APP+"client/session.py", "runtime/../extra",
                  "runtime/.local/ssh.json", "runtime/livenet.dll", "runtime/Lib/paramiko/x.py",
                  "runtime/Lib/mss/a.py", "runtime/x:r", "runtime/Lib/server/profile.py"]:
        with pytest.raises(ValueError):
            kit.review_names(names[:-1] + [extra])


def test_offline_card_has_only_embedded_examples():
    raw = kit.render().decode("utf8")
    assert raw.count("data:image/png;base64,") == 3
    assert "default-src 'none'; connect-src 'none'" in raw
    for text in ["/*VALIDATOR*/", "/*PHOTOS*/", "document.cookie", "clipboard", "localStorage",
                 "sessionStorage", "fetch(", "WebSocket(", "XMLHttpRequest", "innerHTML",
                 "insertAdjacentHTML", "sendBeacon", "eval(", "https://", "http://"]:
        assert text not in raw
    assert raw.count("function inspect(doc)") == 1


def test_opinion_and_dimension_checks_are_independent():
    node = shutil.which("node")
    if not node:
        pytest.skip("optional Node.js verification of observation format")
    example = (kit.ROOT / "docs/evidence/windows-display-v1.json").read_text("utf8")
    logic = kit.render().decode("utf8").partition("<script>")[2].partition("const byId=")[0]
    tests = r"""
    const assert=require("node:assert/strict")
    const original=decode(base).screens[0]
    const record=applyProbe(fresh(),original)
    assert.equal(record.settings.where,"main")
    assert.equal(record.probe.failed,0)
    assert.deepEqual(totals(record),{pass:0,errors:0,pending:10})
    record.rows[0]={id:"guard",code:"outside",side:"right",when:"move"}
    assert.deepEqual(totals(examine(record)),{pass:0,errors:1,pending:9})
    assert.deepEqual(decode(JSON.parse(JSON.stringify(record))).record,record)
    assert.equal(record.probe.failed,0)
    const other=applyProbe(fresh(),decode(secondary()).screens[1])
    assert.equal(other.settings.where,"secondary")
    const failed=applyProbe(fresh(),decode(broken()).screens[0])
    assert.equal(failed.probe.failed,3)
    assert.equal(totals(failed).errors,0)
    const missing=applyProbe(fresh(),decode(broken()).screens[1])
    assert.equal(missing.probe.failed,null)
    assert.equal(missing.settings.scale,null)
    const cases=[
      d=>d.schema="foreign",d=>d.source="older",d=>d.scope="real",
      d=>d.raw="private",d=>d.settings.user="name",d=>d.settings.ime="constructor",
      d=>d.settings.os=null,d=>d.settings.h=200.5,d=>d.settings.text=550,
      d=>d.settings.w=-1100,d=>d.settings.scale="150",d=>d.settings.where="left",
      d=>d.rows.reverse(),d=>d.rows.pop(),d=>d.rows.push(d.rows[0]),
      d=>d.rows[0].code="pass",d=>d.rows[1].side="left",d=>d.rows[1].when="steady",
      d=>d.rows[0].content="input",d=>d.rows[0].when="sometimes",d=>d.rows[0].code=" <script>",
      d=>d.probe.dpi=1,d=>d.probe.work=[1234567,1080],d=>d.probe.index=2,
      d=>d.probe.preferred=1,d=>d.probe.checked=2,d=>d.probe.failed=44,d=>d.probe.window="title",
      d=>d.probe.hold_timeout=false,d=>d.probe.long=1,d=>d.settings.scale=222
    ]
    for(const [raw,bad] of [[record,cases],[base,negatives()]]){
      for(const [i,mutate] of bad.entries()){
        const d=structuredClone(raw)
        mutate(d)
        assert.throws(()=>decode(d),"accepted fixture "+i)
      }
    }
    for(const k of ["source","package"]){
      const d=structuredClone(base)
      d.version[k]=k==="source"?"src-000000000000":"0".repeat(64)
      assert.throws(()=>decode(d))
    }
    console.log(JSON.stringify([cases.length,negatives().length]))
    """
    code = logic + "\nconst base=" + example + "\n" + FIXTURES + tests
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_", "SKYDIVE_", "LIVE_"))}
    result = subprocess.run([node, "-"], input=code.encode(), capture_output=True, timeout=25, env=env)
    assert result.returncode == 0, result.stderr[-600:]
    assert json.loads(result.stdout) == [31, 34]
