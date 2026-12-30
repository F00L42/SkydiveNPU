"""Exercise the offline reader with fixtures and sanitized test-board exports.

No service, user files, screen input or existing browser profile. Fixtures are
built by the shipped diagnostic tool, including the optional instance filter.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile

from deploy import diagnose
from .check_practice import SIZES, frame
from .duplex.check_page import exercise


PAGE = Path(__file__).resolve().parents[1] / "docs" / "Trace_Review.html"
SOURCE = "local-only-raw-test-marker"


def examples(folder, n=17):
    """Deliberately reverse one side. Matching by file order would be incorrect."""
    def write(path, session, rows):
        with path.open("a", encoding="utf8") as stream:
            for event, fields in rows:
                record = dict(session=session, kind=event, text=SOURCE, **fields)
                print(json.dumps(record), file=stream)

    clients = []
    backend = folder / "back"
    ready = folder / "ready"
    instance = "d" * 32
    ready.write_text(json.dumps(dict(instance_id=instance)), "utf8")
    for i in range(1, n + 1):
        live = f"live{i:032x}"
        desktop = folder / f"front-{i}"
        write(desktop, f"{i:012x}", [
            ("open", {}),
            ("admission", dict(trace=diagnose.session_key(live))),
            ("ready", dict(elapsed=30)),
            ("typed", dict(requested=10)),
            ("say", dict(task=1, t=15)),
            ("frame", dict(capture_ms=5, encode_ms=0, bytes=1200)),
            ("step", dict(real=True, did=True, task=1, got=75, captured=16, started=80, done=110+i)),
            ("heard", dict(task=2, last=201, received=240, t=250)),
            ("step", dict(real=True, did=True, task=2, got=280, captured=255, started=297, done=401+i)),
            ("stop", dict(requested=600, released=601, sent=602)),
            ("retired", dict(t=715-i)),
            ("closed", {}),
        ])
        write(backend, live, [
            ("connect", dict(instance_id=instance)),
            ("say", {}), ("heard", {}),
            ("frame", dict(bytes=1200, decode_ms=5, decode_work_ms=3.125)),
            ("model_enter", {}), ("model_acquire", dict(wait_ms=i)),
            ("model_release", dict(hold_ms=100)), ("did", {}),
            ("request", dict(ttft_ms=78)),
            ("asr_chunk", dict(queue_ms=1, run_ms=19, deliver_ms=0, final=True)),
            ("disconnect", {}),
        ])
        clients.append(diagnose.summarize(desktop, "client"))
    write(backend, "live" + "e"*32, [("connect", dict(instance_id="c"*32))])
    with backend.open("ab") as f:
        f.write(b"invalid row\n")
    server = diagnose.summarize(backend, "server", ready=ready)
    server["sessions"].reverse()
    exported = [*clients, server]
    if SOURCE in json.dumps(exported):
        raise AssertionError("unexpected raw field")
    return exported


CHECK = r"""
(async()=>{
 const files=FILES
 const check=(ok,what)=>{if(!ok) throw new Error(what)}
 const nativeFile=(value,name="diagnosis.json")=>new File([JSON.stringify(value)],name,{type:"application/json"})
 // Use in-memory text promises for the combinatorial cases. The final two
 // checks exercise File.text, DataTransfer, selection and drop in Chromium.
 const file=(value,name="diagnosis.json")=>{
   const text=JSON.stringify(value)
   return {name,size:new Blob([text]).size,text:async()=>text}
 }
 const change=(id,value)=>{$(id).value=value;$(id).dispatchEvent(new Event("change"))}
 const choose=(id)=>$("routes").querySelector('[data-key="'+id+'"]').click()
 const quantile=(name,owner="choice")=>$(owner).querySelector('[data-q="'+name+'"]').click()
 const state=()=>[records.length,groups.length,selected,q,view.id,totalBytes,document.body.innerText,$("extract").value]
 const inspect=(word)=>{
   check(document.documentElement.scrollWidth<=innerWidth,word+" page")
   for(const node of document.querySelectorAll("header,main,article,h1,h2,h3,dd,dt,p,.meter,.readout,button,summary,table,tr,td,footer,small,.table,.toggle")) {
     if(!node.getClientRects().length) continue
     const b=node.getBoundingClientRect()
     check(b.left>=-1 && b.right<=innerWidth+1,word+" offscreen "+node.tagName)
     check(node.clientWidth+1>=node.scrollWidth,word+" cropped width "+node.tagName+" "+node.className)
     check(node.clientHeight+1>=node.scrollHeight,word+" cropped height "+node.tagName)
   }
   for(const meter of document.querySelectorAll(".meter")) {
     const track=meter.querySelector(".track"),width=track.firstChild.getBoundingClientRect().width
     check(width>=0 && width<=track.getBoundingClientRect().width+1,word+" bar")
   }
   states++
 }
 let states=0
 const reveal=()=>{for(const key of ["fleet","more","details","share"]) $(key).open=true}
 inspect("intro")
 $("tour").click()
 reveal()
 check(isDemo && groups.length===2 && groups[0].paired && groups[1].server===undefined,"example")
 const three=["p50","p95","maximum"]
 for(let i=0;i<2;i++) {
   change("session",i)
   for(const v of views) {
     choose(v.id)
     for(const stat of three) {
       quantile(stat)
       check(q===stat && view.id===v.id && $("prompt").textContent===v.prompt,"view")
       check($("extract").value.includes("构造数据") && !$("extract").value.includes(groups[i].trace),"excerpt")
       for(const key of v.top) {
         const row=groups[i][sourceOf(key)]?.metrics[key]
         const k=v.top.indexOf(key)
         const value=$("summary").children[k].querySelector("dd").textContent
         check(value===(row?format(row[stat])+"ms":"—"),"displayed samples")
       }
       inspect("example "+v.id)
     }
   }
 }
 $("copy").click()
 check($("extract").selectionEnd===$("extract").value.length && !$("extract").selectionStart,"select")
 await importFiles([file(files[0])])
 check(!isDemo && records.length===1 && !groups[0].paired && $("example").disabled,"example separation")
 await importFiles(files.slice(1,-1).map(f=>file(f)))
 check(groups.length===17 && records.length===17 && !groups[0].paired,"before pairing")
 change("session",4)
 reveal()
 inspect("client")
 await importFiles([file(files.at(-1),"one-connection.json")])
 check(groups.every(g=>g.paired) && groups.length===17 && groups[selected].client===records[4],"pair")
 check($("interpret").className==="warn" && $("sources").textContent.includes("1 行异常"),"bad lines")
 check($("latencyStats").textContent.includes("prompt_tokens"),"missing measurements")
 for(const [i,g] of groups.entries()) {
   const x=i+1
   check(g.server.metrics.model_wait_ms.p95===x && g.client.metrics.submit_to_input_ms.p50===100+x &&
         g.client.metrics.voice_to_input_ms.maximum===200+x && g.server.trace===g.client.trace,"per session")
 }
 $("order").value="model_wait_ms"
 $("order").dispatchEvent(new Event("change"))
 quantile("p95","compareQ")
 check($("grid").querySelector("tbody button").dataset.index==="16" && $("grid").textContent.includes("小样本"),"sort")
 check($("choice").children[1].getAttribute("aria-pressed")==="true","sync")
 inspect("multiple")
 $("next").click()
 check($("grid").querySelector("tbody button").dataset.index==="8","second page")
 $("next").click()
 check($("grid").querySelectorAll("tbody tr").length===1 && $("next").disabled,"last")
 $("previous").click()
 $("grid").querySelector("tbody button").click()
 check(selected===8 && $("session").selectedIndex===selected,"switch")
 change("order","stop_to_retired_ms")
 check($("grid").querySelector("tbody button").dataset.index==="0","other sort")
 choose("voice")
 inspect("voice")
 choose("queue")
 check($("comparison").textContent.includes("9 ms"),"wait")
 inspect("queue")
 change("session",0)
 choose("frame")
 check($("comparison").querySelector('[data-metric="changed_encode_ms"] strong').textContent==="0 ms","zero observed")
 inspect("frames")
 choose("stop")
 inspect("stop")
 const mutations=[
  d=>d.schema=2, d=>d.side="device", d=>d.instance_filtered=true, d=>d.trace_filtered=true,
  d=>d.malformed_rows_in_file=-1, d=>d.sessions=[], d=>d.sessions[0].trace="unknown-id",
  d=>d.sessions[0].closed=false, d=>d.sessions[0].metrics.ttft_ms={n:1,p50:2,p95:2,maximum:2},
  d=>d.sessions[0].metrics.capture_ms.p50=7, d=>d.sessions[0].metrics.capture_ms.n=0,
  d=>d.sessions[0].metrics.capture_ms.maximum=99, d=>d.sessions[0].metrics.capture_ms.p95=null,
  d=>d.sessions[0].metrics.capture_ms.extra=1, d=>d.sessions[0].metrics.capture_ms.p50=-1,
  d=>d.sessions[0].counts.unknown=1, d=>d.sessions[0].counts.say=0.5, d=>d.sessions[0].unavailable.input=1,
  d=>d.sessions[0].unavailable.capture_ms=true, d=>d.sessions[0].counts.closed=2,
  d=>d.extra="<img src=missing>", d=>d.sessions[0].note="never-render-this"
 ]
 const failed=async(bad)=>{
   const cached=state()
   await importFiles([file(files[0]),bad])
   const now=state()
   check($("message").className==="warn","expected rejection")
   check(cached.slice(0,6).join()===now.slice(0,6).join() && cached.at(-1)===now.at(-1),"atomic")
   check(!document.body.innerText.includes("never-render-this") && !document.querySelector("img"),"content")
   rejected++
 }
 let rejected=0
 for(const mutate of mutations) {
   const d=structuredClone(files[0])
   mutate(d)
   await failed(file(d))
 }
 await failed({name:"file.json",size:1,text:async=>"{"})
 await failed(file(files[0],"events.jsonl"))
 await failed(file({kind:"open",text:"never-render-this"}))
 await failed(file(JSON.parse('{"__proto__":{"polluted":true}}')))
 await failed({name:"a.json",size:8*MiB+1})
 await failed(new File([],"file.json"))
 check(!({}).polluted,"own fields")
 await importFiles([file(files[0])])
 check(groups.length===19 && groups.filter(g=>g.conflict).length===3 && !groups[0].paired,"duplicate")
 check(groups[1].paired && groups.filter(g=>g.paired).length===16,"isolate conflicts")
 inspect("duplicate")
 $("clear").click()
 check(!records.length && $("extract").value==="" && !$("trace").textContent && !$("grid").children.length &&
       $("session").options.length===0 && $("workspace").hidden && !isDemo && !totalBytes,"clear")
 const missing=structuredClone(files[0])
 missing.sessions[0].trace=null
 await importFiles([file(missing),file(missing)])
 check(groups.length===2 && groups.every(g=>!g.paired && !g.conflict),"unlinked")
 const legacy=structuredClone(files[0])
 legacy.sessions[0].trace=null
 legacy.sessions[0].metrics={}
 legacy.sessions[0].counts={open:1}
 legacy.sessions[0].closed=false
 await importFiles([file(legacy)])
 change("session",2)
 reveal(); inspect("legacy")
 $("clear").click()
 await importFiles([file(files.at(-1))])
 reveal()
 inspect("server-only")
 $("clear").click()
 const huge=structuredClone(files[0])
 const high=Number.MAX_SAFE_INTEGER
 huge.sessions[0].metrics.submit_to_input_ms={n:high,p50:high,p95:high,maximum:high}
 huge.sessions[0].counts.typed=high
 huge.sessions[0].counts.say=high
 huge.sessions[0].counts.say_with_input=high
 huge.sessions[0].unavailable.voice_to_input_ms=high
 await importFiles([file(huge),file(files[1])])
 reveal(); inspect("huge")
 $("clear").click()
 let resolve
 const delayed={name:"safe.json",size:99,text:()=>new Promise(r=>{resolve=r})}
 const first=importFiles([delayed])
 await importFiles([file(files[3])])
 resolve(JSON.stringify(files[2]))
 await first
 check(records.length===1 && groups[0].trace===files[3].sessions[0].trace,"late read")
 const pending=importFiles([delayed])
 $("clear").click()
 resolve(JSON.stringify(files[2]))
 await pending
 check(!records.length,"in-flight clear")
 const load=importFiles
 let loaded
 importFiles=batch=>(loaded=load(batch))
 const feed=new DataTransfer()
 feed.items.add(nativeFile(files[2]))
 $("input").files=feed.files
 $("input").dispatchEvent(new Event("change"))
 await loaded
 check(records.length===1 && groups[0].trace===files[2].sessions[0].trace && !$("input").files.length,"file selection")
 const extra=new DataTransfer()
 extra.items.add(nativeFile(files.at(-1)))
 window.dispatchEvent(new DragEvent("drop",{dataTransfer:extra,cancelable:true}))
 await loaded
 check(groups[0].paired && groups.length===17 && $("drop").hidden,"drop")
 $("clear").click()
 const [front,back]=MATRIX
 const bundle=new DataTransfer()
 bundle.items.add(nativeFile(front,"clients.json"))
 bundle.items.add(nativeFile(back,"server.json"))
 window.dispatchEvent(new DragEvent("drop",{dataTransfer:bundle,cancelable:true}))
 await loaded
 check(!isDemo && records.length===16 && groups.length===8 && groups.every(g=>g.paired),"matrix files")
 reveal()
 for(const [i,g] of groups.entries()){
   check(g.trace===front.sessions[i].trace && g.trace===back.sessions[7-i].trace,"matrix order")
   change("session",i)
   for(const id of ["voice","queue"]){
     choose(id)
     quantile("p95")
     const field=id==="voice"?"voice_to_input_ms":"model_wait_ms"
     const expected=(id==="voice"?front.sessions[i]:back.sessions[7-i]).metrics[field].p95
     const shown=$("comparison").querySelector('[data-metric="'+field+'"] strong')
     check(selected===i && shown && shown.textContent===format(expected)+" ms","matrix measurement "+field)
     inspect("matrix "+id)
   }
 }
 $("clear").click()
 check(document.querySelector("meta[http-equiv]").content.includes("connect-src 'none'"),"offline")
 check(!performance.getEntriesByType("resource").length,"no requests")
 parent.document.title="PASS "+[innerWidth,innerHeight,states,rejected].join(" ")
})().catch(e=>{parent.document.title="FAIL "+e.message})
"""


def verify(browser, out, path=PAGE):
    out.mkdir(parents=True, exist_ok=False)
    markup = path.read_text("utf8")
    with tempfile.TemporaryDirectory(dir=out, prefix="check-") as tmp:
        folder = Path(tmp)
        rows = examples(folder)
        code = CHECK.replace("FILES", json.dumps(rows, ensure_ascii=True).replace("<", r"\u003c"))
        evidence = PAGE.parent/"evidence"
        matrix = [(evidence/f"trace-example-{side}.json").read_bytes() for side in ("client", "server")]
        code = code.replace("MATRIX", json.dumps([json.loads(s) for s in matrix]).replace("<", r"\u003c"))
        for w, h in SIZES:
            dom = exercise(browser, folder, frame(markup, w, h, code), w, h, media=True)
            title = re.findall("<title>(.*?)</title>", dom)[:1]
            if title != [f"PASS {w} {h} 57 28"]:
                raise AssertionError((w, h, title))
        for w, h, name, source in (
            (1366, 768, "start", ""),
            (1366, 885, "voice", 'showExample(); $("routes").children[1].click()'),
            (390, 1470, "mobile", 'showExample(); $("routes").children[3].click()'),
            (1180, 960, "fleet", 'showExample(); $("fleet").open=true'),
        ):
            exercise(browser, folder, frame(markup, w, h, source), w, h, out/f"{name}.png")
    report = dict(schema="windows-trace-review-v1", sha256=sha256(path.read_bytes()).hexdigest(),
                  viewports=SIZES, per_viewport=dict(paired=17, rejected=28, states=57, replay_pairs=8),
                  replay_sha256=[sha256(s).hexdigest() for s in matrix],
                  generated_records=True, production_files=0)
    with (out/"result.json").open("x", encoding="utf8", newline="\n") as f:
        json.dump(report, f, indent=2)
        f.write("\n")
    print(json.dumps(report))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--browser", type=Path, required=True)
    p.add_argument("--page", type=Path, default=PAGE)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    verify(a.browser.resolve(strict=True), a.out.resolve(), a.page)
