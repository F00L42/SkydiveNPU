"""Exercise the actual '试一试' panel button with a real, restricted desktop window."""
import argparse
import json
import time
import tkinter as tk

from client.desktop import enable_dpi
from client.escape import Escape
from client.panel import Panel, demo_complete


def check_demo(folder):
    """Read only the trial's pass flags and operational counters."""
    if not folder or not demo_complete(folder):
        return {}
    try:
        events = (folder / "events.jsonl").read_text("utf-8").splitlines()
        opened, closed = json.loads(events[0]), json.loads(events[-1])
        target = json.loads((folder / "targets.jsonl").read_text("utf-8").splitlines()[-1])
        if (opened["kind"] != "open" or closed["kind"] != "closed"
                or opened["session"] != closed["session"]):
            return {}
        return dict(restricted=opened["restricted"], errors=closed["errors"],
                    audio_packets=closed["audio_packets"], first_hits=target["first"],
                    hits=target["hits"], typed=target["typed"], frames=closed["frames"])
    except (OSError, IndexError, KeyError, TypeError, ValueError):
        return {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default="910b3")
    parser.add_argument("--wait-standby", action="store_true",
                        help="wait for SSH readiness before pressing the button")
    parser.set_defaults(task="", mic=False, preview=False, hwnd=None, size=(1280, 736),
                        out=None, timeout=65, relay="127.0.0.1:9000", activate=False)
    args = parser.parse_args()
    enable_dpi()
    root = tk.Tk()
    panel = Panel(root, args)
    report = {"passed": False}
    start = time.monotonic()

    def finish(folder):
        if panel.session is not None or panel.demo_window is not None:
            root.after(150, finish, folder)
            return
        counters = check_demo(folder)
        report.update(counters)
        report.update(passed=bool(counters and counters["restricted"] and not counters["errors"]
                                  and not counters["audio_packets"] and not panel.failed),
                      run=folder.name if folder else None, status=panel.status["text"],
                      elapsed_s=round(time.monotonic() - start, 2),
                      button_to_result_s=round(time.monotonic() - start - report["before_button_s"], 2))
        if folder:
            (folder / "panel.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n",
                                               encoding="utf-8")
        root.after(600, panel.close)

    def start_demo():
        ready = f"{panel.zone}待命" in panel.connection["text"]
        if args.wait_standby and not ready:
            if panel.standby is not None and time.monotonic() - start < 25:
                root.after(100, start_demo)
            else:
                report.update(status="standby_failed")
                panel.close()
            return
        report.update(panel=[root.winfo_width(), root.winfo_height()],
                      standby=ready,
                      before_button_s=round(time.monotonic() - start, 3),
                      display=[root.winfo_screenwidth(), root.winfo_screenheight()])
        panel.demo.invoke()
        root.after(200, finish, panel.demo_out)

    with Escape(panel.stop):
        root.after(700, start_demo)
        root.after(95000, panel.close)
        root.mainloop()
    print(json.dumps(report, ensure_ascii=False))
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
