"""Assemble a standalone UI preview from the published Field kit, without a live client.

Usage: python -m bench.preview_pack --field SkydiveNPU-Field.zip --out Skydive-Preview-Windows-x64.zip
This frozen bundle takes only the Display runtime, unchanged demo launcher,
unchanged demo module, plus the UI-only adapter and two local HTML pages.
"""
import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
import tempfile
import zipfile

from .field import DISPLAY
from .handbook import ROOT


FIELD_SHA = "8a170a31878126e384f2fe2fe52066ccce8b0bb09e859e133302a9e84ff29396"
NAME = "Skydive-Preview-Windows-x64.zip"
HOME = "Preview/"
DEMO = "Skydive-Demo.exe"
PROBE = "Skydive-Display.exe"
APP = "runtime/app/"
ADAPTER = APP+"deploy/portable_entry.py"
MODULE = APP+"client/demo.py"
CARD = "Layout_Check.html"
PHOTOS = ("guard", "note", "answer")
README = """SkydiveNPU　离线界面复查
========================================
完整解压至新目录，在 Preview 里直接使用。不需要网络、服务、设备权限或 Python。
这个包没有正式客户端，不能用于接入。保留两个 EXE 与 runtime 在同一目录。

1. 双击绿色播放图标 Skydive-Demo.exe，确认窗口显示「离线演示」。
   打开 Layout_Check.html，对照本机实际绘制记录结果。可以只选出问题的一项。
   单击「示例」依次试长回答、移动长批注和自动停止。草稿只填测试内容。
   开麦和执行过程均为模拟。Esc 在演示窗口中暂停，关闭演示不会保存文字。

2. 双击显示器图标 Skydive-Display.exe，运行隐藏控件的尺寸自检。
   它只读取显示器尺寸、工作区、缩放和字体可用性，不采集桌面。
   需要记录时才点「导出 JSON…」。将该文件载入 Layout_Check.html 可填入本机参数。
   Display_Review.html 可单独查看完整自检，在导入之前显示开发机参考数据。

3. 每份记录只对应一块屏幕的一组设置。换屏或改缩放前先导出本次记录。
   页面支持重新打开这一份记录，勿把设备自检和人工观察相互替代。
   按现场要求决定哪些文件可以转交。不包含截图、录音、业务内容或用户名。
   标签页只在内存中保存进度。刷新、关闭或清空前确认需要的文件已保存。

本包运行同版的 client/demo.py 和界面模块。入口仅提供窗口位置、屏幕与 DPI 等布局接口。
演示条位于窗口内，不验证屏幕顶层覆盖、实体接管、麦克风、真实点击或跨机延时。
"""


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def render():
    # Reuse the exact manual import checks from the stand-alone reader.
    folder = Path(__file__).parent
    source = (folder/"display_review.html").read_text("utf8")
    checks = source[source.index("const kinds="):source.index("function matching(")]
    require("function inspect(doc)" in checks and "</script>" not in checks, "display parser changed")
    template = (folder/"preview_card.html").read_text("utf8")
    images = {}
    for name in PHOTOS:
        data = (ROOT/"docs/evidence/ui"/f"demo-{name}.png").read_bytes()
        require(data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) < 400_000, "unexpected demo photo")
        images[name] = "data:image/png;base64," + base64.b64encode(data).decode("ascii")
    for mark, content in (("/*VALIDATOR*/", checks), ("/*PHOTOS*/", json.dumps(images))):
        require(template.count(mark) == 1, "unexpected observation template")
        template = template.replace(mark, content)
    return template.encode("utf8")


def assemble(field):
    require(not field.is_symlink() and field.is_file(), "expected local field ZIP")
    require(field.stat().st_size == 80_314_777, "unexpected field length")
    raw = field.read_bytes()
    require(sha(raw) == FIELD_SHA, "unexpected field version")
    with zipfile.ZipFile(io.BytesIO(raw)) as main:
        display = main.read("SkydiveNPU/"+DISPLAY)
        windows = main.read("SkydiveNPU/team/Skydive-Windows-x64-team.zip")
        review = main.read("SkydiveNPU/Display_Review.html")
    files = {}
    with zipfile.ZipFile(io.BytesIO(display)) as source, zipfile.ZipFile(io.BytesIO(windows)) as client:
        for name in source.namelist():
            require(name.startswith("Display/"), "wrong display runtime")
            rel = name[len("Display/"):]
            if rel != "README.txt":
                files[rel] = source.read(name)
        metadata = json.loads(files[APP+"bench/display.json"])
        require(metadata["package"] == sha(windows), "mismatched release")
        for name in metadata["modules"]:
            rel = APP+"client/"+name+".py"
            require(files[rel] == client.read("Skydive/"+rel), "mismatched UI module")
        files[DEMO] = client.read("Skydive/"+DEMO)
        files[MODULE] = client.read("Skydive/"+MODULE)
    require(files[MODULE] == (ROOT/"client/demo.py").read_bytes(), "demo changed")
    files[ADAPTER] = Path(__file__).with_name("preview_entry.py").read_bytes()
    files[APP+"bench/preview.json"] = (json.dumps(dict(
        client={k: metadata[k] for k in ("source", "package")}, demo=sha(files[MODULE])))+"\n").encode()
    files[CARD] = render()
    files["Display_Review.html"] = review
    files["README.txt"] = README.replace("\n", "\r\n").encode("utf-8-sig")
    return files


def review_names(names):
    names = list(names)
    allowed = {
        "client/__init__.py", "client/activity.py", "client/panel.py", "client/demo.py",
        "client/strip.py", "client/overlay.py", "client/panel_widgets.py",
        "bench/__init__.py", "bench/display.json", "bench/preview.json",
        "bench/display_probe.py", "bench/display_view.py",
        "deploy/__init__.py", "deploy/portable_entry.py",
    }
    require(len(names) == 1688 and len(set(k.casefold() for k in names)) == len(names), "unexpected count")
    require({n for n in names if n.lower().endswith(".exe")} == {DEMO, PROBE}, "unexpected launcher")
    require({n[len(APP):] for n in names if n.startswith(APP)} == allowed, "unexpected application files")
    require({n for n in names if "/" not in n} == {DEMO, PROBE, CARD, "README.txt", "Display_Review.html"},
            "unexpected document")
    for n in names:
        require(not (":" in n or "\\" in n or set(n.lower().split("/")) &
                     {"", ".", "..", ".local", "runs", "server", "livenet.dll", "upstream", "numpy", "paramiko", "mss"}),
                "unexpected preview file")


def package(field, dest):
    if dest.suffix.lower() != ".zip" or dest.exists() or dest.is_symlink():
        raise FileExistsError("choose a new ZIP path")
    files = assemble(field)
    review_names(files)
    dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        trial = Path(tmp)/NAME
        with zipfile.ZipFile(trial, "x") as archive:
            for name, data in sorted(files.items()):
                item = zipfile.ZipInfo(HOME+name)
                item.create_system = 3
                item.external_attr = (0o100755 if name.endswith(".exe") else 0o100644) << 16
                archive.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=5)
        with zipfile.ZipFile(trial) as z:
            require(z.namelist() == [HOME+n for n in sorted(files)], "unexpected entries")
            for name, data in files.items():
                require(z.read(HOME+name) == data, "contents changed")
        contents = trial.read_bytes()
        with dest.open("xb") as out:
            out.write(contents)
    require(dest.read_bytes() == contents, "preview archive changed")
    return dict(files=len(files), size_bytes=len(contents), sha256=sha(contents), page=sha(files[CARD]))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--field", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    print(json.dumps(package(a.field, a.out)))
