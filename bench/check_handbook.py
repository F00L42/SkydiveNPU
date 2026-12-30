"""Run the generated handbook in a blank, headless Edge profile."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile

from .check_practice import SIZES, frame
from .duplex.check_page import exercise


CHECK = r"""
(async()=>{
  function check(ok, message){if(!ok)throw Error(message)}
  const root=document.documentElement
  const width=()=>check(root.scrollWidth<=innerWidth+1,current+" overflow "+root.scrollWidth)
  await document.fonts.ready
  check(keys.length===10 && current==="home","home")
  check(Object.keys(pictures).length>=16,"pictures")
  check($("strip").naturalWidth>0,"strip")
  check(nodes(".report").every(n=>n.hidden!==hasReport),"report visibility")
  width()
  const first=Object.values(pages)[0].title
  $("find").click()
  $("query").value="Skydive-Demo.exe";search()
  check($("finder").open && $("hits").childElementCount>=2,"executable search")
  $("query").value="--diagnose";search()
  check($("hits").childElementCount>=2,"command search")
  for(const term of ["悬浮条 panel.py","client/panel.py 悬浮条","悬浮条 client\\PANEL.py"]){
    $("query").value=term;search()
    const first=$("hits").firstElementChild
    const section=library.find(item=>"#"+item.id===first?.hash)
    check(section?.paths.includes("client/panel.py") && first.textContent.includes("client/panel.py"),
          "referenced path before search instructions")
  }
  $("query").value="client\\PANEL.py 悬浮条";search()
  const result=$("hits").firstElementChild
  check(result && result.querySelector("mark") && result.textContent.includes("client/panel.py"),"path search")
  check($("hits").scrollWidth<=$("hits").clientWidth+1,"narrow query")
  const input=(el,key,composing=false)=>el.dispatchEvent(new KeyboardEvent(
    "keydown",{key,bubbles:true,cancelable:true,isComposing:composing}))
  input($("query"),"Enter",true)
  check(document.activeElement===$("query") && $("finder").open,"IME candidate selection")
  input($("query"),"ArrowDown")
  check(document.activeElement===result,"first search hit")
  input(result,"ArrowUp")
  check(document.activeElement===$("query"),"return to input")
  $("query").value="docs/Offline_Upgrade.md";search()
  check($("hits").firstElementChild?.hash==="#upgrade","manual by file name")
  input($("query"),"Enter")
  await new Promise(resolve=>setTimeout(resolve,40))
  check(!$("finder").open && current==="upgrade" && document.activeElement.id==="upgrade","jump")
  $("find").click()
  $("query").value="<img onerror=1>";search()
  check(!$("hits").querySelector("img"),"literal search")
  $("query").value="not-in-the-book-abcdefgh";search()
  check(!$("hits").childElementCount,"miss")
  $("finder").close()
  let count=0,pics=0,cmds=0,refs=0
  for(const key of keys){
    jump(key)
    check(current===key && anchors.length===pages[key].toc.length,key+" toc")
    check($("chapter").value===key && $("section").options.length===anchors.length,key+" nav")
    for(const [depth,id,text] of pages[key].toc){
      check($(id).textContent.trim()===text && targets.get(id)===key,key+" heading "+id)
      count++
    }
    for(const a of nodes("a",page)){
      const ref=a.getAttribute("href")
      check(ref[0]==="#" ? targets.has(ref.slice(1)) :
        (/^https:\/\//.test(ref)||["Trace_Review.html","Windows_Check.html"].includes(ref)) &&
        a.rel.includes("noopener"),key+" link "+ref)
    }
    for(const img of nodes("img",page)){
      if(!img.naturalWidth)await img.decode()
      check(img.naturalWidth>0,key+" image")
    }
    for(const p of nodes(".graphic",page)){
      p.click()
      check($("visual").open && $("shot").src.startsWith("data:image/png"),key+" expand")
      $("visual").close()
      pics++
    }
    for(const b of nodes("[data-path]",page)){
      b.click()
      check($("reference").open && $("path").textContent===b.dataset.path,key+" source path")
      $("reference").close()
      refs++
    }
    for(const pre of nodes("pre",page)){
      check(pre.parentElement.className==="snip" && pre.querySelector("code").textContent.length>0,key+" sample")
      check(pre.getBoundingClientRect().right<=innerWidth+1,key+" command overflow")
      check(getComputedStyle(pre).overflowX==="auto",key+" no command scroll")
      cmds++
    }
    for(const t of nodes(".wide",page)){
      check(t.getBoundingClientRect().right<=innerWidth+1,key+" table overflow")
      check(getComputedStyle(t).overflowX==="auto",key+" no table scroll")
    }
    width()
  }
  jump("upgrade")
  const pre=page.querySelector("pre")
  const sent=[]
  Object.defineProperty(navigator,"clipboard",{configurable:true,value:{
    async writeText(text){sent.push(text)}
  }})
  pre.parentElement.querySelector("button").click()
  await Promise.resolve()
  check(sent.length===1 && sent[0]===pre.textContent,"command copy")
  Object.defineProperty(navigator,"clipboard",{value:null})
  await copyText(pre.querySelector("code"),pre.parentElement.querySelector("button"))
  check(window.getSelection().toString().trim()===pre.textContent.trim(),"manual copy")
  window.getSelection().removeAllRanges()
  jump("home")
  check($("section").hidden && !$("home").hidden,"return")
  check(!performance.getEntriesByType("resource").length,"network")
  parent.document.title="PASS "+[innerWidth,innerHeight,count,pics,cmds,refs].join(" ")
})().catch(e=>{parent.document.title="FAIL "+e.message})
"""


def verify(browser, path, out):
    out.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((path.parent/"handbook-v1.json").read_bytes())
    expected_files = {"Guide.html", "Trace_Review.html", "Windows_Check.html"}
    if "report.html" in manifest["files"]:
        expected_files.update(("report.html", "Examples/clients.json", "Examples/server.json",
                               "Display_Review.html"))
    if set(manifest["files"]) != expected_files:
        raise ValueError("missing or unexpected handbook companion")
    for name in sorted(expected_files):
        if hashlib.sha256((path.parent/name).read_bytes()).hexdigest() != manifest["files"][name]:
            raise ValueError("handbook and companions must be the same build")
    counts = manifest["counts"]
    expected = [counts[k] for k in ("headings", "image", "commands", "repository")]
    markup = path.read_text("utf8")
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        folder = Path(tmp)
        for w, h in SIZES:
            page = exercise(browser, folder, frame(markup, w, h, CHECK), w, h, media=True)
            result = re.findall("<title>(.*?)</title>", page)[:1]
            want = "PASS " + " ".join(map(str, [w, h, *expected]))
            if result != [want]:
                raise AssertionError((w, h, result, want))
            print(w, h, "pass", flush=True)
        for name, w, h, script in (("home", 1440, 940, ""), ("mobile", 320, 844, ""),
                                   ("setup", 1366, 940, 'jump("upgrade")'),
                                   ("search", 820, 705, '$("find").click();$("query").value="排队";search()')):
            exercise(browser, folder, frame(markup, w, h, script), w, h, out/(name+".png"))
    result = dict(schema="handbook-check-v1", sizes=SIZES, counts=counts, files=manifest["files"])
    with (out/"result.json").open("x", encoding="utf8", newline="\n") as f:
        json.dump(result, f, indent=2)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path, required=True)
    parser.add_argument("--page", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    verify(args.browser.resolve(), args.page.resolve(), args.out.absolute())
