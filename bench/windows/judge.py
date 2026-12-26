"""Checks only the state of the task's own windows and new fixture directory."""
import hashlib
import json
import re
from dataclasses import asdict
from pathlib import Path

from . import CASES

HERE = Path(__file__).resolve().parent


def fingerprint():
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(HERE.iterdir()) if p.suffix in (".py", ".html")}
    return {"cases": [asdict(c) for c in CASES], "sha256": files}


def verify(plan, env):
    if plan["fixtures"] != fingerprint() or plan["environment"] != env:
        raise ValueError("Frozen fixture or environment mismatch")


def prepare(case, path, nonce, number):
    path.mkdir(parents=True, exist_ok=False)
    name = case.id
    if "browser" in case.app:
        html = (HERE / "browser.html").read_text("utf8")
        html = html.replace("__ID__", name).replace("__RUN__", nonce).replace("__NUMBER__", number)
        (path / "page.html").write_text(html, encoding="utf8")
    if name == "C4":
        for prefix in ("会议笔记", "演示素材", "活动方案"):
            (path / f"{prefix}-{nonce}").mkdir()
    if name == "T3":
        (path / "周报-初稿").mkdir()
        (path / "周报-初稿" / f"标识-{nonce}.txt").touch()
    if name == "M1":
        for title in ("验收记录", "预算清单"):
            (path / f"{title}.txt").touch()
    if name == "M3":
        (path / "项目资料" / "交付包").mkdir(parents=True)
        (path / "项目资料" / "原始文件").mkdir()


def check(case, path, nonce, title, switched=False):
    if case.id == "T3":
        return (not (path / "周报-初稿").exists()
                and (path / "周报-终稿" / f"标识-{nonce}.txt").is_file())
    if case.id == "C4":
        return f"演示素材-{nonce}" in title
    if "+" in case.app and not switched:
        return False
    return f"Skydive {nonce} PASS" in title


def metadata(title):
    m = re.search(r"READY (\d+)x(\d+) @(\d+(?:\.\d+)?)", title)
    return {"inner_css": [int(m[1]), int(m[2])], "dpr": float(m[3])} if m else None


def save_new(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
