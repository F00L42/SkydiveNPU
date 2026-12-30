"""Check the self-contained annotator in a clean, isolated headless browser."""
import argparse
import html as markup_utils
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from . import cases, manifest
from .annotate import page
from .calibration import reference
from .score import score


TEST = r"""
function expect(condition, what) {
  if (!condition) throw new Error(what)
}
const examples = EXAMPLES
const exports = []
for (const source of channels) {
  select(source)
  expect(list.length === 48,"assignment count")
  for (const [i,c] of list.entries()) {
    select(source, i)
    expect(clock.value==="" && !$("heading").hidden, "reset")
    for (const [ms,k] of examples[c.id]) {
      const b = document.querySelector('[data-key="'+k+'"]')
      expect(b && !b.disabled, "event unavailable "+k)
      clock.value=ms
      b.click()
    }
    expect(JSON.stringify(events())===JSON.stringify(examples[c.id]),"event order")
    expect($("count").textContent===String(events().length), "displayed count")
  }
  const payload = output()
  expect(payload.rows.length===48 && $("blank").disabled,"export")
  exports.push(payload)
}
const data = exports[0]
dirty.clear()
answers.clear()
expect(restore({...data, plan:"different"})===false,"wrong plan")
expect(restore({...data, rows:[data.rows[0],data.rows[0]]})===false,"duplicate")
expect(restore({...data, rows:[{id:data.rows[0].id,events:[[0,"bad"]]}]})===false,"unknown")
expect(restore({...data, calls_observed:true})===false,"cannot see calls")
expect(restore({...data, raw:"arbitrary"})===false,"unexpected fields")
expect(restore(data) && JSON.stringify(output())===JSON.stringify(data),"restore")
select("synthetic")
const count=events().length
$("timeline").lastChild.querySelector(".num").click()
expect(clock.valueAsNumber===events().at(-1)[0],"seek")
$("timeline").lastChild.querySelector(".erase").click()
expect(events().length===count-1,"erase")
mark("observe.end")
expect(events().length===count,"add")
$("next").click()
expect(index===1,"next")
$("prev").click()
expect(index===0,"previous")
select("recorded")
clock.value=100
mark("opening.end")
mark("opening.end")
expect(events().length===1,"reject duplicate boundary")
$("blank").click()
expect(index===1,"jump")
dirty.clear()
document.body.replaceChildren()
const ok=document.createElement("pre")
ok.id="checked"
ok.textContent=JSON.stringify(exports)
document.body.append(ok)
"""

WIDTH = r"""
const failures=[]
for(const [i,c] of list.entries()) {
  select("synthetic",i)
  if(document.documentElement.scrollWidth > innerWidth) failures.push(i)
  for(const b of document.querySelectorAll("button:not([hidden])"))
    if(b.scrollWidth > b.clientWidth+1 || b.scrollHeight > b.clientHeight+1) failures.push(i)
}
select("recorded")
parent.document.title=(failures.length ? "OVERFLOW "+failures.join(",") : "WIDTH-PASS")
  +" "+innerWidth+" "+document.documentElement.scrollWidth+" "+document.body.clientWidth
"""

MEDIA = r"""
// One second of silent 16 kHz PCM, created in memory. Never play it.
document.title="MEDIA-INIT"
movie.preload="auto"
window.onerror=(_m,_file,row)=>{document.title="MEDIA-SCRIPT-"+row}
const bytes = new Uint8Array(44 + 32000)
const data = new DataView(bytes.buffer)
for(const [p,v] of [[0,"RIFF"],[8,"WAVEfmt "],[36,"data"]]) {
  for(let i=0;i<v.length;i++)bytes[p+i]=v.charCodeAt(i)
}
for(const [p,v] of [[4,32036],[16,16],[24,16000],[28,32000],[40,32000]])data.setUint32(p,v,true)
for(const [p,v] of [[20,1],[22,1],[32,2],[34,16]])data.setUint16(p,v,true)
movie.addEventListener("error",()=>{document.title="MEDIA-ERROR"})
movie.addEventListener("loadeddata",()=>{
  document.title="MEDIA-METADATA-"+movie.duration
  if(!url||movie.hidden||Math.abs(movie.duration-1)>.001)return
  movie.addEventListener("seeked",()=>{
    document.title="MEDIA-SEEK-"+movie.currentTime
    if(Math.abs(movie.currentTime-.4)>.005)return
    mark("opening.end")
    document.title="MEDIA-MARK-"+clock.value
    if(Math.abs(events()[0][0]-400)>5)return
    if(JSON.stringify(output()).includes("private-example"))return
    dirty.clear()
    $("next").click()
    document.title="MEDIA-NEXT"
    if(!url&&movie.hidden&&!movie.getAttribute("src")&&!clock.value&&!events().length)
      document.title="MEDIA-PASS"
  },{once:true})
  seek(400)
},{once:true})
const file=new File([bytes],"private-example.wav",{type:"audio/wav"})
const uploads=new DataTransfer()
uploads.items.add(file)
$("open").files=uploads.files
$("open").dispatchEvent(new Event("change"))
document.title=url ? "MEDIA-LOADING":"MEDIA-FILE"
"""


def exercise(browser, folder, markup, width, height, png=None, media=False, *, listener=None):
    if listener is not None:
        from .targets import Listener
        if not isinstance(listener, Listener) or listener.server_address[0] != "127.0.0.1":
            raise ValueError("expected the isolated loopback task")
        target = listener.url
    else:
        local = folder / "fixture.html"
        local.write_text(markup, encoding="utf8")
        target = local.as_uri()
    task = "--dump-dom" if png is None else f"--screenshot={png.resolve()}"
    with tempfile.TemporaryDirectory(dir=folder, prefix="profile-") as tmp:
        process = subprocess.run([
            str(browser), "--headless", "--no-first-run", "--no-default-browser-check",
            "--disable-background-networking", "--disable-sync", "--disable-component-update",
            f"--user-data-dir={tmp}", f"--window-size={width},{height}", "--force-device-scale-factor=1",
            "--mute-audio", *(["--virtual-time-budget=5000"] if media or listener else []),
            task, target,
        ], capture_output=True, timeout=85, check=True,
            env={k:v for k,v in os.environ.items() if not k.startswith(("LIVE_", "SKYDIVE_", "BLUE_"))})
    if png and (not png.is_file() or png.stat().st_size < 4000):
        raise AssertionError("missing browser capture")
    return process.stdout.decode("utf8", errors="replace")


def checked(markup, script):
    return markup.replace("</body>", "<script>\n" + script + "\n</script>\n</body>")


def framed(html, width, height):
    # Chromium can enforce a minimum outer window width above 390 even
    # when --screenshot crops the resulting image to exactly 390 pixels.
    doc = markup_utils.escape(checked(html, WIDTH), quote=True)
    return (f'<!doctype html><meta charset="utf-8"><title>WAIT</title>'
            f'<body style="margin:0;overflow:hidden"><iframe width="{width}" height="{height}" '
            f'style="display:block;border:0" srcdoc="{doc}"></iframe></body>')


def verify(browser, out):
    out.mkdir(parents=True, exist_ok=False)
    html = page()
    with tempfile.TemporaryDirectory(dir=out, prefix="local-") as temp:
        folder = Path(temp)
        examples = {c.key: [e for e in reference(c) if e[1]!="related.call"] for c in cases()}
        result = exercise(browser, folder, checked(html, TEST.replace("EXAMPLES", json.dumps(examples))),
                          1280, 920)
        match = re.search(r'<pre id="checked">(.*?)</pre>', result)
        if not match:
            raise AssertionError("no successful export")
        exports = json.loads(match[1])
        if [d["source"] for d in exports] != ["synthetic", "recorded"]:
            raise AssertionError("wrong channels")
        for payload in exports:
            summary = score(payload)["summary"]
            if summary["task_success"]["n"] != 48 or summary["correction"]["related_calls"] is not None:
                raise AssertionError("round trip failed")
        result = exercise(browser, folder, checked(html, MEDIA), 1120, 940, media=True)
        if "<title>MEDIA-PASS</title>" not in result:
            raise AssertionError(("silent fixture seek or cleanup failed",
                                  re.findall("<title>(.*?)</title>",result)[:1]))
        widths = [390, 768, 1024, 1440]
        for width in widths:
            h = 940 if width >= 1024 else 1500
            result = exercise(browser, folder, framed(html, width, h), width, h)
            if f"<title>WIDTH-PASS {width} " not in result:
                raise AssertionError((width,re.findall("<title>(.*?)</title>",result)[:1]))
        for w, h in [(1440, 940), (390, 1750)]:
            exercise(browser, folder, framed(html, w, h), w, h, out / f"preview-{w}.png")
    report = dict(plan=manifest()["sha256"], channels=len(exports), scripted=len(examples),
                  widths=widths, media="generated 1 s silent PCM, seek only", playback=False)
    (out / "result.json").write_text(json.dumps(report, indent=2)+"\n", "utf8")
    print(json.dumps(report))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--browser", type=Path, required=True, help="installed Edge or Chromium executable")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    verify(args.browser.resolve(strict=True), args.out.resolve())
