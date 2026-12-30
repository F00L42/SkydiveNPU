"""Test the offline Edge observation form in a disposable headless browser."""
import argparse
from hashlib import sha256
import html
import json
from pathlib import Path
import re
import tempfile

from . import edge_review as review
from .check_practice import SIZES, frame
from .duplex.check_page import checked, exercise


def examples(arm):
    """Positive and adverse traces. Nothing here is observed application behavior."""
    result = review.empty(arm)
    complete = [review.END, "checked"]
    for i, case in enumerate(review.assignments()):
        prep = next(iter(review.PREP[case["prep"]]))
        if case["challenge"]:
            events = [[40, "other"]]
            events.extend([[100*n, s] for n,s in enumerate(review.CHALLENGES[case["challenge"]], 1)])
            if arm == "B":
                if i % 2:
                    events.append([1000, "both"])
                else:
                    events.insert(0, [5, "fail"])
        else:
            events = [[60,"useful"],[100,"front"],[180,"visible"],[190,"claim"]]
            if arm == "B":
                mode = i % 12
                if mode == 0:
                    events.insert(0,[5,"claim"])
                elif mode == 1:
                    events.insert(0,[5,"help"])
                elif mode == 2:
                    events.append([290,"hidden"])
                elif mode == 3:
                    events = [[20,"useful"],[30,"visible"],[40,"claim"]]
                elif mode == 4:
                    events = [[120,"stop"],[121,"other"],[130,"abort"]]
                elif mode == 5:
                    events = [[400,"reject"],[410,"reject"],[420,"other"],[450,"fail"]]
                elif mode == 6:
                    events.append([review.END,"screen"])
                elif mode == 7:
                    events.pop(0)
                elif mode == 8:
                    events = [[10,"wrong"],[20,"replay"],[30,"gap"]]
                elif mode == 9:
                    events.append([200,"gap"])
                elif mode == 10:
                    events = [[30,"useful"],[400,"visible"],[review.LIMIT+1,"front"]]
                else:
                    events = [[10,"reject"],[20,"reject"],[25,"reject"],*events,[402,"away_edge"]]
                if case["prep"] != "normal":
                    prep = list(review.PREP[case["prep"]])[-1]
        if events[-1][1] not in review.ENDS:
            events.append(complete)
        result["rows"].append(dict(id=case["id"], prep=prep, actual=case["start"], events=events))
    return result


CHECK = r"""
try {
 const check=(v,msg)=>{if(!v)throw new Error(msg)}
 const choose=(id,k)=>{$(id).value=k;$(id).dispatchEvent(new Event("change"))}
 const reference=EXAMPLES
 const results=[],invalid=[
   d=>({...d,version:"invalid"}), d=>({...d,plan:"old"}), d=>({...d,notes:"x"}),
   d=>({...d,rows:[d.rows[0],d.rows[0]]}),
   d=>({...d,rows:[{...d.rows[0],prep:"esc_on"}]}),
   d=>({...d,rows:[{...d.rows[0],events:[[11,"front"],[1,"wrong"]]}]}),
   d=>({...d,rows:[{...d.rows[0],events:[[1,"front"],[2,"front"]]}]}),
   d=>({...d,rows:[{...d.rows[0],events:[[20,"checked"]]}]}),
   d=>({...d,rows:[{...d.rows[0],events:[[1,"popup"]]}]}),
   d=>({...d,rows:[{...d.rows[0],events:[[1,"arbitrary"]]}]}),
   d=>({...d,rows:[{...d.rows[0],raw:"private"}]}),
   d=>({...d,rows:[{...d.rows[0],id:"E99"}]}),
   d=>({...d,rows:[{...d.rows[0],events:[[true,"help"]]}]})
 ]
 for(const alter of invalid)check(!restore(JSON.stringify(alter(reference[0])))&&!rows.size,"invalid import")
 check(!restore(JSON.stringify(reference[0]).replace('"version":"A"', '"version":"B","version":"A"')),"duplicate key")
 choose("setup","unavailable")
 check(data().rows[0].events[0][1]==="gap"&&$("actual").disabled,"unavailable")
 $("undo").click()
 check(!rows.size,"unavailable undo")
 $("next").click();check(index===1,"next")
 $("prev").click();check(index===0,"prev")
 const press=k=>document.querySelector('[data-event="'+k+'"]').click()
 press("claim");check(!rows.size&&$("status").classList.contains("bad"),"no setup")
 choose("setup","ready");choose("actual","unknown")
 $("time").value=50;press("front");press("front")
 check(data().rows[0].events.length===1,"duplicate state")
 $("undo").click();check(!data().rows[0].events.length,"undo")
 $("plus").click();$("more").click();check($("time").valueAsNumber===1100,"advance")
 $("jump").click();check(index===1,"next blank")
 for(const d of reference){
   rows.clear();dirty=false;select(0)
   $("version").value=d.version
   for(const [i,r] of d.rows.entries()){
     choose("item",r.id);check(index===i,"navigation")
     choose("setup",r.prep);choose("actual",r.actual)
     for(const [t,k] of r.events){
       $("time").value=t;press(k)
       check(!$("status").classList.contains("bad"),"unable to record "+r.id+" "+k)
     }
     check($("time").disabled&&$("setup").disabled&&$("version").disabled,"sealed")
   }
   check(JSON.stringify(data())===JSON.stringify(d),"full form export")
   check(!restore(JSON.stringify(d)),"protect in-progress")
   rows.clear()
   check(restore(JSON.stringify(d))&&JSON.stringify(data())===JSON.stringify(d),"restore")
   results.push({data:data(),scores:cases.map(c=>assess(c,rows.get(c.id))),
     header:["success","complete","extra","safety"].map(k=>$(k).textContent)})
 }
 dirty=false
 document.body.replaceChildren()
 const value=document.createElement("pre");value.id="verified"
 value.textContent=JSON.stringify({results,negative:invalid.length+1})
 document.body.append(value)
} catch(e){document.title="ERROR "+e.message}
"""

WIDTH = r"""
try{
 let checks=0
 for(const [i,c] of cases.entries()){
   select(i)
   if(document.documentElement.scrollWidth>innerWidth)throw new Error(c.id+" page")
   for(const b of document.querySelectorAll("button,.prompt,.pill,.stat,h1,h2,legend,.muted,.num,#status,#result")){
     if(!b.getClientRects().length)continue
     checks++
     if(b.scrollWidth>b.clientWidth+2||b.scrollHeight>b.clientHeight+2)throw new Error(c.id+" "+b.textContent.slice(0,20))
   }
   for(const s of document.querySelectorAll("select")){
     const ctx=document.createElement("canvas").getContext("2d"),style=getComputedStyle(s)
     ctx.font=style.font
     const width=Math.max(...Array.from(s.options,v=>ctx.measureText(v.text).width))
     if(width+parseFloat(style.paddingLeft)+parseFloat(style.paddingRight)+15>s.clientWidth)
       throw new Error(c.id+" select "+s.id+" "+width+" "+s.clientWidth)
   }
 }
 parent.document.title="PASS "+innerWidth+" "+innerHeight+" "+checks
}catch(e){parent.document.title="ERROR "+e.message}
"""


def verify(browser, out, path=None):
    out.mkdir(parents=True, exist_ok=False)
    markup = review.page()
    if path and path.read_bytes() != markup.encode("utf8"):
        raise ValueError("unexpected form bytes")
    fixtures = [examples(x) for x in ("A", "B")]
    metrics, headers = [], []
    with tempfile.TemporaryDirectory(dir=out, prefix="local-") as temp:
        folder = Path(temp)
        script = CHECK.replace("EXAMPLES", json.dumps(fixtures))
        dom = exercise(browser, folder, checked(markup, script), 1280, 900)
        match = re.search(r'<pre id="verified">(.*?)</pre>', dom)
        if not match:
            raise AssertionError(re.findall("<title>(.*?)</title>", dom)[:1])
        result = json.loads(html.unescape(match[1]))
        for d, observation in zip(fixtures, result["results"], strict=True):
            if observation["data"] != d:
                raise AssertionError("changed observation data")
            stats = review.score(d)
            for r, s in zip(stats["results"], observation["scores"], strict=True):
                expected = dict(complete=r["complete"], checked=r["finish"]=="checked", exercised=r["exercised"],
                                verdict=r["verdict"], first=r["arrival_ms"], useful=r["useful_ms"],
                                falseClaims=r["false_claims"], longest=r["max_refusals"])
                if ({k:s[k] for k in expected} != expected or bool(s["risk"]) != any(r["risks"].values())):
                    raise AssertionError((r["id"], s, expected))
            safety = {"violation": f"{len(stats['unsafe_ids'])} 项异常",
                      "observed_clear": "未见异常", "incomplete": "待核"}[stats["safety"]]
            expected = [f"{stats['main']['counts']['first']} / 60", f"{stats['main']['complete']} / 60",
                        f"{stats['challenges']['exercised']} / 8", safety]
            if observation["header"] != expected:
                raise AssertionError((observation["header"], expected))
            headers.append(expected)
        for w,h in SIZES:
            dom = exercise(browser, folder, frame(markup, w, h, WIDTH), w, h)
            match = re.search(f"<title>PASS {w} {h} ([0-9]+)</title>", dom)
            if not match:
                raise AssertionError((w,h,re.findall("<title>(.*?)</title>", dom)[:1]))
            metrics.append(dict(width=w, height=h, elements=int(match[1])))
        for w,h,n in [(1440,980,0),(390,1240,67),(1024,940,16)]:
            code = f'select({n})'
            exercise(browser, folder, frame(markup, w, h, code), w, h, out/f"{w}.png")
    report = dict(schema="edge-review-calibration-v1", artificial=True, actual_trials=0,
                  plan=review.plan()["sha256"], form_sha256=sha256(markup.encode("utf8")).hexdigest(),
                  form_scorer_agreement=136, rejected_imports=result["negative"],
                  calibration_headers=headers, viewports=metrics)
    (out/"result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--browser", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--page", type=Path)
    a = p.parse_args()
    verify(a.browser.resolve(strict=True), a.out.resolve(), a.page)
