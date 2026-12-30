"""Exercise Windows_Check.html in a disposable headless profile. No desktop input."""
import argparse
from hashlib import sha256
import html
import json
from pathlib import Path
import re
import tempfile

from .duplex.check_page import exercise, checked
from deploy.practice import summarize

PAGE = Path(__file__).resolve().parents[1] / "docs" / "Windows_Check.html"
SIZES = ((320, 720), (390, 844), (640, 480), (768, 576), (1024, 640),
         (1280, 720), (1440, 900), (1920, 1080))

CHECK = r"""
try {
  const expect=(condition,msg)=>{if(!condition)throw new Error(mode+" "+msg)}
  const press=(key,detail=1,type="click")=>$(key).dispatchEvent(new MouseEvent(type,{detail,bubbles:true}))
  const center=key=>{
    const b=$(key).getBoundingClientRect()
    return {clientX:(b.left+b.right)/2,clientY:(b.top+b.bottom)/2}
  }
  const move=(type,where)=>piece.dispatchEvent(new PointerEvent(
    "pointer"+type,{pointerId:2,bubbles:true,button:0,...center(where)}))
  function enter(key,value) {
    $(key).value=value
    $(key).dispatchEvent(new Event("input",{bubbles:true}))
  }
  let states=0, circles=0
  function layout() {
    expect(document.documentElement.scrollWidth<=innerWidth,"page width")
    const nodes=document.querySelectorAll("button,.node,.note,dt,dd,.tags,input,textarea,.status")
    for(const el of nodes) {
      if(!el.getClientRects().length) continue
      const b=el.getBoundingClientRect()
      const name=el.id || el.tagName
      expect(b.left>=-1 && b.right<=innerWidth+1,"offscreen "+name)
      expect(el.clientWidth>=el.scrollWidth-1,"cropped width "+name)
      expect(el.clientHeight>=el.scrollHeight-1,"cropped height "+name)
    }
    states++
  }
  function start(which) {
    if(mode!==which) document.querySelector('[data-mode="'+which+'"]').click()
    layout()
    $($("again").hidden?"start":"again").click()
    expect(live && mode===which && !$("finish").hidden,"start")
    expect(tabs.every(t=>t.disabled) && $("save").disabled,"locked")
    expect(record.events.length===0 && $("number").value==="" && $("memo").value==="","reset")
    expect(!document.body.innerText.includes("验收通过") && !document.body.innerText.includes("选择各一次"),"answer")
    layout()
  }
  function stop(want) {
    $("finish").click()
    expect(record.passed===want && !live && !$("again").hidden,"result "+logbook.length)
    expect(record.scripted && $("finding").innerText.includes("脚本自检"),"source")
    expect(!$("save").disabled && tabs.every(t=>!t.disabled),"unlocked")
    layout()
  }
  const valid=()=>{press("a");press("b");enter("number","2")}
  const buttons=()=>{
    press("single");press("double");press("double",2);press("double",2,"dblclick")
  }
  function dragBlock() {move("down","piece");move("move","drop");move("up","drop")}
  function thirty() {
    const points=new Set()
    for(let i=0;i<30;i++) {
      const disc=$("disc")
      disc.scrollIntoView({block:"nearest"})
      const p=center("disc"), b=disc.getBoundingClientRect(), r=$("field").getBoundingClientRect()
      expect(!disc.hidden && b.width>=28 && b.left>=r.left && b.top>=r.top &&
        b.right<=r.right && b.bottom<=r.bottom,"target size or position "+i)
      expect(document.elementFromPoint(p.clientX,p.clientY)===disc,"unreachable "+i)
      points.add(disc.style.left+","+disc.style.top)
      press("disc")
      circles++
    }
    expect(points.size===30 && $("disc").hidden,"unique targets")
  }
  expect($("save").disabled && $("a").disabled && $("finish").hidden,"initial")
  start("select");valid();stop(true)
  start("select");press("a");valid();stop(false)
  start("select");valid();$("number").value="8";stop(false)
  start("select");stop(false)
  start("select");enter("number","9");valid();stop(false)
  start("pointer");buttons();dragBlock();stop(true)
  start("pointer");buttons();move("down","piece");window.dispatchEvent(new Event("blur"));stop(false)
  expect(!piece.classList.contains("moving") && count("cancel")===1 && count("blur")===1,"interrupted")
  start("pointer");press("single",0);buttons();dragBlock();stop(false)
  start("pointer");buttons();move("down","piece");move("up","piece");stop(false)
  start("pointer");press("single");press("double");press("double",2);dragBlock();stop(false)
  const saveText=()=>{enter("memo","验收通过\n下一步");press("store")}
  start("text");enter("memo","验");$("memo").dispatchEvent(new Event("compositionend"));saveText();stop(true)
  start("text");enter("memo","sensitive-123");press("store");stop(false)
  start("text");saveText();press("store");stop(false)
  start("text");saveText();enter("memo","wrong");stop(false)
  start("text");saveText();$("memo").value="";stop(false)
  start("aim");thirty();stop(true)
  start("aim");press("field");thirty();stop(false)
  expect(aimStats().accurate===29,"miss count")
  start("aim");thirty();press("field");stop(false)
  start("aim");press("disc");stop(false)
  start("pointer");buttons();dragBlock()
  for(let i=0;i<limit;i++) push("blur")
  stop(false)
  expect(record.overflow && record.events.length===limit,"cap")
  expect($("progress").textContent==="已测 4 / 4 项","coverage")
  const payload=JSON.stringify(exportData())
  expect(!payload.includes("sensitive-123") && !payload.includes("验收通过"),"raw exported")
  let download, artifact
  URL.createObjectURL=blob=>{artifact=blob;return "blob:test"}
  HTMLAnchorElement.prototype.click=function(){download=this.download}
  $("save").click()
  expect(download==="skydive-windows-check.json" && artifact.type==="application/json" &&
    artifact.size===new Blob([JSON.stringify(exportData(),null,2)]).size,"download")
  const out=document.createElement("pre")
  out.id="verified"
  out.textContent=payload
  document.body.replaceChildren(out)
  parent.document.title="PASS "+[innerWidth,innerHeight,states,circles].join(" ")
} catch(error) {
  parent.document.title="FAIL "+error.message
}
"""


def frame(markup, width, height, code):
    content = html.escape(checked(markup, code), quote=True)
    return (f'<!doctype html><meta charset="utf-8"><title>WAIT</title>'
            f'<body style="margin:0;overflow:hidden"><iframe width="{width}" height="{height}" '
            f'style="display:block;border:0" srcdoc="{content}"></iframe></body>')


def verify(browser, out, path=PAGE):
    out.mkdir(parents=True, exist_ok=False)
    markup = path.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(dir=out, prefix="local-") as temp:
        folder = Path(temp)
        result = exercise(browser, folder, checked(markup, CHECK), 1280, 900)
        match = re.search(r'<pre id="verified">(.*?)</pre>', result)
        if not match:
            raise AssertionError(re.findall("<title>(.*?)</title>", result)[:1])
        rows = summarize(json.loads(match[1]))
        attempts = rows["scripted"]
        if (attempts["attempts"] != 20 or attempts["passed"] != 4 or rows["unmarked"]["attempts"]
                or not all(item["passed"] == 1 for item in attempts["by_mode"].values())):
            raise AssertionError("unexpected case count")
        for width, height in SIZES:
            dom = exercise(browser, folder, frame(markup, width, height, CHECK), width, height)
            if f"<title>PASS {width} {height} 60 90</title>" not in dom:
                raise AssertionError((width, re.findall("<title>(.*?)</title>", dom)[:1]))
        for w, h, mode in [(1440, 900, "select"), (1024, 620, "pointer"),
                           (390, 1230, "text"), (640, 480, "aim")]:
            code = f'reset("{mode}"); $("start").click()'
            exercise(browser, folder, frame(markup, w, h, code), w, h, out / f"{mode}.png")
    report = dict(schema="windows-practice-check-v1", sha256=sha256(path.read_bytes()).hexdigest(),
                  viewports=SIZES, per_viewport=dict(positive=4, negative=16, states=60, targets=90),
                  event_replay=dict(positive=4, negative=16), scripted=True, desktop_input=False)
    (out / "result.json").write_text(json.dumps(report, indent=2) + "\n", "utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--browser", type=Path, required=True, help="installed Edge or Chromium executable")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--page", type=Path, default=PAGE)
    args = p.parse_args()
    verify(args.browser.resolve(strict=True), args.out.resolve(), args.page)
