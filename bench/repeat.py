"""Real Win32, fixed RIL. Judge received button events in a separate, static window."""
import argparse
import json
import multiprocessing
import os
from pathlib import Path
import sys
import threading
import time

if __name__ == "__mp_main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from client.desktop import Desk, enable_dpi, pid, user
from client.escape import Escape
from client.session import Session, ms


def window(pipe):
    import tkinter as tk
    enable_dpi()
    root = tk.Tk()
    root.title("Skydive   /   重复动作测试     Esc 停止")
    root.resizable(False, False)
    canvas = tk.Canvas(root, width=800, height=460, bg="#203454", highlightthickness=0)
    canvas.pack()
    count = 0
    change = False

    def paint():
        canvas.delete("all")
        canvas.create_rectangle(240, 150, 560, 310, fill="#218268" if change and count % 2 else "#205bdd",
                                outline="")
        canvas.create_text(400, 230, text="测试区域", fill="white", font=("Microsoft YaHei UI", 17))

    def click(event):
        nonlocal count
        if 240 < event.x < 560 and 150 < event.y < 310:
            count += 1
            if change:
                paint()

    def poll():
        nonlocal change
        if pipe.poll():
            command = pipe.recv()
            if command == "close":
                root.destroy()
                return
            if command == "changes":
                change = True
            root.update_idletasks()
            pipe.send(count)
        root.after(10, poll)

    canvas.bind("<ButtonPress-1>", click)
    paint()
    root.update()
    root.focus_force()
    pipe.send((user.GetAncestor(root.winfo_id(), 2), os.getpid()))
    poll()
    root.mainloop()


class Local:
    """Discard wire output without opening a network connection."""
    def waiting(self):
        return False

    def send(self, *_):
        pass


def exercise(pipe, abort):
    if not pipe.poll(8):
        raise TimeoutError("test window unavailable")
    hwnd, owner = pipe.recv()
    if owner != pid(hwnd):
        raise RuntimeError("window owner changed")
    desk = Desk(hwnd)
    desk.activate()
    s = Session("local", desk)
    s.active = True
    s.link = Local()
    s.units = (1279, 735)

    def read(cmd="count"):
        pipe.send(cmd)
        if not pipe.poll(3):
            raise TimeoutError("window not responding")
        return pipe.recv()

    def act(n, name="click", fresh=True):
        if abort.is_set():
            raise InterruptedError("Esc")
        if fresh and not s._capture():
            raise RuntimeError("fixture lost focus")
        if abort.is_set():
            raise InterruptedError("Esc")
        s.on_act(n, s.n-1, True, f"«{name}!640,368»", ms())
        time.sleep(.08)
        return read()

    try:
        time.sleep(.45)
        counts = [act(1), act(1, fresh=False), act(2), act(3)]
        paused = not s.active and s.errors == 1
        # Only the harness can begin a new task after the automatic stop.
        s.say("确认下一项测试")
        s._commands()
        double = act(4, "double")
        read("changes")
        changing = [act(5), act(6), act(7)]
        released = not (s.hands.keys or s.hands.buttons)
        return dict(source="fixed_ril_win32", static=counts, stopped=paused, after_double=double,
                    changing=changing, released=released,
                    passed=(counts == [1, 1, 2, 2] and paused and double == 4
                            and changing == [5, 6, 7] and released and s.errors == 1))
    finally:
        s.hands.drop()
        desk.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    enable_dpi()
    abort = threading.Event()
    ctx = multiprocessing.get_context("spawn")
    pipe, child = ctx.Pipe()
    fixture = ctx.Process(target=window, args=(child,), daemon=True)
    with Escape(abort.set):
        fixture.start()
        child.close()
        try:
            report = exercise(pipe, abort)
        finally:
            if fixture.is_alive():
                pipe.send("close")
                fixture.join(2)
                if fixture.is_alive():
                    fixture.terminate()
            fixture.join(2)
            pipe.close()
    with args.out.open("x", encoding="utf8") as f:
        json.dump(report, f, indent=2)
    print(json.dumps(report))
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
