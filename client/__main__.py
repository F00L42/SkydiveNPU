"""Run with python -m client --relay HOST:PORT --task "..." or --gui."""
import argparse
import os
import sys
from pathlib import Path

from .desktop import Desk, enable_dpi
from .escape import Escape
from .session import Session


def size(value):
    try:
        w, h = map(int, value.lower().split("x"))
        if min(w, h) < 32 or max(w, h) > 4096 or w % 32 or h % 32:
            raise ValueError
        return w, h
    except ValueError:
        raise argparse.ArgumentTypeError("size must be WxH, each a multiple of 32 up to 4096")


def console(event, **fields):
    if sys.stdout is None:  # pythonw.exe has no attached console.
        return
    if event in {"connecting", "queued", "model_queue", "ready", "sent", "stopped", "paused", "closed",
                 "error", "reject", "guarded", "release_error", "mic", "mic_error", "asr_error",
                 "stuck", "server_error", "step"}:
        print(event, *fields.values(), flush=True)
    if event in {"words", "heard", "result"} and sys.stdout.isatty():
        print(event, fields["text"], flush=True)


def main(argv=None, server=None):
    parser = argparse.ArgumentParser(description="Skydive NPU · Windows FlashCUA")
    parser.add_argument("--relay", default=os.getenv("LIVE_RELAY", "127.0.0.1:9000"))
    parser.add_argument("--task", default="", help="one natural-language instruction")
    parser.add_argument("--hwnd", type=lambda x: int(x, 0), help="restrict to a visible window and owned dialogs")
    parser.add_argument("--activate", action="store_true", help="attempt to foreground --hwnd once")
    parser.add_argument("--size", type=size, default=(1280, 736))
    parser.add_argument("--timeout", type=float, help="seconds after handshake, 0 = unlimited")
    parser.add_argument("--mic", action="store_true", help="listen continuously to the default microphone")
    parser.add_argument("--out", type=Path, help="folder for sanitized events.jsonl")
    parser.add_argument("--gui", action="store_true", help="interactive control panel")
    parser.add_argument("--standby", action="store_true",
                        help="show the panel without starting audio or desktop sharing")
    parser.add_argument("--preview", action="store_true", dest="gui", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    args.server = server
    if args.activate and not args.hwnd:
        parser.error("--activate requires --hwnd")
    if args.standby and (args.mic or args.task):
        parser.error("--standby cannot be combined with --mic or --task")
    enable_dpi()
    if args.gui or not (args.task or args.mic):
        from .panel import show
        if not args.task and not args.standby:
            args.mic = True
        return show(args)
    if not server and not os.environ.get("LIVE_KEY", "").strip():
        parser.error("Set LIVE_KEY in the environment before connecting")
    desk = Desk(args.hwnd, args.size)
    if args.activate:
        desk.activate()
    session = Session(args.relay, desk, task=args.task, mic=args.mic, once=True,
                      timeout=args.timeout if args.timeout is not None else 300,
                      out=args.out, notify=console)
    if sys.stdout is not None:
        print("Physical Esc stops input globally. Metrics:", session.out, flush=True)
    try:
        with Escape(session.stop, wake=session.input_changed):
            status = run_session(session, server)
    except Exception as error:
        # Connection errors may include details from local SSH configuration.
        console("error", code=type(error).__name__)
        return 1
    return 0 if status in {"done", "answer"} else 1


def run_session(session, server, standby=None):
    if session.over.is_set() or session.cancel.is_set():
        if standby is not None:
            standby.close()
        session.notify("closed", status="stopped")
        return "stopped"
    if not server:
        return session.run()
    from deploy.windows import Standby
    standby = standby or Standby(server)
    if not standby.wait_for(session):
        session.notify("closed", status="stopped")
        return "stopped"
    with standby as (relay, key, status):
        if session.over.is_set() or session.cancel.is_set():
            session.notify("closed", status="stopped")
            return "stopped"
        session.relay = relay
        if status and status.get("admission") == "request-fifo-v1":
            session.expected_admission = "request-fifo-v1"
            # Only a local TLS worker can supply this signal. Remote JSON
            # cannot carry a threading.Event or install a bridge callback.
            from deploy.relay import DesktopStatus
            if isinstance(status, DesktopStatus):
                session.gateway_status = status
        prior = os.environ.get("LIVE_KEY")
        try:
            os.environ["LIVE_KEY"] = key
            return session.run()
        finally:
            if prior is None:
                os.environ.pop("LIVE_KEY", None)
            else:
                os.environ["LIVE_KEY"] = prior


if __name__ == "__main__":
    sys.exit(main())
