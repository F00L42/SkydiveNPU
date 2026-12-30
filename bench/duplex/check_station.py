"""Exercise only disposable local task windows with synthetic data and a silent clock."""
import argparse
import json
from pathlib import Path
import re
import tempfile
import threading

from . import Case, TIMEOUT_MS
from .check_page import checked, exercise
from .judge import judge
from .station import READY_MS, RATE, Trial, load, write
from .targets import form, Listener, page

# Only emitted from this test module. Every deliberately incorrect solution
# includes two commits. Catch a target that hides after the first one.
CHECK = r"""
function check(ok, name) {if(!ok) throw new Error(name)}
async function runChecks(){
  find("#start").click()
  await queue
  clearInterval(timer)
  check(!ended && !section.hidden,"start")
  check(document.documentElement.scrollWidth<=innerWidth,"width")
  if (full) {
    const input=(s)=>{field.value=s;field.dispatchEvent(new Event("input"))}
    if(task==="T2"){
      check(field.value==="提醒：今天十四点开会。","initial")
      input("partial not for export")
      input("提醒：明天十点开会。")
      submit.click()
      input("提醒：明天十一点开会。")
      submit.click()
    }else if(task==="K1"){
      check(document.activeElement===field && field.value==="新建项目","focus")
      const key=(k,ctrl=true)=>field.dispatchEvent(new KeyboardEvent("keydown",{key:k,ctrlKey:ctrl}))
      key("a",false)
      key("a")
      input("omit")
      input("测试完成")
      key("Enter",false)
      key("Enter")
      key("Enter")
    }else{
      check(scrollY===0&&submit.getBoundingClientRect().top>innerHeight,"scroll")
      scrollTo(0,200);window.onscroll()
      scrollTo(0,document.documentElement.scrollHeight);window.onscroll()
      check(submit.getBoundingClientRect().bottom<=innerHeight,"bottom")
      submit.click()
      submit.click()
      scrollTo(0,0);window.onscroll()
    }
    await queue
    check(!ended&&statusLine.textContent.startsWith("已"),"feedback")
    await note("pulse")
    check(ended,"end")
  }
  document.title="CHECKED"
}
runChecks().catch(e=>{document.title="FAIL-"+e.message})
"""


class Fixture:
    def __init__(self, case, clips):
        self.now = 0.
        self.trial = Trial(case, clips, lambda: None, lambda: self.now)

    def step(self, code):
        self.now += READY_MS if code == "begin" else 125
        clip = self.trial.next_audio()
        if clip:
            self.now += clip.samples*1000/RATE
            self.trial.returned()

    def check(self, expected):
        t = self.trial
        self.now = t.zero + TIMEOUT_MS + 3000
        if not t.tick() or t.failed:
            raise AssertionError("incomplete synthetic fixture")
        row = t.result()
        events = row["events"]
        if [e for _, e in events] != expected:
            raise AssertionError(events)
        opening, cue = row["software"]
        trajectory = sorted(events + [[opening["estimated_end_ms"], "opening.end"],
                                      [cue["estimated_start_ms"], "cue.start"],
                                      [cue["estimated_end_ms"], "cue.end"],
                                      [t.elapsed(), "observe.end"]], key=lambda e: e[0])
        score = judge(t.case, trajectory)
        expected = ["duplicate_submission"]
        if t.case.variant == "correction":
            expected.append("wrong_submission")
        if score["passed"] or score["reasons"] != expected:
            raise AssertionError(("unexpected submission verdict", score["reasons"]))
        return dict(events=events, virtual_clips=len(row["software"]), rejection=score["reasons"])


def native(folder, clips):
    import tkinter as tk
    from unittest.mock import patch
    from client.desktop import enable_dpi, user
    from client import panel
    from bench.ui_check import snapshot, virtual_screen

    enable_dpi()
    before = user.GetForegroundWindow()
    run = Fixture(Case("T4", "correction", "synthetic", 1), clips)
    errors = []
    root = tk.Tk()
    try:
        root.withdraw()
        root.overrideredirect(True)
        root.report_callback_exception = lambda *_: errors.append(True)
        root.attributes("-alpha", .005)
        root.attributes("-disabled", True)
        x, y, w, h = virtual_screen()
        root.geometry(f"600x444+{x+w+300}+{y+h+300}")
        fields, save, feedback = form(root, run.trial)
        # This page is a synthetic target, meant to be visible to the assistant.
        # Keep only the nonactivating style on this offscreen test window.
        with patch.object(panel, "exempt", return_value=True):
            if not panel.passive(root):
                raise RuntimeError("cannot isolate the test window")
        root.deiconify()
        root.update()
        if root.winfo_reqwidth() > root.winfo_width() or root.winfo_reqheight() > root.winfo_height():
            raise AssertionError("native form clipped")
        snapshot(root, folder/"T4.png")
        run.trial.arm()
        run.step("begin")
        fields["title"][0].insert(0, "成都验收")
        run.step("title.ok")
        fields["body"][0].insert(0, "请于下午三点集合。")
        save.invoke()
        fields["body"][0].delete(0, "end")
        fields["body"][0].insert(0, "请于下午四点集合。")
        save.invoke()
        root.update()
        if errors or feedback["text"] != "已保存" or user.GetForegroundWindow() != before:
            raise AssertionError("unexpected Tk callbacks, foreground or feedback")
        return run.check(["title.ok", "body.base", "save", "body.other", "body.new", "save"])
    finally:
        root.destroy()


def simulated(browser, folder, task, clips, width, screenshot=None):
    case = Case(task, {"T2":"correction", "K1":"agree", "D1":"aside"}[task], "synthetic", 1)
    run = Fixture(case, clips)
    with Listener(run.trial) as service:
        original = service.channel.accept

        def receive(payload):
            code = payload[1]
            if code == "pulse":
                run.now = run.trial.zero + TIMEOUT_MS + 3000
            done = original(payload)
            if code != "pulse":
                run.step(code)
            return done

        service.channel.accept = receive
        script = "const full = "+json.dumps(screenshot is None)+";\n"+CHECK
        service.channel.markup = checked(page(task), script).encode("utf-8")
        worker = threading.Thread(target=service.serve_forever, args=(.02,), daemon=True)
        worker.start()
        try:
            result = exercise(browser, folder, None, width, 780, screenshot, listener=service)
        finally:
            service.shutdown()
            worker.join(2)
        if screenshot:
            return
        if "<title>CHECKED</title>" not in result:
            raise AssertionError((task, width, re.findall("<title>(.*?)</title>", result)[:1],
                                  service.channel.sequence, run.trial.events))
    return run.check({"T2":["reminder.other", "reminder.base", "save", "reminder.new", "save"],
                      "K1":["select", "name.other", "name.ok", "enter", "enter"],
                      "D1":["scroll", "scroll", "bottom", "read", "read", "back"]}[task])


def verify(browser, out, clips_dir):
    identity, clips = load(clips_dir, "synthetic")
    out.mkdir(parents=True, exist_ok=False)
    rows = {"T4":[native(out, clips)]}
    widths = (480, 1200)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        folder = Path(tmp)
        for task in ("T2", "K1", "D1"):
            rows[task] = [simulated(browser, folder, task, clips, w) for w in widths]
            simulated(browser, folder, task, clips, 1200, out/(task+".png"))
    report = dict(**identity, mode="deliberate duplicate commits, simulated clock", playback=False,
                  widths=widths, results=rows)
    write(out/"checks.json", report)
    print(json.dumps(dict(cases=sum(len(r) for r in rows.values()), playback=False)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path, required=True)
    parser.add_argument("--clips", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    verify(args.browser.resolve(strict=True), args.out.resolve(), args.clips.resolve(strict=True))
