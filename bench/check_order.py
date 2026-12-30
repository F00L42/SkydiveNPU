"""Exercise the stand-alone long-queue review with data from the selected run."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile

from .check_practice import SIZES, frame
from .duplex.check_page import exercise
from .soak_order import render

CHECK = r"""
(async()=>{
  const check=(ok,name)=>{if(!ok)throw Error(name)}
  await document.fonts.ready
  let states=0
  function layout(){
    check(document.documentElement.scrollWidth<=innerWidth+1,"page width")
    for(const box of document.querySelectorAll("button,select,b,.facts>div,#detail,small,.badge,td,th,.note,summary")){
      if(!box.getClientRects().length)continue
      check(box.scrollWidth<=box.clientWidth+1&&box.scrollHeight<=box.clientHeight+1,"clip "+box.tagName+" "+box.textContent.slice(0,22))
    }
    states++
  }
  for(let p=0;p<4;p++){
    phases[p].click()
    for(let v=0;v<2;v++){
      visits[v].click()
      check(phase===p && visit===v && $("body").rows.length===8,"selection")
      const cells=Array.from(document.querySelectorAll(".cell"))
      const values=data.slots[p].flatMap(row=>row.map(task=>task[v][1]))
      check(cells.length===1080&&values.length===1080,"denominator")
      check(cells.every((cell,i)=>cell.title.includes(exact(values[i]))),"cells")
      $("peak").click()
      check(values[desk*135+index]===Math.max(...values),"peak")
      check($("detail").querySelector(".chosen b").textContent===exact(Math.max(...values)),"readout")
      layout()
      $("turn").value=135;$("turn").dispatchEvent(new Event("input"))
      check(index===134&&$("next").disabled&&!$("prev").disabled,"last")
      const last=document.querySelector(".cell.selected").getBoundingClientRect()
      check(last.right<=$("rows").getBoundingClientRect().right+1,"last visible")
      $("prev").click();check(index===133,"previous")
      $("next").click();check(index===134,"next")
      layout()
      $("desk").value=7;$("desk").dispatchEvent(new Event("change"))
      check(desk===7&&$("detail").textContent.includes("桌面 8"),"desk")
      $("turn").value=1;$("turn").dispatchEvent(new Event("input"))
      check(index===0&&$("prev").disabled&&$("detail").textContent.includes("第 "+(p+1)+" 轮"),"first")
      const first=document.querySelector(".cell.selected").getBoundingClientRect()
      check(first.left>=$("rows").getBoundingClientRect().left+87,"first visible")
      cells[3*135+117].click()
      check(desk===3&&index===117&&$("detail").textContent.includes("第 "+(4*117+p+1)+" 轮"),"point")
      $("body").rows[4].querySelector("button").click()
      check(desk===4&&Array.from(document.querySelectorAll(".heatrow button"))[4].getAttribute("aria-pressed")==="true","linked")
      for(const [j,item] of data.slots[p][desk][index].entries()){
        const detail=$("detail").children[j+1].textContent
        check(detail.includes(exact(item[1]))&&detail.includes("第 "+item[0]+" 位"),"two visits")
        const lag=data.lags[index*4+p][desk][j]
        check(detail.includes(lag===0?"本轮同类最早入队":"晚入队 "+exact(lag)),"arrival time")
      }
      layout()
    }
  }
  check(performance.getEntriesByType("resource").length===0,"network")
  parent.document.title="PASS "+states
})().catch(e=>{parent.document.title="FAIL "+e.message})
"""


def verify(page, browser, out):
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=out) as work:
        folder = Path(work)
        for w, h in SIZES:
            html = exercise(browser, folder, frame(page, w, h, CHECK), w, h, media=True)
            result = re.findall(r"<title>(.*?)</title>", html)[:1]
            if result != ["PASS 24"]:
                raise AssertionError((w, h, result))
            print(w, h, "pass", flush=True)
        for name, w, h, state in (("all", 1440, 1040, ""),
                                  ("mix", 1280, 980, "show(2,0);$('peak').click()"),
                                  ("phone", 320, 950, "show(3,1);$('peak').click()")):
            exercise(browser, folder, frame(page, w, h, state), w, h, out/(name+".png"), media=True)
    evidence = dict(sizes=SIZES, states=len(SIZES)*24, points_per_size=8640,
                    page_sha256=sha256(page.encode("utf8")).hexdigest())
    with (out / "result.json").open("x", encoding="utf8") as stream:
        json.dump(evidence, stream)
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data", "browser", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    verify(render(json.loads(args.data.read_bytes())).decode("utf8"), args.browser, args.out.absolute())
