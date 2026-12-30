"""Offline guide must preserve developer commands and restrict asset inputs."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from bench import handbook as book


def test_single_file_policy_and_packaged_companions():
    text = Path(book.__file__).with_name("handbook.html").read_text("utf8")
    assert "default-src 'none'; connect-src 'none'" in text
    assert text.count("/*BOOK_DATA*/") == 1
    for op in ("window.open(", "fetch(", "XMLHttpRequest", "sessionStorage", "localStorage", "eval("):
        assert op not in text
    assert len({k for k, *_ in book.PAGES}) == 10
    assert len({f for _, f, *_ in book.PAGES}) == 10
    assert all((book.ROOT/f).is_file() for _, f, *_ in book.PAGES)
    assert all((book.ROOT/f).is_file() for f in book.COMPANIONS)


def test_preserve_shell_code_verbatim():
    source = '~~~bash\necho "<a> & 中" \\\n  "$name" \n~~~\n'
    html = '<pre><code class="language-bash">echo "&lt;a&gt; &amp; 中" \\\n  "$name" \n</code></pre>'
    assert book.verify_commands(source, html) == 1
    for wrong in [html.replace("  ", " "), html.replace("bash", "sh"), html.replace("\\", ""), html+html]:
        with pytest.raises(ValueError):
            book.verify_commands(source, wrong)


def test_chinese_links_are_resolved_from_text_not_markdig_ids():
    html, toc, index = book.headings(
        "upgrade", '<h1 id="section">团队版</h1><h2 id="windows">6. 检查 Windows！</h2>')
    assert index["6-检查-windows"] == "upgrade-1"
    assert 'id="upgrade-1"' in html
    assert toc[1] == (2, "upgrade-1", "6. 检查 Windows！")
    with pytest.raises(ValueError):
        book.headings("x", '<h1>内容</h1><h2>同名</h2><h3>同名</h3>')


@pytest.mark.parametrize("tag", [
    "<iframe>", "<base>", '<script>alert()</script>', '<img src="x" onload="bad">',
    '<a href="a" href="b">', '<code style="color:red">', "<form>", "</style>",
    '<a href="javascript:bad">', '<a href="file:///private">', "<a>", '<img src="//other/x">',
])
def test_forbid_unexpected_html(tag):
    with pytest.raises(ValueError):
        book.SafeTags().feed(tag)


@pytest.mark.parametrize("url", [
    "file:///x", "../../other", "..%2F..%2Fother", "//host", "https://example.org",
    "javascript:alert(0)", "c:/private", "data:image/png;base64,xyz", "other?a=b", "..\\image",
])
def test_local_references_must_stay_under_repo(url):
    with pytest.raises(ValueError):
        book.relative("docs/index.md", url)


def test_resolve_manual_images_and_code_separately():
    counts, pics = Counter(), {}
    raw = ('<a href="Offline_Upgrade.md#安装">开始</a>'
           '<a href="../client/panel.py">实现</a>'
           '<a href="Trace_Review.html">诊断</a>'
           '<img src="evidence/ui/strip-step.png" alt="状态" />')
    html = book.references("docs/Trace_Review.md", raw, {"docs/Offline_Upgrade.md": {"安装": "upgrade-1"}},
                           counts, pics)
    assert counts == dict(internal=1, repository=1, local=1, image=1)
    assert 'href="#upgrade-1"' in html and 'data-path="client/panel.py"' in html
    assert 'href="Trace_Review.html"' in html and pics["strip-step"].startswith("data:image/png")
    with pytest.raises(ValueError):
        book.png("docs/private.png")


def test_offline_display_report_uses_the_same_windows_package():
    from bench import check_display_review

    with pytest.raises(ValueError, match="wrong display reference"):
        book.display_page(book.ROOT / "docs/evidence", "f" * 64)
    text = check_display_review.page().decode("utf8")
    evidence = json.loads((book.ROOT / "docs/evidence/windows-display-review-v1.json").read_bytes())
    assert evidence["sha256"] == hashlib.sha256(text.encode("utf8")).hexdigest()
    assert "/*DISPLAY_REFERENCE*/" not in text
    assert "default-src 'none'; connect-src 'none'" in text
    assert all(k not in text for k in (
        "localStorage", "sessionStorage", "fetch(", "XMLHttpRequest", "sendBeacon", "document.cookie",
        ".innerHTML", "eval(", "document.write", "clipboard", "http://", "https://",
    ))


def test_display_comparison_checks_coverage_and_conditions():
    from bench import check_display_review as reader

    node = shutil.which("node")
    if not node:
        pytest.skip("Optional Node.js check for the standalone display report")
    logic = reader.page().decode("utf8").partition("<script>")[2].partition("const $=")[0]
    code = logic + reader.FIXTURES + """
    const assert=require("node:assert/strict")
    inspect(base)
    const imported=inspect(broken()), secondaryReport=inspect(secondary())
    const native=imported.cases[0]
    assert.equal(matching(imported,native),base.cases[0])
    assert.equal(matching(secondaryReport,secondaryReport.cases[1]),null)
    const issue=measurements(native,"notice","hold_timeout")
    assert.equal(issue.margin,-12)
    assert.equal(issue.issue,"提示过宽")
    assert.equal(measurements(native,"note","long-1").issue,"遮挡")
    assert.equal(measurements(native,"strip","on-4").issue,"按钮重叠")
    native.groups.note["long-1"]={missing:true,ok:false}
    inspect(imported)
    assert.equal(measurements(native,"note","long-1").margin,null)
    native.effective+=.02
    assert.equal(matching(imported,native),null)
    native.effective=base.cases[0].effective
    imported.version.source="src-000000000000"
    assert.equal(matching(imported,native),null)
    for(const change of negatives()){
      const d=structuredClone(base)
      change(d)
      assert.throws(()=>inspect(d))
    }
    console.log(JSON.stringify(negatives().length))
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_", "SKYDIVE_", "LIVE_"))}
    p = subprocess.run([node, "-"], input=code.encode(), env=env, capture_output=True, timeout=20)
    assert p.returncode == 0, p.stderr[-500:]
    assert json.loads(p.stdout) == 34
