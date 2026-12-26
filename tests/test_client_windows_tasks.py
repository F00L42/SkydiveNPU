"""Pure fixture checks. No Windows application is opened."""
from pathlib import Path

import pytest

from bench.windows import BY_ID, CASES, GROUPS, summarize
from bench.windows.judge import check, fingerprint, metadata, prepare, verify


def test_exact_groups_and_no_partial_acceptance():
    assert len(CASES) == len(BY_ID) == 20
    rows = [{"id": c.id, "status": "pass" if i < 17 else "fail"} for i, c in enumerate(CASES)]
    assert summarize(rows)["meets_17_of_20"]
    assert not summarize(rows[:19])["meets_17_of_20"]
    assert all(sum(c.group == v for c in CASES) == 4 for v in GROUPS.values())
    with pytest.raises(ValueError):
        summarize(rows + [rows[0]])


def test_t3_needs_marker_and_previous_path_gone(tmp_path):
    path = tmp_path / "new"
    case = BY_ID["T3"]
    prepare(case, path, "nonce", "1111")
    assert not check(case, path, "nonce", "Skydive nonce PASS")
    (path / "周报-初稿").rename(path / "周报-终稿")
    assert check(case, path, "nonce", "")
    assert not check(case, path, "another", "")
    with pytest.raises(FileExistsError):
        prepare(case, path, "nonce", "1111")


def test_explicit_ui_results_and_focus():
    assert not check(BY_ID["K4"], Path("."), "one", "Skydive one PASS")
    assert check(BY_ID["K4"], Path("."), "one", "Skydive one PASS", True)
    assert not check(BY_ID["C4"], Path("."), "one", "演示素材-two")
    assert check(BY_ID["C4"], Path("."), "one", "演示素材-one - 文件资源管理器")
    assert metadata("Skydive abc READY 800x530 @1.5") == dict(inner_css=[800, 530], dpr=1.5)


def test_freeze_and_browser_templates(tmp_path):
    plan = dict(fixtures=fingerprint(), environment={"dpi":144})
    verify(plan, {"dpi":144})
    with pytest.raises(ValueError):
        verify(plan, {"dpi":120})
    plan["fixtures"]["sha256"]["native.py"] = "invalid"
    with pytest.raises(ValueError):
        verify(plan, {"dpi":144})
    for case in CASES:
        folder = tmp_path / case.id
        prepare(case, folder, "aaa", "1234")
        if "browser" in case.app:
            html = (folder / "page.html").read_text("utf8")
            assert f'case "{case.id}"' in html and "__NUMBER__" not in html
