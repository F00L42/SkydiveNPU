"""Verify an exported local report in a clean, headless Edge profile."""
import argparse
import html
from pathlib import Path
import re
import tempfile

from .duplex.check_page import checked, exercise


CHECK = r"""
function checkReport() {
  function expect(ok, name) { if (!ok) throw new Error(name) }
  function fits(label) {
    expect(document.documentElement.scrollWidth <= innerWidth, "page-"+label)
    for (const b of document.querySelectorAll("button,img")) {
      if (b.scrollWidth > b.clientWidth+1 || b.scrollHeight > b.clientHeight+1)
        throw new Error("overflow " + label+" "+b.tagName+":"+b.textContent)
    }
  }
  const controls=(k)=>Array.from($(k).children)
  for (const item of document.querySelectorAll("details")) item.open=true
  for (const item of controls("compare")) {
    item.click()
    for (const b of controls("scale")) {
      b.click()
      expect(document.querySelectorAll("figure img").length===2, "pairs")
      expect($("screens").querySelector(".before .bad"), "baseline")
      expect($("screens").querySelector(".after .good"), "fixed")
      fits("pairs")
    }
  }
  for (const id of ["gallery","costTab","load"]) {
    for (const b of controls(id)) {
      b.click()
      expect(b.getAttribute("aria-pressed")==="true","selection "+id)
      expect(!document.querySelector("main").textContent.includes("NaN"),"number")
      expect($("caption").textContent.length>4 && $("lines").children.length>=4,"content")
      expect($("trials").querySelectorAll("tbody tr").length===6,"loads")
      if (id==="costTab" && $("alternative")) {
        const variants=new Set()
        for (const extra of controls("alternative")) {
          extra.click()
          variants.add($("lines").textContent)
          fits("detail-"+extra.textContent)
        }
        expect(variants.size===controls("alternative").length,"unchanged details "+b.textContent)
      }
      fits(id)
    }
  }
  expect(Object.keys(images).length===(R.speed?27:24),"snapshots")
  if(R.speed) {
    expect(!$("motion").hidden && controls("speedMode").length===3,"speed")
    const seen=new Set()
    for(const [i,button] of controls("speedMode").entries()){
      button.click()
      expect($("speedRows").querySelectorAll("tbody tr").length===8,"speed-cases")
      const stat=["median","p95","worst"][i]
      expect($("speedRows").textContent.includes(R.speed.balanced.drag[stat].toFixed(2)),"speed-data")
      seen.add($("speedRows").textContent)
      fits("speed-"+i)
    }
    expect(seen.size===3 && controls("gallery").length===15,"speed-comparison")
  }
  if (R.timeline) {
    const picker=$("turnRound")
    expect(!$("timeline").hidden && picker.options.length===12,"missing rounds")
    const entries=new Set()
    for (const [i,group] of R.timeline.entries()) {
      picker.selectedIndex=i
      picker.dispatchEvent(new Event("change"))
      const lanes=controls("turnLanes")
      expect(lanes.length===8,"missing client")
      lanes.forEach((button,j)=>{
        const task=group[j]
        button.click()
        const focus=$("turnFocus")
        expect(button.getAttribute("aria-pressed")==="true" &&
               button.querySelectorAll(".tick").length===4 &&
               focus.querySelectorAll("tbody tr").length===8 &&
               focus.querySelector("h3").textContent.includes((j+1)+" 号") &&
               focus.querySelector("p").textContent.includes(num(task.first_ms)) &&
               task.turns.every((t,k)=>focus.querySelectorAll("thead th")[k+1].textContent.endsWith("#"+t.seq) &&
                 focus.querySelectorAll("tbody tr")[1].children[k+1].textContent===num(t.wait_ms)),
               "unpaired timeline "+(i+1)+"/"+(j+1))
        entries.add(focus.querySelector("thead").textContent)
      })
      fits("round-"+i)
      for(const node of document.querySelectorAll("#turnFocus, .track, #turnRound")) {
        expect(node.scrollWidth<=node.clientWidth+1,"timeline clipping")
      }
    }
    expect(entries.size===96,"duplicate round")
  }
  if (R.stability) {
    expect(!$("network").hidden && controls("traffic").length===2,"network")
    if (R.stability.contention) {
      const last=$("heartRows").querySelector("tbody tr:last-child td:last-child")
      expect(!$("contention").hidden && last.textContent===num(R.stability.contention.current.rename_denied),
             "heartbeat counters")
    }
    for(const [i,b] of controls("traffic").entries()) {
      b.click()
      const mode=i?"wav":"text"
      const value=R.stability.links.scenarios["mixed-8"].peers[mode].first_action_ms.p95
      expect($("networkSplit").querySelectorAll("tbody tr").length===2 &&
             $("networkSplit").querySelector("tbody tr:last-child td:last-child").textContent===num(value) &&
             $("networkAll").querySelectorAll("tbody tr").length===3 &&
             $("cohort").textContent.includes(num(R.stability.links.scenarios["mixed-8"].max_skew_ms)) &&
             $("dropLink").querySelectorAll("tbody tr").length===3 &&
             $("stopLink").querySelectorAll("tbody tr").length===2,"network groups")
      fits("network "+i)
    }
  }
  if (R.replies) {
    expect(!$("ordering").hidden && controls("orderMode").length===3, "replies")
    for(const [i,b] of controls("orderMode").entries()) {
      b.click()
      const total=i?120:240
      expect($("orderTable").querySelectorAll("tbody tr").length===5 &&
             $("orderRollout").querySelectorAll("tbody tr").length===4 &&
             $("orderTitle").textContent.includes(total+" / "+total),"reply counts")
      fits("order "+i)
    }
  }
  expect($("safety").children.length===3 && $("speech").querySelectorAll("tbody tr").length===7,
         "safety")
  expect($("identity").children.length===3+2*Object.keys(R.packages).length,"identity")
  parent.document.title="PASS " +innerWidth
}
let error=""
window.addEventListener("error",e=>{error=e.message})
window.addEventListener("load", ()=>{
  try { checkReport(); if(error) throw new Error(error) }
  catch(e) { parent.document.title="ERROR "+innerWidth+" "+e.message }
})
"""


def frame(markup, width, height):
    escaped = html.escape(markup, quote=True)
    return (f'<!doctype html><meta charset="utf-8"><title>WAIT</title>'
            f'<body style="margin:0;overflow:hidden"><iframe width="{width}" height="{height}" '
            f'style="display:block;border:0" srcdoc="{escaped}"></iframe></body>')


def verify(browser, page, out):
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=out, prefix="local-") as temp:
        folder = Path(temp)
        for w in (320, 390, 768, 1024, 1440):
            markup = frame(checked(page, CHECK), w, 1050)
            result = exercise(browser, folder, markup, w, 1050)
            state = re.findall("<title>(.*?)</title>", result)[:1]
            if state != [f"PASS {w}"]:
                raise AssertionError(state)
            print("Verified", w)
        for w, h in ((1440, 1130), (390, 1550)):
            exercise(browser, folder, frame(page, w, h), w, h, out/f"preview-{w}.png")
        other = checked(page, 'window.onload=()=>{ $("costTab").lastChild.click();'
                        ' $("latency").scrollIntoView() }')
        exercise(browser, folder, frame(other, 1200, 1030), 1200, 1030, out/"latency.png")
        if '"timeline":' in page:
            timeline = checked(page, 'window.onload=()=>{ $("turnRound").selectedIndex=2;'
                               ' $("turnRound").dispatchEvent(new Event("change"));'
                               ' $("turnLanes").children[4].click(); $("timeline").scrollIntoView() }')
            for width, height in ((1180, 780), (320, 1480)):
                exercise(browser, folder, frame(timeline, width, height), width, height,
                         out/f"timeline-{width}.png")
        if '"stability":' in page:
            network = checked(page, 'window.onload=()=>{ $("network").querySelector("details").open=true;'
                              ' $("network").scrollIntoView() }')
            exercise(browser, folder, frame(network, 1200, 1030), 1200, 1030, out/"network.png")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--browser", required=True, type=Path)
    p.add_argument("--report", required=True, type=Path,
                   help="trusted local HTML from bench.offline_report")
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    verify(args.browser, args.report.read_text("utf-8"), args.out)
