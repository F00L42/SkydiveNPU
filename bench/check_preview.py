"""Validate the stand-alone preview without an input desktop or site profile."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from unittest.mock import patch
import zipfile

from . import demo_check, preview_pack as kit
from .check_display_review import FIXTURES
from .check_practice import SIZES, frame
from .duplex.check_page import exercise


CHECK = r"""
(async()=>{
  const check=(ok,label)=>{if(!ok)throw Error(label)}
  const btn=(code)=>document.querySelector('[data-code="'+code+'"]')
  const press=(key)=>byId(key).click()
  const select=(key,k)=>{
    const el=byId(key)
    el.value=k
    el.dispatchEvent(new Event("change"))
  }
  const file=(content)=>new File([JSON.stringify(content)],"test.json")
  let states=0
  const layout=()=>{
    check(document.documentElement.scrollWidth<=innerWidth+1,"page overflow")
    for(const el of document.querySelectorAll("button,.row,#criteria,#method,.line,.task,.brand,label,.legend")){
      if(!el.getClientRects().length)continue
      const box=el.getBoundingClientRect()
      check(box.left>=-1&&box.right<=innerWidth+1,"edge "+el.id)
      check(el.scrollWidth<=el.clientWidth+1&&el.scrollHeight<=el.clientHeight+1,"clip "+(el.id||el.className||el.tagName))
    }
    states++
  }
  parent.document.title="LAYOUT"
  await document.fonts.ready
  check(plan.length===10&&totals(record).pending===10&&active===0,"initial")
  layout()
  parent.document.title="INPUT"
  const selection=new DataTransfer()
  selection.items.add(file(secondary()))
  byId("file").files=selection.files
  byId("file").dispatchEvent(new Event("change"))
  for(let i=0;i<40&&!record.probe;i++)await new Promise(r=>setTimeout(r,15))
  check(!byId("file").value,"reset input")
  check(screens.length===2&&record.probe.checked===43&&totals(record).pending===10,"multi-monitor")
  layout()
  byId("displays").children[1].click()
  check(record.probe.index===2&&record.settings.where==="secondary"&&byId("scale").disabled,"screen switch")
  select("where","left")
  select("ime","ms")
  const textSize=byId("text")
  textSize.value=125;textSize.dispatchEvent(new Event("input"))
  check(record.settings.text===125,"accessibility")
  byId("results").open=true
  for(const [i,t] of plan.entries()){
    if(innerWidth<=760)select("selectStep",String(i))
    else byId("steps").children[i].click()
    check(active===i&&byId("title").textContent===t.name,"step")
    parent.document.title="PHOTO "+i
    if(!byId("photo").naturalWidth)await byId("photo").decode()
    check(byId("photo").naturalWidth>0,"demo example")
    press("zoom")
    check(byId("imageView").open&&byId("large").src===photos[t.pic],"photo")
    press("close")
    for(const code of Object.keys(outcomes)){
      btn(code).click()
      check(record.rows[i].code===code&&btn(code).getAttribute("aria-pressed")==="true","choice")
      if(issue(record.rows[i])){
        select("side","right");select("when","move")
      }
      check(encode().includes('"offline-demo"'),"export shape")
      layout()
    }
    if(i!==2)btn("pass").click()
  }
  press("next")
  check(totals(record).pass===9&&totals(record).errors===1&&byId("results").open,"totals")
  check(record.rows[0].side==="unknown"&&record.rows[2].when==="move","discard stale detail")
  const exportText=encode()
  let written=null,filename=null
  const old=HTMLAnchorElement.prototype.click,makeUrl=URL.createObjectURL
  URL.createObjectURL=b=>{written=b;return "blob:null/demo"}
  HTMLAnchorElement.prototype.click=function(){filename=this.download}
  parent.document.title="SAVE"
  press("save")
  check(written&&await written.text()===exportText&&filename==="Skydive-layout-screen-2.json","download")
  URL.createObjectURL=makeUrl
  HTMLAnchorElement.prototype.click=old
  byId("displays").firstElementChild.click()
  check(byId("confirm").open,"confirm change")
  layout()
  press("cancel")
  check(encode()===exportText,"retain after cancel")
  byId("displays").firstElementChild.click()
  press("accept")
  check(totals(record).pending===10&&record.probe.index===1,"separate screens")
  parent.document.title="RESTORE"
  await load([file(JSON.parse(exportText))])
  check(byId("confirm").open,"confirm import")
  press("accept")
  check(active===2&&encode()===exportText&&record.settings.where==="left","restore")
  layout()
  byId("displays").lastElementChild.click()
  select("where","left")
  await load([file(secondary())])
  check(byId("confirm").open&&byId("accept").disabled,"confirm matching screen first")
  layout()
  select("linkScreen","1")
  press("accept")
  check(!byId("confirm").open&&encode()===exportText&&byId("brief").textContent.includes("副屏在左")&&
    byId("brief").textContent.includes("其他异常 · 右边 · 仅移动屏幕时"),"associate secondary without loss")
  layout()
  const raw=JSON.parse(exportText)
  for(const key of ["raw","window","note"]){
    await load([file({...raw,[key]:"<img onerror>"})])
    check(!byId("confirm").open&&encode()===exportText&&!byId("notice").hidden,"reject extra")
  }
  for(const files of [[file(base),file(base)],[new File(["{"],"bad")],[{size:2097153}]]){
    await load(files)
    check(encode()===exportText&&!byId("confirm").open,"invalid file")
  }
  const wrong=structuredClone(base)
  wrong.version.package="0".repeat(64)
  await load([file(wrong)])
  check(encode()===exportText&&!byId("confirm").open,"wrong client")
  let resume
  const late=load([{size:2,text:()=>new Promise(done=>resume=done)}])
  press("reset");press("accept")
  resume(exportText);await late
  check(clean()&&!record.probe&&totals(record).pending===10,"late read after reset")
  parent.document.title="DROP"
  const dropped=new DataTransfer()
  dropped.items.add(file(broken()))
  document.dispatchEvent(new DragEvent("drop",{dataTransfer:dropped,bubbles:true,cancelable:true}))
  for(let i=0;i<40&&!record.probe;i++)await new Promise(r=>setTimeout(r,15))
  check(record.probe.failed===3&&record.probe.hold_timeout===false&&totals(record).errors===0,"independent")
  layout()
  byId("displays").children[1].click()
  check(record.probe.checked===0&&record.probe.failed===null,"unmeasured DPI")
  layout()
  byId("displays").lastElementChild.click()
  check(!record.probe&&!byId("w").disabled,"unlink")
  const w=byId("w")
  w.value=23;w.dispatchEvent(new Event("input"))
  check(!settingsValid(),"range")
  w.value=2560;w.dispatchEvent(new Event("input"))
  check(settingsValid()&&record.settings.w===2560,"manual")
  check(performance.getEntriesByType("resource").length===0,"network")
  parent.document.title="PASS "+states
})().catch(e=>{parent.document.title="FAIL "+e.message})
"""


def check_browser(browser, page, out):
    reference = (kit.ROOT / "docs/evidence/windows-display-v1.json").read_text("utf8")
    prelude = "const base=" + reference + "\n" + FIXTURES
    total = 0
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        folder = Path(tmp)
        for w, h in SIZES:
            source = frame(page, w, h, prelude+CHECK)
            markup = exercise(browser, folder, source, w, h, media=True)
            result = re.findall(r"<title>(.*?)</title>", markup)[:1]
            if result != ["PASS 78"]:
                raise AssertionError((w, h, result))
            total += 78
            print(w, h, "pass", flush=True)
        for target, w, h, task in (
                ("first", 1440, 960, ""),
                ("phone", 320, 890, ""),
                ("sample", 1280, 960,
                 'jump(6,false); change("outside");byId("side").value="right";byId("when").value="move"')):
            exercise(browser, folder, frame(page, w, h, task), w, h, out/(target+".png"), media=True)
    return dict(sizes=SIZES, states=total, page=kit.sha(page.encode()))


def verify(field, source, browser, out):
    out.mkdir(parents=True, exist_ok=False)
    files = kit.assemble(field)
    kit.review_names(files)
    report = dict(schema="preview-check-v1", field=kit.FIELD_SHA, archive=kit.sha(source.read_bytes()),
                  files=len(files), physical_input=False, user_screens=False, site=False)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        dest = Path(tmp).resolve() / "预览 (无站点)"
        with zipfile.ZipFile(source) as z:
            kit.require(z.namelist() == [kit.HOME+n for n in sorted(files)], "unexpected archive")
            for n, data in files.items():
                kit.require(z.read(kit.HOME+n) == data, "modified input")
            z.extractall(dest)
        home = dest / "Preview"
        profile = dest / "empty"
        env = dict(LOCALAPPDATA=str(profile), APPDATA=str(profile), SKYDIVE_SERVER="disabled",
                   SKYDIVE_CONFIG=str(profile / "wrong"), LIVE_KEY="synthetic", LIVENET="noSuchPath")
        with patch.dict(os.environ, env):
            def command(name, *args):
                result = subprocess.run([home / name, *args], cwd=dest, capture_output=True, timeout=60)
                return result.returncode

            for flag in ("--check", "--mic", "--self-test", "--offline-demo", "--bench-plan", "--diagnose"):
                kit.require(command(kit.DEMO, flag) == 1, "unexpected flag accepted")
            report["flags_rejected"] = 6
            for key, name in (("demo", kit.DEMO), ("probe", kit.PROBE)):
                row = demo_check.smoke(home / name)
                kit.require(row["same_foreground"], "foreground changed during smoke test")
                report[key] = row
            result = dest / "本机检查.json"
            kit.require(command(kit.PROBE, "--out", result) == 0, "display check failed")
            raw = result.read_bytes()
            screen = json.loads(raw)
            info = json.loads(files[kit.APP+"bench/preview.json"])
            kit.require(screen["version"] == info["client"] and screen["ok"], "display mismatch")
            report["display"] = {k: v["checked"] for k, v in screen["summary"].items()}
            kit.require(command(kit.PROBE, "--out", result) == 1 and result.read_bytes() == raw,
                        "display output changed")
            tool = Path(__file__).with_name("preview_widgets.py")
            run = subprocess.run([sys.executable, "-I", "-B", "-S", tool, home], cwd=dest,
                                 stdout=subprocess.PIPE, timeout=240, check=True)
            report["walkthrough"] = json.loads(run.stdout)
            kit.require(report["walkthrough"]["cases"] == 24, "incomplete demo walkthrough")
            kit.require(not profile.exists(), "unexpected persistent state")
        after = {p.relative_to(home).as_posix() for p in home.rglob("*") if p.is_file()}
        kit.require(after == files.keys() and all((home / n).read_bytes() == b for n, b in files.items()),
                    "unexpected files after review")
        report["no_profile_or_changes"] = True
        print(json.dumps(report["walkthrough"]), flush=True)
    report["browser"] = check_browser(browser, files[kit.CARD].decode("utf8"), out)
    with (out / "result.json").open("x", encoding="utf8", newline="\n") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("field", "preview", "browser", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    verify(args.field.resolve(), args.preview.resolve(), args.browser.resolve(), args.out.absolute())
