"""Keep the standalone reader in sync with the file-only diagnosis utility."""
import json
from html.parser import HTMLParser
import os
import re
import shutil
import subprocess

import pytest

from bench import check_trace_review as reader
from deploy import diagnose


def test_no_service_or_storage():
    class OfflineReader(HTMLParser):
        def handle_starttag(self, tag, attrs):
            assert not {"src", "href", "action", "srcset"} & dict(attrs).keys()

    text = reader.PAGE.read_text("utf8")
    assert "default-src 'none'; connect-src 'none'" in text
    assert not re.search(r"(?i)https?:", text)
    OfflineReader().feed(text)
    script = text.partition("<script>")[2].partition("</script>")[0]
    assert script and all(op not in script for op in (
        "localStorage", "sessionStorage", "indexedDB", "document.cookie", "fetch(",
        "sendBeacon", "XMLHttpRequest", "innerHTML", "document.write", "eval(",
    ))
    assert "textContent" in script and "pagehide" in script


def test_pairing_fixture_generated_by_deploy_diagnose(tmp_path):
    *clients, backend = reader.examples(tmp_path)
    assert backend["instance_filtered"] and backend["malformed_rows_in_file"] == 1
    assert len(clients) == len(backend["sessions"]) == 17
    assert reader.SOURCE not in json.dumps([clients, backend])
    seen = set()
    for slot, (front, other) in enumerate(zip(clients, reversed(backend["sessions"])), 1):
        client, = front["sessions"]
        key = client["trace"]
        assert key == other["trace"] and key not in seen
        assert client["closed"] and other["closed"]
        assert client["metrics"]["submit_to_input_ms"]["p50"] == 100 + slot
        assert client["metrics"]["voice_to_input_ms"]["maximum"] == 200 + slot
        assert client["metrics"]["stop_to_retired_ms"]["p95"] == 115 - slot
        assert other["metrics"]["model_wait_ms"]["p95"] == slot
        assert other["unavailable"]["prompt_tokens"] == 1
        assert "prompt_tokens" not in other["metrics"]
        seen.add(key)


def javascript_statements(source):
    text = reader.PAGE.read_text("utf8")
    script = text.partition("<script>")[2].partition("</script>")[0]
    functions, boundary, _ = script.partition('$("input").addEventListener')
    assert functions and boundary
    return functions + "\n" + source


def run_local(js, value):
    node = shutil.which("node")
    if not node:
        pytest.skip("Optional Node.js check for the standalone browser logic")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_", "LIVE_", "SKYDIVE_"))}
    process = subprocess.run([node, "-"], input=(javascript_statements(
        "const input=" + json.dumps(value) + "\n" + js)).encode(), env=env,
        capture_output=True, timeout=30)
    assert process.returncode == 0, process.stderr[-700:]
    return json.loads(process.stdout)


def test_browser_vocabulary_matches_service():
    names = run_local("console.log(JSON.stringify(vocabulary))", {})
    extra = {
        "client": set(("handoff_not_ready superseded reject_focus reject_stale reject_blocked "
                       "reject_invalid reject_repeat reject_user same_pixels reused_rgb real_steps "
                       "say_with_input heard_with_input").split()),
        "server": {"asr_final"},
    }
    extra_fields = {
        "client": set(("changed_capture_ms changed_encode_ms voice_to_heard_ms submit_to_say_ms "
                       "frame_to_input_ms dispatch_ms say_to_input_ms heard_to_input_ms voice_to_input_ms "
                       "submit_to_input_ms stop_to_release_ms stop_to_ctrl_ms stop_to_retired_ms").split()),
        "server": {"changed_rx_decode_ms"},
    }
    for side, events in [("client", diagnose.CLIENT), ("server", diagnose.SERVER)]:
        assert set(names[side]["event"]) == events | extra[side]
        fields = {key for mapping in diagnose.FIELDS[side].values() for key in mapping.values()}
        assert set(names[side]["metric"]) == fields | extra_fields[side] | {"changed_bytes"}


def test_unordered_pairing_collisions_and_missing(tmp_path):
    result = run_local("""
    const rows=input.flatMap(validate)
    const joined=pair(rows)
    const ambiguous=pair([...rows,rows[0]])
    const unlinked=pair(rows.map(r=>({...r,trace:null})))
    const ranked=key=>fleetRows(joined,key,"p95").map(row=>row.id)
    const mismatch=joined.filter((g,i)=>!g.paired || g.client.trace!==g.server.trace ||
      g.server.metrics.model_wait_ms.p95!==i+1)
    const cases=exampleReports().flatMap(validate)
    const summaries=pair(cases).map(g=>views.map(view=>issueCounts(g,view).warn))
    console.log(JSON.stringify([joined.length,mismatch.length,ambiguous.length,
      ambiguous.filter(g=>g.conflict && !g.paired).length,unlinked.filter(g=>!g.paired).length,
      ranked("model_wait_ms"),ranked("stop_to_retired_ms"),summaries]))
    """, reader.examples(tmp_path))
    assert result == [17, 0, 19, 3, 34, list(range(16, -1, -1)), list(range(17)),
                      [[False] * 5, [True] * 5]]


def test_replay_matches_the_192_recorded_turns():
    from bench import handbook

    evidence = reader.PAGE.parent / "evidence"
    timeline = json.loads((evidence / "offline-windows-v1.json").read_bytes())["timeline"]
    rows = handbook.trace_files(evidence, timeline)
    # A stale session file or an edited report must not ship as an example pair.
    timeline[0][0]["turns"][0]["wait_ms"] = 6500000
    with pytest.raises(ValueError, match="different request timings"):
        handbook.trace_files(evidence, timeline)
    clients, server = (json.loads(rows["Examples/" + n]) for n in ("clients.json", "server.json"))
    result = run_local("""
    const joined=pair(input.flatMap(validate))
    console.log(JSON.stringify(joined.map(g=>[
      g.paired,g.client.trace,g.server.trace,g.server.metrics.model_wait_ms,
      g.client.metrics.voice_to_input_ms
    ])))
    """, [clients, server])
    assert result == [
        [True, c["trace"], s["trace"], s["metrics"]["model_wait_ms"], c["metrics"]["voice_to_input_ms"]]
        for c, s in zip(clients["sessions"], reversed(server["sessions"]), strict=True)
    ]


def test_operator_reader_imports_both_orders_and_rejects_wrong_pair(tmp_path):
    from bench import check_exports

    if not shutil.which("node"):
        pytest.skip("Optional Node.js check for the standalone browser logic")
    *clients, server = reader.examples(tmp_path, 3)
    singles = [dict(server, trace_filtered=True, sessions=[row]) for row in reversed(server["sessions"])]
    check_exports.check_reader(clients, server, singles, tmp_path)
    singles[0] = singles[1]
    with pytest.raises(ValueError, match="process result"):
        check_exports.check_reader(clients, server, singles, tmp_path)


def test_reject_raw_or_inconsistent_rows(tmp_path):
    result = run_local("""
    const variants=[
      d=>d.sessions[0].trace="z".repeat(16),
      d=>d.sessions[0].trace="a".repeat(16)+"\\n",
      d=>d.sessions[0].counts.open=2,
      d=>d.sessions[0].counts.secret=1,
      d=>d.sessions[0].metrics.rtt_ms={n:2,p50:0,p95:2,maximum:3},
      d=>d.sessions[0].metrics.rtt_ms={n:1,p50:1,p95:2,maximum:2},
      d=>d.sessions[0].metrics.rtt_ms={n:20,p50:1,p95:2,maximum:Infinity},
      d=>d.sessions[0].metrics.rtt_ms={n:4,p50:NaN,p95:3,maximum:3},
      d=>d.sessions[0].closed=1,
      d=>d.sessions[0].counts.step=-1,
      d=>d.sessions[0].unavailable.rtt_ms="2",
      d=>d.sessions[0].raw="text",
      d=>d.sessions[0].metrics=Object.assign([],d.sessions[0].metrics),
      d=>d.sessions[0].counts=JSON.parse('{"__proto__":1}'),
      d=>d.sessions=[null],
      d=>d.sessions=Array(2049).fill(d.sessions[0]),
      d=>d.side="server",
      d=>d.side="constructor",
      d=>d.schema=true,
      d=>d.sessions[0].metrics.capture_ms.p95="0"
    ]
    const accepted=[]
    for (const [i,mutate] of variants.entries()) {
      const copy=JSON.parse(JSON.stringify(input))
      mutate(copy)
      try { validate(copy);accepted.push(i) } catch {}
    }
    console.log(JSON.stringify({total:variants.length,accepted}))
    """, reader.examples(tmp_path, 1)[0])
    assert result == {"total": 20, "accepted": []}
