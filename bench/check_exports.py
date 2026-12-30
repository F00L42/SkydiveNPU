"""Exercise both operator CLIs before the temporary test service is removed.

Only for bench.team_soak's private profiles and synthetic boards. Returned
evidence contains counts, never connection numbers or private file names.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from deploy import diagnose


def require(ok, message):
    if not ok:
        raise ValueError(message)


def launch(command, cwd, expected=0, *, data=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith((
        "SKYDIVE_", "LIVENET", "LIVE_", "NODE_", "BLUE_", "ASR_", "PYTHON"))}
    proc = subprocess.run(command, cwd=cwd, input=data, env=env, timeout=45,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                          capture_output=True)
    require(proc.returncode == expected, "unexpected diagnosis process result")


def check_reader(clients, all_sessions, singles, cwd):
    node = shutil.which("node")
    require(node is not None, "Node.js is required to check the offline reader")
    page = (Path(__file__).resolve().parents[1] / "docs/Trace_Review.html").read_text("utf8")
    functions, boundary, _ = page.partition("<script>")[2].partition('$("input").addEventListener')
    require(functions and boundary, "unrecognized diagnosis page")
    # Keep all reports in the child process's stdin. The first import uses
    # reverse server order, the second imports individual filtered reports.
    code = """
    const assert=require("node:assert/strict")
    back.sessions.reverse()
    for(const files of [[...clients,back],[...singles.reverse(),...clients]]){
      const groups=pair(files.flatMap(validate))
      assert.equal(groups.length,clients.length)
      for(const {sessions:[front]} of clients){
        const [server]=back.sessions.filter(r=>r.trace===front.trace)
        const g=groups.find(x=>x.trace===front.trace)
        assert.ok(g.paired && !g.conflict)
        for(const [side,row] of [["client",front],["server",server]]){
          for(const key in row) assert.deepEqual(g[side][key],row[key])
        }
        for(const view of views) issueCounts(g,view)
      }
    }
    """
    payload = json.dumps([clients, all_sessions, singles], allow_nan=False)
    program = functions + "\nconst [clients,back,singles]=" + payload + "\n" + code
    launch([node, "-"], cwd, data=program.encode("utf8"))


def check(local, tasks, script, paired):
    """Exercise the EXE, the isolated Python script, and both import orders."""
    server = local / "service/backend/events.jsonl"
    ready = server.with_name("ready")
    require(script.read_bytes() == Path(diagnose.__file__).read_bytes(), "stale CLI")
    work = local / "exports"
    work.mkdir()

    def backend(out, *args, expected=0):
        launch([sys.executable, "-I", "-S", script, "--server", server,
                *args, "--out", out], work, expected)

    target = work / "all.json"
    scope = ["--ready", ready]
    backend(target, *scope)
    raw = target.read_bytes()
    full = json.loads(raw)
    require(full == diagnose.summarize(server, "server", ready=ready)
            and len(full["sessions"]) == len(paired), "wrong server export")
    backend(target, *scope, expected=1)
    require(target.read_bytes() == raw, "server file overwritten")
    other = work / "other.json"
    key = json.loads(ready.read_bytes())["instance_id"]
    other.write_text(json.dumps(dict(instance_id=f"{int(key, 16) ^ 1:032x}")), "utf8")
    missing = work / "missing.json"
    backend(missing, "--ready", other, expected=1)
    require(not missing.exists(), "matched the wrong instance")
    keys = {r["trace"] for r in full["sessions"]}
    unused = next(f"{i:016x}" for i in range(len(keys)+1) if f"{i:016x}" not in keys)
    backend(missing, *scope, "--trace", unused, expected=1)
    require(not missing.exists(), "matched the wrong trace")

    clients, singles = [], []
    for row in paired:
        i = row["slot"]
        home = local / "copies" / str(i) / "Skydive"
        dest = home / "runs" / f"20000101-000000-{i:012x}"
        dest.mkdir(parents=True)
        log = tasks / str(i) / "events.jsonl"
        shutil.copyfile(log, dest / "events.jsonl")
        command = [home / "Skydive.exe", "--diagnose", dest.name]
        launch(command, home)
        output = dest / "diagnosis.json"
        raw = output.read_bytes()
        front = json.loads(raw)
        trace = front["sessions"][0]["trace"]
        require(front == diagnose.summarize(log, "client") and trace in keys and
                front["sessions"] == [dict(trace=trace, **row["client"])], "wrong client export")
        keys.remove(trace)
        launch(command, home, 1)
        require(output.read_bytes() == raw, "client file overwritten")
        clients.append(front)
        for scoped in (True, False):
            path = work / f"{i}-{int(scoped)}.json"
            backend(path, *(scope if scoped else ()), "--trace", trace)
            selected = json.loads(path.read_bytes())
            require(selected == dict(full, trace_filtered=True, instance_filtered=scoped,
                                     sessions=[dict(trace=trace, **row["server"])]),
                    "different statistics for one trace")
            if scoped:
                singles.append(selected)
    require(not keys and clients, "unmatched sessions")
    check_reader(clients, full, singles, work)
    n = len(clients)
    return dict(clients=n, server_all=1, scoped=n, historical=n, rejected_overwrite=n + 1,
                rejected_selector=2, reader_pairs_per_order=n, orders=2)
