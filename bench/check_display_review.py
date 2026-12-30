"""Verify the no-network display review page with the Windows calibration report."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile

from .check_practice import SIZES, frame
from .duplex.check_page import exercise
from .handbook import ROOT, display_page
from .offline_report import WINDOWS


FIXTURES = r"""
function broken(){
  const d=structuredClone(base)
  d.ok=false
  d.preferred_font=false
  d.displays.push({primary:false,screen:[1920,1200],work:[1920,1160],dpi:null})
  const c=d.cases[0]
  function fail(k,name,fields){
    const row=c.groups[k][name]
    Object.assign(row,{ok:false},fields)
    d.summary[k].failed++
    d.summary[k].issues.push(["native",name])
  }
  fail("notice","hold_timeout",{width:c.content+12})
  fail("note","long-1",{clear:false})
  fail("strip","on-4",{gap:-2})
  return d
}
function secondary(){
  const d=structuredClone(base)
  d.displays.push({primary:false,screen:[3840,2160],work:[3840,2100],dpi:144})
  const c=structuredClone(d.cases.find(x=>x.label==="reference-150"))
  c.label="display-2"
  for(const k of kinds){
    for(const item of Object.values(c.groups[k])){
      d.summary[k].checked++
      if(item.folded)d.summary[k].folded++
    }
  }
  d.cases.splice(1,0,c)
  return d
}
function negatives(){
  return [
    d=>d.schema="other",
    d=>d.tk="<img>",
    d=>d.ok=1,
    d=>d.ok=false,
    d=>d.raw="private",
    d=>d.version.source="workspace",
    d=>d.version.package="0".repeat(63),
    d=>d.version.user="name",
    d=>d.displays[0].dpi=0,
    d=>d.displays[0].primary=false,
    d=>d.displays[0].work=[1,2],
    d=>d.displays[0].window="title",
    d=>d.cases.pop(),
    d=>d.cases[0].label="native-1",
    d=>d.cases[1].requested=9,
    d=>d.cases[0].text_width=0,
    d=>d.cases[0].effective=NaN,
    d=>d.cases[1].groups.extra={},
    d=>delete d.cases[0].groups.note["long-4"],
    d=>d.cases[0].groups.note["path-2"].missing=true,
    d=>d.cases[0].groups.note["long-1"].padding=0,
    d=>d.cases[0].groups.note["long-1"].edge=-1,
    d=>d.cases[0].groups.strip["on-1"].gap=-1,
    d=>d.cases[0].groups.strip["on-2"].edge=0,
    d=>d.cases[0].groups.notice.hold_timeout.width=30000,
    d=>d.cases[0].groups.notice.hold_timeout.folded=true,
    d=>d.cases[0].groups.notice.long.height=5000,
    d=>d.cases[0].groups.notice.long.panel_height=15000,
    d=>d.cases[0].groups.notice.long.ok=false,
    d=>d.cases[0].groups.notice.long.text="body",
    d=>d.summary.notice.checked--,
    d=>d.summary.note.folded--,
    d=>d.summary.strip.issues.push(["native","off-1"]),
    d=>d.summary.strip.failed=1
  ]
}
"""


CHECK = FIXTURES + r"""
(async()=>{
  const check=(v,k)=>{if(!v)throw Error(k)}
  let views=0
  function layout(){
    check(document.documentElement.scrollWidth<=innerWidth+1,"page width")
    for(const el of document.querySelectorAll("button,.row,.badge,#scope,#summary")){
      check(el.scrollWidth<=el.clientWidth+1 && el.scrollHeight<=el.clientHeight+1,"clipped "+el.className)
    }
    views++
  }
  function choose(i){
    $("which").selectedIndex=i
    $("which").dispatchEvent(new Event("change"))
    check(index===i,"condition selection")
  }
  function tab(k){
    $("g-"+k).click()
    check(group===k && $("g-"+k).getAttribute("aria-pressed")==="true","group")
  }
  await document.fonts.ready
  check(doc===base && base.cases.length===9 && $("overall").textContent.includes("387"),"initial")
  layout()
  let rows=0
  for(const [i,c] of base.cases.entries()){
    choose(i)
    for(const k of kinds){
      tab(k)
      check($("details").children.length===samples[k].length+1,"row count")
      let prev=-Infinity
      for(const r of Array.from($("details").children).slice(1)){
        const key=r.querySelector("small").textContent
        check(samples[k].includes(key),"unknown sample")
        const v=measurements(c,k,key)
        check(v.margin>=prev,"margin ordering")
        prev=v.margin
        check(r.textContent.includes(nameOf(k,key))&&r.textContent.includes(distance(v.margin)),"lost measurement")
        rows++
      }
      layout()
      $("details").querySelector(".pick").click()
      check($("details").children.length===10 && !$("back").hidden,"compare all")
      layout()
      $("back").click()
      check($("back").hidden,"return")
    }
  }
  const file=d=>new File([JSON.stringify(d)],"personal-name.json")
  const feed=new DataTransfer()
  feed.items.add(file(broken()))
  $("file").files=feed.files
  $("file").dispatchEvent(new Event("change"))
  for(let i=0;i<40&&doc===base;i++)await new Promise(r=>setTimeout(r,15))
  check(doc!==base && !$("file").value && $("extra").textContent.includes("首选字体") &&
    $("extra").textContent.includes("DPI") && $("overall").textContent.includes("3 项需复核"),"import")
  for(const [k,label] of [["notice","提示过宽"],["note","遮挡"],["strip","按钮重叠"]]){
    tab(k)
    check($("result").textContent.includes(label)&&$("details").children[1].textContent.includes(label),"problem "+k)
    const first=$("details").children[1]
    const key=first.querySelector("small").textContent
    const reference=measurements(base.cases[0],k,key).margin
    check(first.children[2].textContent.startsWith(distance(reference)),"reference comparison")
    layout()
  }
  choose(1)
  $("jump").click()
  check(group==="notice" && index===0,"first problem")
  $("details").querySelector(".pick").click()
  $("details").children[4].querySelector(".pick").click()
  check(index===3 && !focusKey,"choose from all")
  const old=doc
  for(const batch of [[],[file(base),file(base)],[{size:2097153,text:()=>JSON.stringify(base)}],[file([])]]){
    await readFiles(batch)
    check(!$("message").hidden && doc===old,"kept valid data")
  }
  const other=secondary()
  other.version.package="1".repeat(64)
  const dt=new DataTransfer()
  dt.items.add(file(other))
  document.dispatchEvent(new DragEvent("drop",{dataTransfer:dt,bubbles:true,cancelable:true}))
  for(let i=0;i<40&&doc===old;i++)await new Promise(r=>setTimeout(r,15))
  check(doc!==old && $("message").hidden && $("extra").textContent.includes("版本") && doc.cases.length===10,"drop")
  choose(1)
  check($("which").selectedOptions[0].textContent.includes("副屏 2")&&!matching(doc,doc.cases[1]),"extra monitor")
  layout()
  let resolve
  const late=readFiles([{size:100,text:()=>new Promise(r=>resolve=r)}])
  $("reset").click()
  resolve(JSON.stringify(other))
  await late
  check(doc===base && $("extra").hidden && $("message").hidden && $("jump").hidden,"late import")
  check(!document.querySelector("main").textContent.includes("personal-name"),"file name")
  check(performance.getEntriesByType("resource").length===0,"resources")
  const rejected=negatives()
  for(const [i,mutate] of rejected.entries()){
    const d=structuredClone(base)
    mutate(d)
    let ignored=false
    try{inspect(d)}catch{ignored=true}
    check(ignored,"accepted "+i)
  }
  parent.document.title="PASS "+[innerWidth,innerHeight,views,rows,rejected.length].join(" ")
})().catch(e=>{parent.document.title="FAIL "+e.message})
"""


def page():
    root = ROOT / "docs/evidence"
    data = json.loads((root / "offline-windows-v1.json").read_bytes())
    return display_page(root, data["packages"][WINDOWS])


def verify(browser, out, path=None):
    raw = page()
    if path is not None and path.read_bytes() != raw:
        raise ValueError("unexpected review file")
    markup = raw.decode("utf8")
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        folder = Path(tmp)
        for w, h in SIZES:
            result = exercise(browser, folder, frame(markup, w, h, CHECK), w, h, media=True)
            title = re.findall("<title>(.*?)</title>", result)[:1]
            if title != [f"PASS {w} {h} 59 387 34"]:
                raise AssertionError((w, h, title))
            print(w, h, "pass", flush=True)
        for name, w, h, script in [
            ("desktop", 1440, 960, ""),
            ("small", 320, 844, ""),
            ("simulated-issue", 1050, 950, 'useReport(inspect(broken()));selectCase(0,"note")'),
            ("comparison", 800, 900, 'useReport(inspect(broken()));selectCase(0,"strip","on-4")'),
        ]:
            exercise(browser, folder, frame(markup, w, h, FIXTURES + script), w, h, out / (name + ".png"))
    data = dict(schema="display-review-v1", sha256=hashlib.sha256(raw).hexdigest(),
                sizes=SIZES, states=59, rows=387, invalid_reports=34, field_reports=0)
    with (out / "result.json").open("x", encoding="utf8", newline="\n") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--page", type=Path)
    args = parser.parse_args()
    verify(args.browser.resolve(), args.out.absolute(), args.page)
