"""Time real Tk history updates on our nonactivating offscreen test window."""
import argparse
import json
import math
from pathlib import Path
import statistics
import time
import tkinter as tk

from client.activity import Activity
from client.desktop import enable_dpi, user, virtual_screen
from client.panel import passive
from client.panel_widgets import LogView


def trial(root, length, repeat):
    view = LogView(root, lambda n: round(n*1.5), lambda: None)
    view.pack(fill="both", expand=True)
    root.update()
    feed = Activity()
    message = ("点击这里保存你的草稿。Microsoft Office 这会看到1行按键输入👩" + " 甲乙"*3)*200

    def append(n):
        feed.push("line", text=(f"{n:04d} 行，" + message)[:length], source="结果")

    for n in range(100):
        append(n)
    view.render(feed.rows)
    root.update()
    widget = view.text

    def first_visible():
        line = widget.index("@0,0").split(".")[0]
        return int(widget.get(f"{line}.0", f"{line}.end").split("\t")[-1][:4])

    for reading in (False, True):
        if reading:
            widget.yview("50.0")
        else:
            widget.yview_moveto(1)
        root.update()
        before = first_visible()
        ms = []
        visible = 0
        for step in range(repeat):
            append(100 + step + repeat*int(reading))
            start = time.perf_counter()
            view.render(feed.rows)
            root.update()
            ms.append(round((time.perf_counter() - start)*1000, 3))
            visible += int(widget.dlineinfo("end-1c") is not None)
        result = dict(length=length, reading=reading, start=before, end=first_visible(),
                      bottom_visible=visible, mean_ms=round(statistics.mean(ms), 3),
                      p95_ms=sorted(ms)[math.ceil(.95*len(ms))-1], ms=ms)
        print(json.dumps({k: v for k, v in result.items() if k != "ms"}), flush=True)
        yield result
    view.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=32, choices=range(1, 41), metavar="1..40")
    args = parser.parse_args()
    enable_dpi()
    before = user.GetForegroundWindow()
    root = tk.Tk()
    root.withdraw()
    try:
        root.tk.call("tk", "scaling", 2)
        root.overrideredirect(True)
        x, y, w, h = virtual_screen()
        root.geometry(f"590x380+{x+w+500}+{y+h+500}")
        root.attributes("-disabled", True)
        root.attributes("-alpha", .005)
        if not passive(root):
            raise RuntimeError("cannot mark test window as passive")
        root.deiconify()
        root.update()
        if root.winfo_rootx() <= x+w or root.winfo_rooty() <= y+h:
            raise RuntimeError("test window must be offscreen")
        # Each run includes the cost of following new content and reading old
        # content. The user should remain on the original row in the latter.
        results = [row for length in (12, 250, 1500, 4096)
                   for row in trial(root, length, args.repeat)]
        view_rows = [r for r in results if r["reading"]]
        report = dict(tk=root.tk.call("info", "patchlevel"), repeat=args.repeat,
                      reading_trials=len(view_rows),
                      reading_retained=sum(r["start"] == r["end"] for r in view_rows),
                      results=results)
    finally:
        root.destroy()
    report["same_foreground"] = before == user.GetForegroundWindow()
    with args.out.open("x", encoding="utf8") as file:
        json.dump(report, file, indent=2)


if __name__ == "__main__":
    main()
