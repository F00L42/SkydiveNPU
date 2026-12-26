"""Deterministic click-to-type trial. Logs only event timing, positions and pass bits."""
import argparse
import json
import math
from pathlib import Path
import random
from time import perf_counter

EXPECTED = "蓝区联调成功"
COLOR = "#ff5064"


def layout(w, h, seed=20261226, count=30):
    rng = random.Random(seed)
    r = max(18, min(w, h) // 20)
    coords = []
    for _ in range(count):
        while True:
            xy = rng.randint(2*r, w-2*r), rng.randint(82+2*r, h-2*r)
            if not coords or math.dist(coords[-1], xy) > 3*r:
                coords.append(xy)
                break
    return coords, r


def main():
    import tkinter as tk
    from client.desktop import enable_dpi, user

    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--seed", type=int, default=20261226)
    ap.add_argument("--count", type=int, default=30, choices=range(1, 501))
    ap.add_argument("--close-after", type=int, default=0, help="ms after success")
    ap.add_argument("--blind-entry", action="store_true", help="hide expected text during AUDIO evaluation")
    ap.add_argument("--demo-site", choices=("蓝区", "黄区", "远端"), help="site name in panel demos")
    args = ap.parse_args()
    expected = f"{args.demo_site}联调成功" if args.demo_site else EXPECTED
    args.out.mkdir(parents=True, exist_ok=True)
    enable_dpi()
    win = tk.Tk()
    win.title("Skydive  /  桌面点击与中文输入")
    w = min(1080, win.winfo_screenwidth()-100, round((win.winfo_screenheight()-155)*1280/736))
    h = round(w*736/1280)
    if w < 540:
        raise SystemExit("Screen too small")
    win.geometry(f"{w}x{h}+{(win.winfo_screenwidth()-w)//2}+{(win.winfo_screenheight()-h)//2-20}")
    win.resizable(False, False)
    c = tk.Canvas(win, width=w, height=h, highlightthickness=0, bg="#f3f6fb")
    c.pack()
    targets, radius = layout(w, h, args.seed, args.count)
    log = (args.out / "targets.jsonl").open("w", encoding="utf-8", buffering=1)
    def record(kind, **data):
        log.write(json.dumps(dict(kind=kind, at=round(perf_counter()*1000, 3), **data))+"\n")

    index = misses = first = 0
    typed = False
    latencies = []
    title = ("Microsoft YaHei UI", -19, "bold")
    mono = ("Consolas", -20, "bold")
    start = perf_counter()
    text = tk.StringVar()
    def entry_changed(*_):
        nonlocal typed
        if not typed and text.get() == expected:
            typed = True
            c.create_text(w/2, h*.76, text="全部命中   ·   中文输入正确", fill="#06795f", font=title)
            record("complete", hits=index, first=first, typed=True,
                   mean_ms=round(sum(latencies)/len(latencies), 2),
                   p95_ms=sorted(latencies)[math.ceil(.95*len(latencies))-1])
            if args.close_after:
                win.after(args.close_after, win.destroy)

    def paint():
        nonlocal start
        c.delete("all")
        c.create_rectangle(0, 0, w, 76, fill="#102441", outline="")
        c.create_text(25, 37, anchor="w", text="SKYDIVE    /    连续点击", font=title, fill="#fff")
        c.create_text(w-26, 37, anchor="e", text=f"{index:02} / {len(targets):02}", font=mono, fill="#94f1d7")
        c.create_rectangle(0, 73, w*index/len(targets), 77, fill="#12b78d", outline="")
        if index < len(targets):
            x, y = targets[index]
            for r, color in ((radius+6, "#ffe0e4"), (radius, COLOR)):
                c.create_oval(x-r, y-r, x+r, y+r, fill=color, outline="")
            win.update_idletasks()
            start = perf_counter()
            record("paint", target=index+1, x=x, y=y, radius=radius)
        else:
            c.create_text(w/2, h*.42, font=title, fill="#102441",
                          text="备注" if args.blind_entry else f"请在下方输入「{expected}」")
            entry = tk.Entry(win, textvariable=text, font=title, bd=0, justify="center",
                             highlightthickness=2, highlightcolor="#2961e3")
            c.create_window(w/2, h*.57, window=entry, width=w*.56, height=52)
            text.trace_add("write", entry_changed)
            entry.focus_set()
            win.update_idletasks()
            record("entry")

    def click(event):
        nonlocal index, first, misses
        if index == len(targets):
            return
        hit = math.dist((event.x, event.y), targets[index]) <= radius
        dt = round((perf_counter() - start)*1000, 2)
        record("click", target=index+1, x=event.x, y=event.y, first=not misses, hit=hit, ms=dt)
        if not hit:
            misses += 1
            return
        first += int(not misses)
        index += 1
        misses = 0
        latencies.append(dt)
        paint()

    c.bind("<Button-1>", click)
    win.bind("<Escape>", lambda _: win.destroy())
    # We own this disposable target. Ask Windows for foreground once before
    # announcing its handle. Never steal focus back after the trial starts.
    win.attributes("-topmost", True)
    win.update()
    win.lift()
    win.focus_force()
    hwnd = user.GetAncestor(win.winfo_id(), 2)
    user.SetForegroundWindow(hwnd)
    win.update()
    win.attributes("-topmost", False)
    win.update()
    record("start", seed=args.seed, width=w, height=h, dpi=user.GetDpiForWindow(hwnd))
    paint()
    (args.out / "hwnd").write_text(str(hwnd), encoding="ascii")
    win.mainloop()
    log.close()


if __name__ == "__main__":
    main()
