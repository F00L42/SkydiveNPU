"""Spawn a restricted test window and drive a real Windows session."""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time


def wait_for(path, child, timeout=12):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        if path.exists() and path.stat().st_size:
            return path.read_text("utf-8")
        if child.poll() is not None:
            break
        time.sleep(.05)
    raise RuntimeError(f"not ready: {path.name}")


def trial(relay=None, count=30, task=None, mic=False, size="1280x736"):
    from client.panel import demo_owner, user
    from ctypes import wintypes

    folder = Path("runs") / time.strftime("trial-%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    print("Trial", folder, flush=True)
    env = os.environ.copy()
    env.setdefault("LIVENET_LIB", str(Path("upstream/FlashCUA/live/net/target/release/livenet.dll").resolve()))
    server = window = hwnd = None
    cmd = [sys.executable, "-m"]
    try:
        if relay is None:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            env["LIVE_KEY"] = secrets.token_hex(32)
            relay = f"127.0.0.1:{port}"
            server = subprocess.Popen(cmd + ["server.live", "--run", str(folder / "server"),
                                      "--port", str(port), "--target-rgb", "ff5064", "--count", str(count)], env=env)
            wait_for(folder / "server/ready", server)
        window = subprocess.Popen(cmd + ["bench.targets", "--out", str(folder), "--count", str(count)],
                                  env={k: v for k, v in env.items() if k != "LIVE_KEY"})
        hwnd = int(wait_for(folder / "hwnd", window))
        if not hwnd or not demo_owner(hwnd, window.pid):
            raise RuntimeError("test window does not belong to this run")
        job = task or "逐个点击红色圆点，直到全部命中。然后在输入框里输入蓝区联调成功。"
        result = subprocess.run(cmd + ["client", "--relay", relay, "--hwnd", str(hwnd), "--activate", "--size", size,
                                "--out", str(folder / "client"), "--timeout", "120", "--task", job]
                                + (["--mic"] if mic else []), env=env, timeout=155)
        time.sleep(.35)
        last = json.loads((folder / "targets.jsonl").read_text("utf-8").splitlines()[-1])
        print(last, flush=True)
        if result.returncode or last["kind"] != "complete" or last["first"] != count:
            return 1
        return 0
    finally:
        if window and window.poll() is None and hwnd and demo_owner(hwnd, window.pid):
            user.PostMessageW(wintypes.HWND(hwnd), 0x10, 0, 0)
            try:
                window.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        for child in (window, server):
            if child is not None and child.poll() is None:
                child.terminate()
                child.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--relay")
    parser.add_argument("--task")
    parser.add_argument("--mic", action="store_true")
    parser.add_argument("--size", default="1280x736")
    sys.exit(trial(**vars(parser.parse_args())))
