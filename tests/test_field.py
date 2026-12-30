"""Check an isolated field archive without loading any real executable."""
import hashlib
import json
from pathlib import Path
import zipfile

import pytest

from bench import field


def test_pack_is_repeatable_and_every_item_is_checksummed(tmp_path):
    files = {name: name.encode("ascii") for name in field.CONTENTS}
    a, b = tmp_path / "a.zip", tmp_path / "b.zip"
    first = field.write(a, files)
    assert field.write(b, dict(reversed(files.items()))) == first
    assert a.read_bytes() == b.read_bytes()
    with zipfile.ZipFile(a) as z:
        assert len(z.namelist()) == 25 and z.testzip() is None
        raw = z.read(field.PREFIX + field.SUMS)
        assert field.sha(raw) == first
        assert raw.decode().splitlines() == [field.sha(files[p]) + "  " + p for p in sorted(files)]
        for name in field.CONTENTS:
            assert z.read(field.PREFIX + name) == files[name]
    with pytest.raises(FileExistsError):
        field.write(a, files)
    with pytest.raises(FileExistsError):
        field.package(tmp_path, a, b, a)
    assert a.read_bytes() == b.read_bytes()


@pytest.mark.parametrize("unexpected", ["team/.local/sites.json", "run/log", "pilot.exe", "../file"])
def test_only_the_frozen_list_can_be_distributed(tmp_path, unexpected):
    files = {p: b"example" for p in field.CONTENTS}
    archive = tmp_path / "archive.zip"
    with pytest.raises(ValueError):
        field.write(archive, {**files, unexpected: b"example"})
    del files[field.PILOT]
    with pytest.raises(ValueError):
        field.write(archive, files)
    assert not archive.exists()


def test_refuse_wrong_kit_and_tools(tmp_path, monkeypatch):
    wrong = tmp_path / "wrong.zip"
    wrong.write_bytes(b"this must never enter the field package")
    with pytest.raises(ValueError, match="unexpected field input"):
        field.checked(wrong, field.TOOLS[field.DISPLAY])
    monkeypatch.setattr(field.transfer, "check", lambda p: b"another build")
    out = tmp_path / "out.zip"
    with pytest.raises(ValueError, match="results differ"):
        field.package(tmp_path, wrong, wrong, out)
    assert not out.exists()
    assert list(tmp_path.iterdir()) == [wrong]


def test_start_guide_and_tool_pin_refer_to_the_measured_kit():
    text = Path(field.__file__).with_name("FIELD_START.txt").read_text("utf8")
    data = json.loads((field.handbook.ROOT / "docs/evidence/windows-display-v1.json").read_bytes())
    assert data["version"]["source"] in text
    assert "Skydive-Demo.exe" in text and "--preview" in text
    for p in [*field.TOOLS, *field.PAGES]:
        assert (p.split("/")[0] if "/" in p else p) in text
    assert len(set(field.TOOLS.values())) == 2
    assert all(len(bytes.fromhex(v)) == hashlib.sha256().digest_size for v in field.TOOLS.values())
