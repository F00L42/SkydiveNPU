"""Build a stand-alone font and layout check from a verified Windows TEAM kit."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from deploy import layout, portable, release, transfer
from .display_probe import SCHEMA, SCALES, UI_FILES, summarize


NAME = "Skydive-Display-Windows-x64.zip"
GUIDE = r"""SkydiveNPU  ·  显示自检
=========================================

1  完整解压压缩包，进入 Display，双击 Skydive-Display.exe。
   无需安装 Python。不需要站点、邀请或模型。无需复制到真实客户端目录。
2  选择「主屏」查看当前 Tk 字体、工作区和输入样例的测试结果。
   可切到其他屏幕参数或 100% 至 300% 的参考档。未读取到 DPI 会提示复核。
3  在单独解压的同版 Skydive 客户端中打开 Skydive-Demo.exe。
   点右上角「示例」，分别看长回答、批注、自动停止提示。
   如果只在实际操作时出现问题，另记所在显示器、缩放、系统文字大小、输入法和发生时的步骤。
   正式客户端可能自动共享整个桌面并开麦。现场未授权时请仅用离线演示。
4  需要交给开发者时点「导出 JSON…」，选择新的本地文件名。转交前请核对内容。
   文件只含版本、屏幕和工作区尺寸、DPI、首选字体是否可用、控件和测试计数。
   不含截图、录音、业务文本、窗口标题、电脑名、用户名或授权信息。默认不写出文件。

自检用同版代码、Tk 和 Pillow 在隐藏窗口测量。会话与输入接口停用。
测量结果反映固定样例的布局尺寸，不能代替实际绘制、字体可读性、候选窗和跨屏拖动检查。
长内容可以折叠。某个样例需要复核时，先看样例编号和本机参数。
主屏按启动时的 Tk 比例测量面板，悬浮条另用系统 DPI。其他屏幕按各自参数模拟。
参考档采用 3840 × 2100 工作区，不修改 Windows 设置。
相同客户代码标识不代表安装包完全相同。导出结果中的 package 对应基础包 SHA256。

命令行批量测量（PowerShell，进入 Display 后）

$p = Start-Process -FilePath .\Skydive-Display.exe -ArgumentList '--out .\display.json' -WindowStyle Hidden -PassThru -Wait
$p.ExitCode

0 为样例通过，1 为运行或写入失败，2 为参数错误，3 为已写出但有待复核项。
文件必须是新的 JSON。请保留旧结果再换新文件名。
"""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def build(kit, output, binary):
    transfer.check(kit)
    client = kit / layout.CLIENT_NAME
    expected = layout.client_source_tag(lambda name: (portable.ROOT/name).read_bytes())
    data = dict(source=expected, package=release.digest(client), modules={})
    with zipfile.ZipFile(client) as source, zipfile.ZipFile(output, "x") as z:
        def add(name, body):
            item = zipfile.ZipInfo("Display/"+name)
            item.create_system = 3
            item.external_attr = (0o100755 if name.endswith(".exe") else 0o100644) << 16
            z.writestr(item, body, compress_type=zipfile.ZIP_DEFLATED, compresslevel=5)

        def same(name, path):
            raw = source.read("Skydive/"+name)
            require(raw == path.read_bytes(), f"Rebuild to match {name}")
            add(name, raw)

        require(layout.client_source_tag(lambda name: source.read(release.APP+name)) == expected,
                "Client source differs from this kit")
        add(binary.name, binary.read_bytes())
        add("README.txt", GUIDE.replace("\n", "\r\n").encode("utf-8-sig"))
        for src, rel in portable.python_files():
            rel = Path(rel)
            if rel.parts[:2] == ("Lib", "site-packages"):
                if rel.parts[2] != "PIL" and not rel.parts[2].lower().startswith("pillow-"):
                    continue
            same("runtime/"+rel.as_posix(), src)
        add("runtime/python312._pth", source.read("Skydive/runtime/python312._pth"))
        for name in ("Zig.txt", "MinGW.txt"):
            add("third_party/"+name, source.read("Skydive/third_party/"+name))
        for name in UI_FILES:
            path = "client/"+name+".py"
            same("runtime/app/"+path, portable.ROOT/path)
            data["modules"][name] = hashlib.sha256((portable.ROOT/path).read_bytes()).hexdigest()
        for name in ("bench/__init__.py", "deploy/__init__.py", "bench/display_probe.py", "bench/display_view.py"):
            add("runtime/app/"+name, (portable.ROOT/name).read_bytes())
        add("runtime/app/bench/display.json", (json.dumps(data, indent=2)+"\n").encode())
    return dict(source=expected, package=data["package"])


def verify(archive, work, version):
    with zipfile.ZipFile(archive) as z:
        files = [n.lower() for n in z.namelist()]
        require(len(set(files)) == len(files) and z.testzip() is None, "damaged archive")
        require([n for n in files if n.endswith(".exe")] == ["display/skydive-display.exe"], "wrong launcher")
        require(not any(not n.startswith("display/") or ":" in n or "\\" in n or
                        set(n.split("/")) & {".local", "..", "runs", "upstream", "server"} or
                        n.endswith((".key", ".pem", ".pfx", ".pyc", "livenet.dll")) for n in files), "invalid file")
        app = "display/runtime/app/"
        allowed = {"client/"+name+".py" for name in UI_FILES} | {
            "bench/__init__.py", "deploy/__init__.py", "bench/display.json",
            "bench/display_probe.py", "bench/display_view.py"}
        require({n[len(app):] for n in files if n.startswith(app)} == allowed, "unexpected application code")
        z.extractall(work)
    root = work / "Display"
    cli, result = root/"Skydive-Display.exe", work/"本机 布局.json"
    env = dict(os.environ, LOCALAPPDATA=str(work/"profile"), APPDATA=str(work/"profile"),
               LIVE_KEY="not-a-real-key", SKYDIVE_CONFIG=str(work/"fictional/profile.json"))

    def run(*args):
        return subprocess.run([cli, *args], cwd=work, env=env, capture_output=True, timeout=60).returncode

    require(run("--out", result) == 0, "layout test failed on build host")
    raw = result.read_bytes()
    report = json.loads(raw)
    n = len(report["cases"])
    require(report["schema"] == SCHEMA and report["ok"] and report["version"] == version
            and n == len(report["displays"])+len(SCALES) and report["summary"] == summarize(report["cases"])
            and all(report["summary"][k]["checked"] == n*count and not report["summary"][k]["failed"]
                    for k, count in (("notice", 16), ("note", 15), ("strip", 12))), "wrong coverage")
    require(run("--out", result) == 1 and result.read_bytes() == raw, "overwrote prior check")
    require(run("--mic") == 2 and run("--out", work/"wrong.txt") == 1, "unexpected argument")
    require(not (root/"runs").exists() and not (work/"wrong.txt").exists()
            and not (work/"profile/SkydiveNPU").exists(), "unexpected runtime files")
    return len(files), n


def package(kit, dest):
    require(sys.platform == "win32" and sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32,
            "use Windows x64 Python 3.12")
    if dest.exists() or dest.is_symlink():
        raise FileExistsError("Use a new output ZIP")
    dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix="display-") as tmp:
        work = Path(tmp)
        archive = work/NAME
        version = build(kit, archive, portable.launcher(work, display=True))
        files, cases = verify(archive, work/"解压 测试", version)
        archive.rename(dest)
    print(json.dumps(dict(files=files, cases=cases, sha256=release.digest(dest), **version)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    package(a.kit.resolve(), a.out.absolute())
