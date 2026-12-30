"""Entry point used solely by the windowed Windows distribution."""
from contextlib import redirect_stdout
import ctypes
import io
import json
import os
from pathlib import Path
import sys


def isolate(root):
    # Set these before importing any application or third-party modules.
    for key in list(os.environ):
        if key.startswith(("SKYDIVE_", "LIVENET", "LIVE_", "BLUE_", "TCL_", "TK_")):
            del os.environ[key]
    config = root / ".local" / "ssh.json"
    os.environ["SKYDIVE_CONFIG"] = str(config)
    os.environ["SKYDIVE_REQUIRE_FIFO"] = "1"
    os.environ["TCL_LIBRARY"] = str(root / "runtime/tcl/tcl8.6")
    os.environ["TK_LIBRARY"] = str(root / "runtime/tcl/tk8.6")
    return config


def self_test(root):
    # Tcl() does not create windows. Loading the transport does not connect.
    import tkinter
    import mss
    import numpy
    import paramiko
    from client import audio, demo, panel
    from client.reference import DLL, ROOT, wire
    from . import windows

    if not sys.flags.isolated or ROOT != root or any(
            not Path(p).resolve().is_relative_to(root / "runtime") for p in sys.path):
        raise RuntimeError("Non-portable Python path")
    wire.Net(str(DLL))
    tcl = tkinter.Tcl()
    if not Path(tcl.eval("info library")).is_relative_to(root):
        raise RuntimeError("Non-portable Tcl path")
    return dict(python=sys.version.split()[0], tcl=tcl.eval("info patchlevel"),
                tk=tkinter.TkVersion, paramiko=paramiko.__version__, numpy=numpy.__version__)


def start(root, config):
    from . import blue, sites, windows

    # No implicit site name, even if an operator has a legacy SSH inventory.
    if "--trial" in sys.argv:
        raise ValueError("No benchmark runner in portable client")
    try:
        if not sites.Book().present:
            default = blue._inventory(config).get("default_server")
            if not isinstance(default, str) or not default.strip():
                raise blue.SSHConfigError("请配置 .local/ssh.json 中的 default_server。")
            blue.endpoint(default)
    except (sites.SiteError, blue.SSHConfigError):
        if "--check" in sys.argv:
            raise
        # Open the settings only. Never forward a stale task or microphone flag.
        from client.__main__ import main as client_main
        return client_main(["--gui", "--standby"], server=sites.SETUP)
    return windows.main()


def main():
    root = Path(sys.executable).resolve().parent
    config = isolate(root)
    args = sys.argv[1:]
    if "--diagnose" in args:
        if len(args) != 2 or args[0] != "--diagnose":
            return 1
        from .diagnose import portable
        return portable(root, args[1])
    if "--offline-demo" in args:
        if args != ["--offline-demo"]:
            return 1
        from client.demo import show
        return show()
    if "--bench-plan" in args:
        # This path never falls back to the interactive application.
        if len(args) != 2 or args[0] != "--bench-plan":
            return 1
        from bench.parallel import run_plan
        return run_plan(Path(args[1]), config)
    test, check = args == ["--self-test"], "--check" in args
    output = root / "runs"
    try:
        output.mkdir(exist_ok=True)
        if test:
            report = dict(ok=True, status="ready", **self_test(root))
            code = 0
        elif check:
            with redirect_stdout(io.StringIO()) as stream:
                code = start(root, config)
            message = stream.getvalue().strip()
            report = dict(ok=code == 0, status={0: "ready", 3: "busy"}.get(code, "error"))
            if message.startswith(("Loaded ", "Service busy")):
                report["message"] = message
        else:
            return start(root, config)
    except (Exception, SystemExit) as exc:
        # Never persist SSH host details, credentials or exception arguments.
        code = 1
        report = dict(ok=False, status="error", error=type(exc).__name__)
        from . import relay, sites
        if check:
            access = relay.failure_code(exc.__cause__ if isinstance(exc, SystemExit) else exc)
            if access:
                report.update(error="AccessError", access=access)
        if (not config.is_file() and not config.with_name("sites.json").is_file()
                and not (sites._folder(config.with_name("sites.json")) / "sites.json").is_file()
                and not test):
            report["error"] = "MissingConfig"
        if not (test or check):
            message = ("请在设置中添加服务。"
                       if report["error"] == "MissingConfig" else
                       "启动失败，请检查客户端是否完整解压、目录可写及服务配置。")
            ctypes.windll.user32.MessageBoxW(None, message, "Skydive", 16)
            return code
    try:
        result = output / ("self-test.json" if test else "check.json")
        result.write_text(json.dumps(report, indent=2), encoding="utf-8")
    except OSError:
        return 1
    return code


if __name__ == "__main__":
    sys.exit(main())
