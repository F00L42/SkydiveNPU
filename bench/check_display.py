"""Developer checks for an unmodified local Display bundle on Windows.

Only use the matching build from bench.display_pack. The EXE runs on a
private non-input desktop or with --out. Presentation checks use independent
withdrawn or passive offscreen windows and synthetic display dimensions.
"""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tkinter as tk
from tkinter import font
from unittest.mock import patch

from client import panel
from client.desktop import enable_dpi, user, virtual_screen
from . import demo_check, display_probe as probe, display_view as view
from .display_pack import require
from .ui_check import snapshot


def alignment(win, ui, xy, work):
    win.update()
    require((win.winfo_rootx(), win.winfo_rooty()) == xy and win.winfo_width() <= work[0]
            and win.winfo_height() <= work[1], "Window moved outside test area")
    require(ui.page.winfo_height() > ui.px(64), "No room left for the report")
    for item in (*ui.labels, ui.info, ui.save_button):
        require(item.winfo_ismapped() and item.winfo_reqwidth() <= item.winfo_width()
                and item.winfo_reqheight() <= item.winfo_height(), "Clipped heading or control")
    selector = ui.choice
    face = font.Font(root=win, font=selector["font"])
    require(max(map(face.measure, selector["values"])) + 20 <= selector.winfo_width(),
            "Clipped display labels")
    require(ui.page.cget("state") == "disabled"
            and user.GetForegroundWindow() != user.GetAncestor(win.winfo_id(), 2), "Unexpected focus or input")


def one(data, scale, work, out, pictures):
    win = tk.Tk()
    win.withdraw()
    try:
        left, top, width, height = virtual_screen()
        x, y = left+width+250, top+height+300
        win.tk.call("tk", "scaling", scale*96/7200)
        win.overrideredirect(True)
        win.attributes("-alpha", .005)
        win.attributes("-disabled", True)
        win.geometry(f"+{x}+{y}")
        sample = deepcopy(data)
        sample["displays"][0].update(screen=list(work), work=list(work))
        ui = view.Review(win, sample, probe.write)
        win.geometry(f"+{x}+{y}")
        with patch.object(panel, "exempt", return_value=True):
            require(panel.passive(win), "Could not make test window passive")
        win.deiconify()
        alignment(win, ui, (x, y), work)
        if pictures and (scale, work[0]) in ((100, 3840), (150, 3840), (300, 640)):
            snapshot(win, out/f"synthetic-{scale}-{work[0]}.png")
        win.geometry(f"{ui.px(450)}x{ui.px(330)}+{x}+{y}")
        alignment(win, ui, (x, y), work)
        for index in range(len(data["cases"])):
            ui.choice.current(index)
            ui.choice.event_generate("<<ComboboxSelected>>")
            win.update()
            require("16 / 16" in ui.page.get("1.0", "end") and ui.page.yview()[0] < .01, "Missing case")
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            output = Path(tmp)/"sample.json"
            with patch.object(view.filedialog, "asksaveasfilename", return_value=str(output)), \
                    patch.object(view.messagebox, "showerror") as error, \
                    patch.object(view.messagebox, "showwarning") as warning:
                ui.save_button.invoke()
                require(not warning.called and json.loads(output.read_bytes()) == sample, "Wrong export")
                ui.save_button.invoke()
                require(not error.called and warning.call_count == 1, "Missing overwrite refusal")
        alignment(win, ui, (x, y), work)
        sample["displays"][0]["dpi"] = None
        sample["preferred_font"] = sample["ok"] = False
        sample["cases"][0]["groups"]["strip"]["on-2"]["ok"] = False
        sample["summary"] = probe.summarize(sample["cases"])
        ui.choice.current(0)
        ui.refresh()
        alignment(win, ui, (x, y), work)
        text = ui.page.get("1.0", "end")
        require(all(s in text for s in ("DPI 未能读取", "11 / 12", "on-2", "没有找到 Microsoft")),
                "Negative controls missing")
        ui.page.yview_moveto(1)
        win.update()
        require(ui.page.yview()[1] > .99, "Bottom of report inaccessible")
    finally:
        win.destroy()


def check(folder, out, pictures):
    exe = folder / "Skydive-Display.exe"
    require(exe.is_file() and not exe.is_symlink(), "Expected an extracted display tool")
    source = folder/"runtime/app/bench"
    for name in ("display_probe.py", "display_view.py"):
        require((source/name).read_bytes() == Path(__file__).with_name(name).read_bytes(), "Mismatched checker")
    out.mkdir(parents=True, exist_ok=False)
    enable_dpi()
    before = user.GetForegroundWindow()
    dest = out/"display.json"
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        profile = Path(tmp)/"empty"
        with patch.dict(os.environ, LOCALAPPDATA=str(profile), APPDATA=str(profile)):
            proc = subprocess.run([exe, "--out", dest], cwd=out, capture_output=True, timeout=60)
            require(proc.returncode == 0, "Headless check failed")
            result = demo_check.smoke(exe)
        require(not profile.exists(), "Unexpected profile write")
    data = json.loads(dest.read_bytes())
    require(data["schema"] == probe.SCHEMA and data["ok"] and data["summary"] == probe.summarize(data["cases"]),
            "Bad local result")
    count = 0
    for scale in probe.SCALES:
        for area in ((3840, 2100), (1366, 728), (640, 480)):
            one(data, scale, area, out, pictures)
            count += 1
    print(json.dumps(dict(launch=result, conditions=count, selections=len(data["cases"])*count,
                          same_foreground=user.GetForegroundWindow() == before)))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dir", type=Path, required=True, help="the freshly unpacked Display directory")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--pictures", action="store_true", help="save three synthetic test window examples")
    a = p.parse_args()
    check(a.dir.resolve(), a.out.absolute(), a.pictures)
