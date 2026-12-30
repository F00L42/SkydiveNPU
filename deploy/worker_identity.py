"""Verify a service.sh PID inside its container before activation or SIGTERM."""
import argparse
import errno
import json
import os
from pathlib import Path
import re
import signal


def inspect(proc, root, component, run, pid, *, ready):
    """The ASR and model share the same run directory. Match the module too."""
    directory = proc / str(pid)
    if not (directory / "cwd").samefile(root):
        raise ValueError("Wrong working directory")
    argv = (directory / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
    module = b"server.asr" if component == "asr" else b"server.live"
    if (not re.fullmatch(rb"python(?:3(?:\.\d+)?)?", argv[0].split(b"/")[-1])
            or argv[1:6] != [b"-u", b"-m", module, b"--run", run.encode("ascii")]):
        raise ValueError("Mismatched module or profile")
    if component == "model" and b"--model" not in argv[6:]:
        raise ValueError("Model flag missing")
    if component == "targets" and b"--target-rgb" not in argv[6:]:
        raise ValueError("Target flag missing")
    if ready:
        path = root / run / ("ears.ready" if component == "asr" else "ready")
        if path.is_symlink():
            raise ValueError("Unexpected readiness link")
        data = json.loads(path.read_bytes())
        if not isinstance(data, dict) or type(data.get("pid")) is not int or data["pid"] != pid:
            raise ValueError("Readiness PID changed")


def control(root, component, profile, *, stop=False, proc=Path("/proc")):
    if component not in ("asr", "model", "targets") or profile not in ("q4", "graph"):
        raise ValueError("Unknown service")
    run = "runs/targets" if component == "targets" else "runs/" + profile
    folder = "runs/graph" if run == "runs/graph" else "runs"
    path = root / folder / (component + ".pid")
    if path.is_symlink() or not path.is_file():
        raise ValueError("Missing regular PID file")
    value = path.read_bytes().strip()
    if not re.fullmatch(rb"[1-9]\d{0,8}", value) or int(value) <= 1:
        raise ValueError("Invalid service PID")
    pid = int(value)
    fd = None
    if stop and hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
        try:
            fd = os.pidfd_open(pid)
        except OSError as error:
            if error.errno != errno.ENOSYS:
                raise
    try:
        inspect(proc, root, component, run, pid, ready=not stop)
        if not stop:
            return
        if fd is not None:
            signal.pidfd_send_signal(fd, signal.SIGTERM)
        else:
            # Older Linux kernels lack pidfd. Recheck immediately before TERM.
            if path.read_bytes().strip() != value:
                raise ValueError("PID changed")
            inspect(proc, root, component, run, pid, ready=False)
            os.kill(pid, signal.SIGTERM)
    finally:
        if fd is not None:
            os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "stop"))
    parser.add_argument("component", choices=("model", "asr", "targets"))
    parser.add_argument("profile", choices=("q4", "graph"))
    args = parser.parse_args()
    try:
        control(Path(__file__).resolve().parents[1], args.component, args.profile,
                stop=args.action == "stop")
    except (OSError, ValueError, RecursionError) as exc:
        # No command lines, embedded secrets or filesystem contents.
        print(f"Cannot {args.action} {args.component} ({type(exc).__name__}). "
              "Check service PID, module, profile and container.")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
