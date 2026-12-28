"""Compare real VK and KEYEVENTF_SCANCODE on the same disposable fixtures.

Fixed RIL only. No NPU connection, microphone, or benchmark score.
"""
import argparse
import json
import os
from pathlib import Path
import threading
import time
from unittest.mock import patch

from client.desktop import Hands, user
from client.escape import Escape
from client.reference import Reader
from .windows import BY_ID
from .windows.judge import check
from .windows.runner import TrialDesk, environment, fixture, title


def run_case(folder, env, mode, name, program, abort):
    nonce = os.urandom(5).hex()
    path = folder.resolve() / (name + "-" + nonce)
    case = BY_ID[name]
    with fixture(case, path, nonce, "0000", env) as windows:
        desk = TrialDesk(windows, env["frame"])
        with patch.dict(os.environ, SKYDIVE_SCAN_ONLY=str(mode)):
            hands = Hands(desk, abort)
        try:
            for i, step in enumerate(Reader().feed(program)):
                view = desk.current()
                if len(windows) == 2 and view.foreground != windows[i - 1]:
                    return False
                hands.perform(step, view, (1279, 735))
                if abort.wait(.18):
                    raise InterruptedError("Esc")
                if len(windows) == 2:
                    deadline = time.monotonic() + 2
                    while user.GetForegroundWindow() != windows[i]:
                        if abort.wait(.025) or time.monotonic() > deadline:
                            return False
                    if abort.wait(.35):
                        raise InterruptedError("Esc")
            if len(windows) == 2:
                # This is a key compatibility test. Do not supply a value
                # or count this round trip as solving a model task.
                return user.GetForegroundWindow() == windows[-1] and not (hands.keys or hands.buttons)
            end = time.monotonic() + 1
            while not check(case, path, nonce, title(windows[0])):
                if abort.wait(.025) or time.monotonic() > end:
                    return False
            return not (hands.keys or hands.buttons)
        finally:
            hands.drop()
            desk.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    env = environment()
    cases = {"K1": '«key!ctrl,a»«type!"测试完成"»«key!ctrl,enter»',
             "K2": '«key!tab»«type!"收到"»«key!enter»',
             "K3": '«key!alt,tab»«key!alt,tab»',
             "K4": '«key!alt,tab»«key!alt,tab»'}
    report = {}
    abort = threading.Event()
    with Escape(abort.set):
        for mode, key in enumerate(("vk_with_scan", "scan_only")):
            report[key] = {}
            for name, program in cases.items():
                if abort.is_set():
                    return 1
                name_in_report = name + "_switch_only" if name in ("K3", "K4") else name
                report[key][name_in_report] = run_case(args.out, env, mode, name, program, abort)
    print(json.dumps(report))
    (args.out / "summary.json").write_text(json.dumps(report, indent=2), "utf8")
    return int(not all(all(row.values()) for row in report.values()))


if __name__ == "__main__":
    raise SystemExit(main())
