"""Build a searchable offline handbook from the tracked Chinese manuals.

Requires PowerShell 7 (ConvertFrom-Markdown). This is a development tool.
No Markdown code blocks are executed. Only the listed files are rendered.
"""
import argparse
import base64
from collections import Counter
import hashlib
from html import escape, unescape
from html.parser import HTMLParser
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import subprocess
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
PAGES = (
    ("windows", "deploy/PORTABLE.md", "Windows 客户端", "开始"),
    ("upgrade", "docs/Offline_Upgrade.md", "部署、升级与回退", "部署"),
    ("gateway", "docs/Team_Gateway.md", "网关与团队分发", "部署"),
    ("yellow", "docs/Yellow_910B4.md", "黄区 910B4 与 v3", "部署"),
    ("trace", "docs/Trace_Review.md", "会话诊断", "联调"),
    ("pilot", "bench/duplex/PORTABLE.md", "评测工具上手", "联调"),
    ("edge", "docs/Edge_Review.md", "打开 Edge 专项", "联调"),
    ("voice", "docs/Windows_Interruption.md", "中文插话评测", "联调"),
    ("results", "docs/Offline_Results.md", "体验与离线验证", "工程"),
    ("choices", "docs/Open_Source_Review.md", "开源方案对照", "工程"),
)
COMPANIONS = {"docs/Windows_Check.html": "Windows_Check.html", "docs/Trace_Review.html": "Trace_Review.html"}
CONVERT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$src = [Console]::In.ReadToEnd() | ConvertFrom-Json
$pages = foreach ($file in $src) { (ConvertFrom-Markdown -LiteralPath $file).Html }
[Console]::Write((ConvertTo-Json -InputObject @($pages) -Compress))
"""
TITLE = re.compile(r'<h([123])(?: id="[^"]*")?>(.*?)</h\1>', re.S)
FENCE = re.compile(r"(?ms)^([~]{3}|\x60{3})([a-zA-Z0-9_-]*)[ \t]*\n(.*?)^\1[ \t]*(?=\n|$)")
CODE = re.compile(r'<pre><code class="language-([\w-]+)">(.*?)</code></pre>', re.S)


class SafeTags(HTMLParser):
    """Reject unexpected raw HTML instead of turning markup into executable content."""
    tags = set(("p strong em code pre ul ol li blockquote table thead tbody tr th td "
                "hr br h1 h2 h3 a img").split())
    attrs = {"a": {"href"}, "img": {"src", "alt"}, "code": {"class"},
             "h1": {"id"}, "h2": {"id"}, "h3": {"id"}, "ol": {"start"}}

    def handle_starttag(self, tag, attrs):
        if tag not in self.tags or any(k not in self.attrs.get(tag, ()) for k, _ in attrs):
            raise ValueError(f"unexpected markup: {tag}")
        if len(attrs) != len(dict(attrs)):
            raise ValueError("duplicate attribute")
        if tag in ("a", "img"):
            ref = dict(attrs).get("href" if tag == "a" else "src")
            if not ref or any(ord(char) < 32 for char in ref):
                raise ValueError("missing URL")
            if tag == "img" or not ref.startswith("https://"):
                relative("docs/manual.md", ref)

    def handle_endtag(self, tag):
        if tag not in self.tags:
            raise ValueError(f"unexpected closing tag: {tag}")


def raw_html():
    pwsh = shutil.which("pwsh")
    if not pwsh:
        raise RuntimeError("This generator requires PowerShell 7")
    files = [item[1] for item in PAGES]
    process = subprocess.run([pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", CONVERT],
                             cwd=ROOT, input=json.dumps(files).encode(), capture_output=True,
                             timeout=60, check=True)
    return dict(zip(files, json.loads(process.stdout), strict=True))


def verify_commands(source, html):
    raw = [(lang, text) for _, lang, text in FENCE.findall(source)]
    built = [(lang, unescape(text)) for lang, text in CODE.findall(html)]
    if raw != built or html.count("<pre>") != len(raw):
        raise ValueError("command or whitespace changed during rendering")
    return len(raw)


def plain(text):
    return unescape(re.sub("<[^>]+>", "", text)).strip()


def slug(text):
    return re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-")


def headings(page, html):
    index = {}
    toc = []

    def title(match):
        level, content = match.groups()
        text = plain(content)
        name = slug(text)
        if name in index:
            raise ValueError(f"duplicate heading in {page}: {text}")
        item = page if level == "1" else f"{page}-{len(index)}"
        index[name] = item
        toc.append((int(level), item, text))
        return f'<h{level} id="{item}" tabindex="-1">{content}</h{level}>'

    content = TITLE.sub(title, html)
    if not toc or toc[0][0] != 1 or sum(n == 1 for n, *_ in toc) != 1:
        raise ValueError("expected one page title")
    return content, toc, index


def relative(name, url):
    """Resolve a trusted in-repo reference without consulting a browser."""
    p = urlsplit(unescape(url))
    if p.scheme or p.netloc or p.query or "\\" in p.path:
        raise ValueError("expected a repository link")
    path = posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(p.path))) if p.path else name
    if (PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts
            or not re.fullmatch(r"[\w./-]+", path)):
        raise ValueError("unexpected reference")
    return path, unquote(p.fragment)


def png(path):
    file = ROOT/path
    if not path.startswith("docs/evidence/ui/") or file.resolve() != file or file.suffix != ".png":
        raise ValueError("only the synthetic UI gallery may be embedded")
    data = file.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("expected a test image")
    return "data:image/png;base64," + base64.b64encode(data).decode()


def references(name, html, indices, counts, pictures):
    keys = {file: key for key, file, *_ in PAGES}

    def graphic(path, alt, text=""):
        key = Path(path).stem
        if not re.fullmatch("[A-Za-z0-9_-]+", key):
            raise ValueError("unexpected image name")
        pictures[key] = png(path)
        if not text:
            text = f'<img src="{pictures[key]}" alt="{escape(alt)}">'
        counts["image"] += 1
        return f'<button class="graphic" data-picture="{key}" aria-label="放大 · {escape(alt)}">{text}</button>'

    def embedded(match):
        path, _ = relative(name, match[1])
        return graphic(path, unescape(match[2]))

    def link(match):
        url, text = match.groups()
        if url.startswith("https://"):
            counts["external"] += 1
            return (f'<a class="external" href="{escape(unescape(url))}" target="_blank" '
                    f'rel="noopener noreferrer" title="外部参考，需联网">{text}</a>')
        path, section = relative(name, url)
        if not (ROOT/path).exists():
            raise ValueError(f"missing {path}")
        if path in keys:
            target = keys[path] if not section else indices[path][section]
            counts["internal"] += 1
            return f'<a href="#{target}">{text}</a>'
        if path in COMPANIONS:
            counts["local"] += 1
            return f'<a href="{COMPANIONS[path]}" target="_blank" rel="noopener">{text}</a>'
        if path.startswith("docs/evidence/ui/") and path.endswith(".png"):
            return graphic(path, plain(text), text)
        ref = escape(path + ("#" + section if section else ""))
        counts["repository"] += 1
        return f'<button class="ref" data-path="{ref}" title="查看仓库路径 · {ref}">{text}</button>'

    html = re.sub(r'<img src="([^"]+)" alt="([^"]*)" */?>', embedded, html)
    html = re.sub(r'<a href="([^"]+)">(.*?)</a>', link, html, flags=re.S)
    if html.count('<img ') != html.count('<img src="data:image/png;base64,') or '<a href="http' in html:
        raise ValueError("unexpected external resource")
    return html.replace("<table>", '<div class="wide" tabindex="0"><table>').replace("</table>", "</table></div>")


def contents():
    markup = raw_html()
    pages, indices, sources, counts, pictures = {}, {}, {}, Counter(), {}
    for key, path, title, section in PAGES:
        raw = (ROOT/path).read_bytes()
        html = markup[path].replace("\r\n", "\n")
        html = re.sub(r' style="text-align: (?:right|left|center);"', "", html)
        parser = SafeTags()
        parser.feed(html)
        parser.close()
        try:
            counts["commands"] += verify_commands(raw.decode("utf-8-sig").replace("\r\n", "\n"), html)
        except ValueError as e:
            raise ValueError(path) from e
        page, toc, indices[path] = headings(key, html)
        pages[key] = dict(title=title, group=section, path=path, html=page, toc=toc)
        sources[path] = hashlib.sha256(raw).hexdigest()
    for page in pages.values():
        page["html"] = references(page["path"], page["html"], indices, counts, pictures)
    counts["pages"] = len(pages)
    counts["headings"] = sum(len(p["toc"]) for p in pages.values())
    counts["pictures"] = len(pictures)
    return pages, pictures, dict(counts), sources


def trace_files(evidence, timeline):
    """The two example exports and the report must describe the same 192 turns."""
    from deploy.diagnose import quantiles

    result = {}
    for side, filename in (("client", "clients.json"), ("server", "server.json")):
        raw = (evidence/f"trace-example-{side}.json").read_bytes()
        doc = json.loads(raw)
        if (doc["schema"] != 1 or doc["side"] != side or doc["malformed_rows_in_file"]
                or len(doc["sessions"]) != 8 or len(timeline) != 12):
            raise ValueError("wrong diagnostic example")
        slots = doc["sessions"] if side == "client" else doc["sessions"][::-1]
        for i, slot in enumerate(slots):
            if slot["trace"] != f"ec12290000{i+1:06d}" or not slot["closed"]:
                raise ValueError("unexpected trace or unfinished session")
            counts = slot["counts"]
            if counts["say"] != 6 or counts["heard"] != 6:
                raise ValueError("wrong input counts")
            if side == "client":
                if counts["real_steps"] != 12 or counts["result"] != 12:
                    raise ValueError("wrong number of actions")
                continue
            turns = [t for row in timeline for t in row[i]["turns"]]
            if len(turns) != 24 or counts["did"] != 24:
                raise ValueError("incomplete history")
            for field in ("hold_ms", "wait_ms"):
                if quantiles(t[field] for t in turns) != slot["metrics"]["model_"+field]:
                    raise ValueError("different request timings")
        result["Examples/"+filename] = raw
    return result


def display_page(evidence, package):
    """Bind the offline inspector's reference to the same Windows kit as the report."""
    from .display_probe import SCALES, SCHEMA, summarize

    data = json.loads((evidence / "windows-display-v1.json").read_bytes())
    cases = data["cases"]
    if (data["schema"] != SCHEMA or data["version"]["package"] != package or not data["ok"]
            or not re.fullmatch("src-[0-9a-f]{12}", data["version"]["source"])
            or data["summary"] != summarize(cases) or any(r["failed"] for r in data["summary"].values())
            or cases[0]["label"] != "native"
            or [c["label"] for c in cases[-len(SCALES):]] != [f"reference-{v}" for v in SCALES]):
        raise ValueError("wrong display reference or mismatched Windows kit")
    template = Path(__file__).with_name("display_review.html").read_text("utf8")
    if template.count("/*DISPLAY_REFERENCE*/") != 1:
        raise ValueError("missing display reference")
    encoded = json.dumps(data, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    return template.replace("/*DISPLAY_REFERENCE*/", encoded).encode("utf8")


def build(out, *, include_report=False):
    pages, pictures, counts, sources = contents()
    template = Path(__file__).with_name("handbook.html").read_text("utf8")
    data = json.dumps(dict(pages=pages, pictures=pictures, hasReport=include_report), separators=(",", ":"),
                      ensure_ascii=True).replace("<", r"\u003c")
    if template.count("/*BOOK_DATA*/") != 1:
        raise ValueError("wrong template")
    generated = template.replace("/*BOOK_DATA*/", data)
    out.mkdir(parents=True, exist_ok=False)
    files = {"Guide.html": generated.encode("utf8")}
    if include_report:
        from . import offline_report as report
        evidence = ROOT/"docs/evidence"
        data = report.with_stability(report.read(evidence/"offline-windows-v1.json"),
                                     report.read(evidence/"offline-stability-v1.json"))
        files["report.html"] = report.render(data, evidence/"ui").encode("utf8")
        files["Display_Review.html"] = display_page(evidence, data["packages"][report.WINDOWS])
        files.update(trace_files(evidence, data["timeline"]))
        (out/"Examples").mkdir()
    for src, name in COMPANIONS.items():
        files[name] = (ROOT/src).read_bytes()
    for name, file in files.items():
        with (out/name).open("xb") as f:
            f.write(file)
    manifest = dict(schema="handbook-v1", sources=sources, counts=counts,
                    files={n: hashlib.sha256(b).hexdigest() for n, b in files.items()})
    with (out/"handbook-v1.json").open("x", encoding="utf8", newline="\n") as f:
        json.dump(manifest, f, allow_nan=False, indent=2)
        f.write("\n")
    print(json.dumps(counts))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--include-report", action="store_true", help="also render the checked-in evidence")
    args = p.parse_args()
    build(args.out.absolute(), include_report=args.include_report)
