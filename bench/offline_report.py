"""Collect only validated offline measurements for the Windows comparison.

This is an evidence export for one repeatable protocol, not production log
ingestion. Raw text, machine names, event logs, paths, identifiers, templates,
credentials and screenshots of the user's desktop do not belong in it.
"""
from __future__ import annotations

import argparse
import base64
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import tempfile
import zipfile

from . import turn_trace
from .concurrent import distribution
from .offline_compare import BASE
from deploy import release

WIDTHS = (1, 2, 4, 6, 8)
SCALES = (100, 125, 150, 175, 200, 225, 250, 300)
AREAS = {"ui-release": (3840, 2100), "ui-laptop-release": (1366, 728),
         "ui-small-release": (640, 480)}
WINDOWS = "Skydive-Windows-x64-team.zip"
ARCHIVE = "skydive-team-arm64.tar.gz"
UI = ("keyboard", "strip-step", "strip-listening", "strip-opening", "strip-queued", "strip-stopped",
      "annotation", "queue", "expanded", "paused", "answer", "working")
SCENES = ("demo-answer", "demo-note", "demo-guard")
PAIRS = tuple(f"{v}-{s}-{kind}" for s in (100, 150, 200)
              for kind in ("guard", "note") for v in ("old", "new"))
CHECKS = ("all_tasks", "speech", "exact_rounds", "sustained", "connections", "ordered",
          "balanced", "capacity", "no_failures", "paired")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def numbers(row, fields, *, negative=False):
    take = {}
    for k in fields.split():
        n = row[k]
        require(type(n) in (int, float) and math.isfinite(n) and (negative or n >= 0),
                f"invalid measurement: {k}")
        take[k] = n
    return take


def sample(row, count, keys="n median p95"):
    out = numbers(row, keys)
    require(out["n"] == count and count > 0, "incomplete sample")
    return out


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def packages(folder):
    # Read only fixed paths, never open filenames supplied by a manifest.
    result = {name: digest(folder/name) for name in (WINDOWS, ARCHIVE, "KIT-SHA256SUMS")}
    lines = (folder/"KIT-SHA256SUMS").read_text("utf-8").splitlines()
    for name in (WINDOWS, ARCHIVE):
        require([s for s in lines if s.endswith("  "+name)] == [result[name]+"  "+name],
                "package differs from KIT-SHA256SUMS")
    with zipfile.ZipFile(folder/WINDOWS) as z:
        with z.open(release.TRANSPORT) as stream:
            result["livenet.dll"] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def screen_metrics(get, client_hash):
    demo = get("release-demo")
    require(demo["client_sha256"] == client_hash and demo["exit_code"] == 0
            and not demo["input_desktop"] and all(demo[k] is True for k in
            ("private_desktop", "same_foreground", "correct_title", "no_run_or_profile_created")),
            "portable demo failed or mismatched")
    report = dict(demo=numbers(demo, "startup_ms exit_code"), areas=[], comparisons=[])
    second = demo["dedicated"]
    require(second["exit_code"] == 0 and second["input_desktop"] is False
            and second["correct_title"] is True and second["same_foreground"] is True,
            "dedicated demo failed")
    report["dedicated"] = numbers(second, "startup_ms exit_code")
    for key, (w, h) in AREAS.items():
        r = get(key+"/report")
        require(r["work_area_override"] == [w, h] and r["same_foreground"] is True
                and [a["requested"] for a in r["results"]] == list(SCALES), "UI coverage")
        out = dict(width=w, height=h, rows=[])
        for a in r["results"]:
            n = numbers(a, "requested scale dpi guards notes strip_states speech_deltas")
            n["states"] = len(set(a["states"]))
            n.update(numbers(a["notice"], "required available"))
            require(n["states"] >= 26 and set(UI+SCENES) <= set(a["states"])
                    and n["notes"] >= 20 and n["guards"] >= 11
                    and n["strip_states"] >= 9 and n["speech_deltas"] >= 120
                    and n["required"] <= n["available"], "UI regression")
            n["windows"] = {k: numbers(a["variants"][k], "height available")
                            for k in ("relay", "demo", "service")}
            n["journey"] = numbers(a["variants"]["demo"], "transitions callbacks cancelled")
            n["examples"] = numbers(a["variants"]["demo"], "scenes sample_positions")
            require(n["examples"] == dict(scenes=3, sample_positions=5), "incomplete example tour")
            n["draft"] = numbers(a["draft"], "requests duplicate stale retained")
            require(n["journey"] == dict(transitions=18, callbacks=9, cancelled=13)
                    and n["draft"] == dict(requests=3, duplicate=0, stale=0, retained=3),
                    "incomplete demo or editing journey")
            require(all(v["height"] <= v["available"] <= h for v in n["windows"].values()),
                    "variant overflow")
            out["rows"].append(n)
        report["areas"].append(out)
        if key == "ui-release":
            native = r["native"]
            require(all(native[k]["affinity"] == "0x11" and native[k]["same_foreground"] is True
                        for k in ("strip", "drawing", "dismiss")), "capture protection")
            report["native_placements"] = len(native["offscreen_moves"])
            require(report["native_placements"] >= 24, "missing placement checks")
            report["strip_hits"] = numbers(native["strip_hits"], "scales states controls padding corners")
            require(report["strip_hits"] == dict(scales=8, states=120, controls=432, padding=160, corners=240),
                    "incomplete native strip hit tests")
            report["strip_rounding"] = numbers(native["strip_rounding"], "scales states stationary queue_numbers")
            require(report["strip_rounding"] == dict(scales=241, states=9640, stationary=482, queue_numbers=1928),
                    "incomplete strip rounding sweep")
            report["text"] = numbers(native["text"], "scales samples fonts labels notes")
            require(report["text"] == dict(scales=18, samples=20, fonts=4, labels=1440, notes=1080),
                    "incomplete text stress sweep")
            report["tk"] = version(r["results"][0]["tk"])
    layout = get("paired/layout")
    require(layout["baseline"] == BASE, "unknown comparison revision")
    for a in layout["rows"]:
        b = numbers(a, "requested effective notice available required displayed")
        b["version"] = a["version"]
        rect = a["note_bbox"]
        area = a["area"]
        require(len(rect) == 4 and len(area) == 2 and all(type(x) is int for x in rect+area),
                "invalid geometry")
        x, y, right, bottom = rect
        b.update(note_bbox=rect, area=area, fits=0 <= x < right <= area[0] and
                 0 <= y < bottom <= area[1] and b["notice"] <= b["available"]
                 and b["required"] <= b["displayed"])
        require(b["version"] in ("old", "new") and b["fits"] == (b["version"] == "new"),
                "unexpected before/after result, check reproduction")
        report["comparisons"].append(b)
    require([(r["requested"], r["version"]) for r in report["comparisons"]] ==
            [(s, v) for s in (100, 150, 200) for v in ("old", "new")], "missing UI pair")
    return report


def version(s):
    require(isinstance(s, str) and re.fullmatch(r"\d+(\.\d+){1,3}(\+cpu)?", s), "version")
    return s


def microphone(data, version):
    require(data["repeat"] == 24 and data["stall_ms"] == 160, "mic stall parameters")
    mic = {}
    for case in ("open-pause", "start-pause", "reset-pause", "open-text"):
        row = data["results"][case]
        item = numbers(row, "driver_starts responded_while_blocked")
        for key in ("held_ms", "response_ms"):
            item[key] = sample(row[key], 24, "n median p95 worst")
        require(item["held_ms"]["median"] >= 150 and item["driver_starts"] <= 24
                and item["responded_while_blocked"] == (24 if version == "new" else 0),
                "unexpected stall response")
        if case == "open-pause":
            require(item["driver_starts"] == (0 if version == "new" else 24),
                    "microphone started after cancellation")
        mic[case] = item
    return mic


def paths(get, v):
    log, control, ingress = [get(f"paired/{kind}-{v}") for kind in ("log", "control", "ingress")]
    require(log["same_foreground"] and log["repeat"] == 32, "log harness")
    rows = [dict(reading=r["reading"], **numbers(r, "length start end bottom_visible mean_ms p95_ms"))
            for r in log["results"]]
    require([(r["length"], r["reading"]) for r in rows] ==
            [(n, flag) for n in (12, 250, 1500, 4096) for flag in (False, True)], "log coverage")
    if v == "new":
        require(all((r["start"] == r["end"] if r["reading"] else r["bottom_visible"] == 32)
                    for r in rows), "log anchor")
    times = {k: sample(control["times_ms"][k], count, "n median p95 worst") for k, count in
             (("send_text", 480), ("stop_drop", 240), ("pause_drop", 240),
              ("stop_ctrl", 240), ("pause_ctrl", 240))}
    idle = {k: numbers(control[k], "duration_s session_iterations frames pings desktop_checks")
            for k in ("shared_idle", "paused")}
    require(idle["paused"]["frames"] == 0, "capture while paused")
    cases = []
    for r in ingress["scenarios"]:
        one = numbers(r, "clients frames")
        require(r["dedicated"] is (v == "new") and one["frames"] == (one["clients"]-1)*120,
                "incomplete ingress")
        for k in ("retired_ms", "burst_complete_ms", "timer_late_ms", "frame_available_ms"):
            one[k] = sample(r[k], one["frames"] if k == "frame_available_ms" else 120,
                            "n mean p50 p95 max")
        cases.append(dict(profile=r["profile"], **one))
    require([(r["clients"], r["profile"]) for r in cases] ==
            [(n, p) for n in (4, 8, 16) for p in ("empty", "tiles", "burst")], "ingress coverage")
    gesture = get(f"paired/gesture-{v}")
    require(gesture["repeat"] == 32 and gesture["exact_events"] is True, "incomplete cursor replay")
    gestures = {k: sample(gesture["results"][k], 32, "n median p95 worst")
                for k in ("click", "double", "triple", "drag", "drag_stop", "drag_takeover")}
    return dict(log=rows, times_ms=times, ingress=cases, mic=microphone(get(f"paired/mic-{v}"), v),
                gestures=gestures, **idle)


def cost(get):
    px, audio = get("pixels-final"), get("audio-final")
    env = {k: version(px[k]) for k in ("python", "numpy", "pillow")}
    env.update(numbers(get("paired/ingress-new"), "logical_cpus default_workers"))
    check = numbers(px["random_check"], "seed trials partial_compared fallback")
    require(px["exact_payload_pixels_guard_and_receipts"] is True and check["trials"] == 10000
            and check["partial_compared"] + check["fallback"] == check["trials"],
            "pixel equivalence")
    sizes = ("1024x576", "1280x736", "1920x1088")
    groups = px["groups"]
    require([(r["source"], "x".join(map(str, r["size"])), r["checked"]) for r in groups] ==
            [(f"ep{i}", s, 200) for s in sizes for i in range(3)] +
            [(f, "1280x736", 120) for f in ("idle-4k", "caret-4k")], "pixel coverage")
    pixels = {}
    for size in (*sizes, "idle-4k", "caret-4k"):
        synthetic = size.endswith("-4k")
        r = next(g for g in groups if g["source"] == size) if synthetic else px["recordings"][size]
        stats = numbers(r, "timed")
        require(stats["timed"] == (115 if synthetic else 600), "pixel timing")
        for k in ("baseline", "current"):
            stats[k] = numbers(r[k]["total"] if synthetic else r[k], "mean p50 p95")
        pixels[size] = stats
    dispatch = {}
    for k in ("polling", "event"):
        r = audio[k]
        require(not r["failed"] and r["chunks"] == 1200, "incomplete audio")
        dispatch[k] = dict(**numbers(r, "chunks waits"),
                           dispatch_ms=numbers(r["dispatch_ms"], "median p95 max"))
    tls = {}
    for k in ("old", "new", "old-client", "old-gateway"):
        tls[k] = []
        for r in get(f"paired/gateway-{k}")["results"]:
            rec = numbers(r, "width rounds sessions tls_connections")
            require(rec["sessions"] == rec["rounds"]*rec["width"] == 80 and
                    rec["tls_connections"] == (80 if k == "new" else 160), "handshake counts")
            tls[k].append(dict(**rec, through_hello_ms=sample(r["through_hello_ms"], 80),
                               upgrade_ms=sample(r["upgrade_ms"], 80)))
        require([r["width"] for r in tls[k]] == [1, 8], "gateway coverage")
    return dict(environment=env, exact=sum(r["checked"] for r in groups),
                random_check=check, pixels=pixels, audio=dispatch, tls=tls,
                old=paths(get, "old"), new=paths(get, "new"))


def voice(get):
    result = dict(rows=[])
    for name, widths, delay in (("asr-delivery-1", [1, 2, 4, 8], 2),
                                ("asr-delivery-busy", [6, 12, 16], 15)):
        r = get(name)
        settings = dict(silero=version(r["silero"]), torch=version(r["torch"]),
                        **numbers(r, "vad_threshold vad_start_frames silence_ms"))
        require(settings == result.setdefault("settings", settings) and r["passed"] is True
                and [t["streams"] for t in r["trials"]] == widths and
                r["simulated_chunk_ms"] == delay, "VAD configuration")
        for t in r["trials"]:
            row = numbers(t, "streams cases matched chunks finals elapsed_s last_wave selector_errors")
            require(row["cases"] == row["matched"] == len(t["outcomes"]) == 100
                    and row["chunks"] == r["reference_chunks"] and row["selector_errors"] == 0
                    and row["finals"] == r["reference_finals"] == 100
                    and all(w["match"] is True for w in t["outcomes"]), "VAD delivery")
            result["rows"].append(dict(**row, delay_ms=delay))
    return result


def cancellations(r):
    totals = Counter()
    spec = Counter()
    for t in r["trials"]:
        fields = numbers(t, "holders withdrawn corrections expired late_packets resumed mixed "
                            "acquire release leaks fifo_errors")
        width = t["clients"]
        kind = t["scenario"]
        spec[width, kind] += 1
        timed = kind == "timeout"
        stopped = width if timed else 4 + (width - 4)//2
        require(fields["holders"] == t["peak"] == 4 and fields["leaks"] == fields["fifo_errors"] == 0
                and fields["resumed"] == fields["mixed"] == width
                and fields["withdrawn"] == fields["corrections"] == (0 if timed else stopped-4)
                and fields["expired"] == (width-4 if timed else 0)
                and fields["acquire"] == fields["release"] > 0
                and fields["late_packets"] > 0, "cancel lifecycle")
        sample(t["stop_to_retired_ms"], stopped, "n p50 p95")
        sample(t["stop_to_release_ms"], stopped, "n p50 p95")
        sample(t["stop_to_ctrl_ms"], stopped, "n p50 p95")
        totals.update(fields)
        totals.update(stopped=stopped, trials=1)
    require(spec == {(n, s): reps for n in (8, 16)
                     for s, reps in (("cancel", 24), ("timeout", 1))}, "cancel coverage")
    return dict(totals)


def frames(r):
    """Same release code either side of the worker boundary, never a git comparison."""
    require(r["repeat"] == 24 and r["stall_ms"] == 160, "frame trial configuration")
    variants = {}
    cases = {f"{op}-{event}" for op in ("capture", "encode", "resize", "compress")
             for event in ("stop", "pause", "takeover")}
    for name in ("inline", "worker"):
        require(set(r[name]) == cases, "missing active-frame case")
        cases_out = variants[name] = {}
        for case, item in r[name].items():
            counts = numbers(item, "responded_while_blocked interrupted_during_operation published_before_stop")
            require(counts["interrupted_during_operation"] == 24
                    and counts["responded_while_blocked"] == (24 if name == "worker" else 0)
                    and counts["published_before_stop"] == 0, "late frame or missed interruption")
            times = {k: sample(item[k], 24, "n median p95 worst") for k in ("drop_ms", "stop_ms", "held_ms")}
            require(all(v["median"] <= v["p95"] <= v["worst"] for v in times.values())
                    and times["drop_ms"]["p95"] <= times["stop_ms"]["p95"], "active frame timing")
            cases_out[case] = dict(**times, **counts)
    d = r["delivery"]
    expected = {"1280x736": (15, 585), "idle-4k": (5, 115), "caret-4k": (5, 115)}
    require(d["exact_payload_rgb_guard_receipts"] is True and d["repeat"] == 5
            and [x["group"] for x in d["rows"]] == list(expected), "paired frame workloads")
    comparisons = {}
    for item in d["rows"]:
        group = item["group"]
        require(item["checked"] == sum(expected[group]), "incomplete paired comparison")
        out = comparisons[group] = dict(checked=item["checked"])
        for section, count in zip(("cold", "steady"), expected[group]):
            m = item[section]
            require(m["n"] == count, "incomplete delivery sample")
            out[section] = dict(n=count, **numbers(m, "median_paired_ms", negative=True),
                                **{k: numbers(m[k], "mean p50 p95") for k in ("serial", "worker")})
    return dict(**variants, delivery=comparisons)


def smoke(r, client_hash):
    require(r["base_sha256"] == client_hash and r["ninth_check"] == "busy", "smoke package")
    results = {}
    cover = dict(text=(18, 0), voice=(18, 18), mixed=(12, 6), stop_text=(5, 0),
                 stop_voice=(5, 5), switch_to_B=(6, 6), return_to_A=(6, 0), eight=(8, 8))
    require(set(cover) == set(r["scenarios"]), "smoke coverage")
    for name, (tasks, heard) in cover.items():
        s = r["scenarios"][name]
        count = numbers(s, "clients rounds expected complete correct missing failed wrong duplicate "
                           "transcripts matched stopped")
        require(s["expected"] == s["complete"] == s["correct"] == tasks
                and s["matched"] == s["transcripts"] == heard
                and s["missing"] == s["failed"] == s["wrong"] == s["duplicate"] == 0
                and s["stopped"] == int(name.startswith("stop_")), "smoke counts")
        if s["stopped"]:
            count["stop_ack_ms"] = sample(s["stop_ack_ms"], 1)
            require(s["steps_after_stop"] == 0, "action after stop")
            count["steps_after_stop"] = 0
        for site in ("A", "B"):
            if s[site]:
                state = s[site]
                count[site] = numbers(state, "connections sessions turns max_active timeouts")
                require(state["fifo"] is True and state["timeouts"] == 0
                        and state["max_active"] <= 4, "smoke server")
        require(("B" in count) == (name == "switch_to_B"), "unexpected site")
        results[name] = count
    silence = numbers(r["silence"], "silent_streams silent_turns correct")
    require(silence == dict(silent_streams=4, silent_turns=0, correct=2), "silence trial")
    return dict(scenarios=results, silence=silence, ninth="busy")


def resources(rows, width, rounds):
    expected = sorted({1, rounds, *range(20, rounds+1, 20)})
    require([r["round"] for r in rows] == expected, "missing process samples")
    result = []
    for row in rows:
        require(len(row["clients"]) == width, "process sampling")
        fields = "private_mib rss_mib handles"
        sample_clients = [numbers(p, fields) for p in row["clients"]]
        totals = {k: round(sum(c[k] for c in sample_clients), 2) for k in fields.split()}
        result.append(dict(**numbers(row, "round elapsed_s"), clients_total=totals,
                           gateway=numbers(row["processes"]["deploy.gateway"], fields),
                           replay=numbers(row["processes"]["bench.team_replay"], fields)))
    return result


def trial(r, client_hash, width, *, long=False):
    from .team_soak import verify

    rounds = 540 if long else 12
    total = width*rounds
    goals = dict(clients=width, rounds=rounds, min_steps=500 if long else 12,
                 min_minutes=30 if long else 0)
    require(r["base_sha256"] == client_hash and r["goals"] == goals, "client or protocol mismatch")
    require(r["passed"] is True and all(r["checks"][k] is True for k in CHECKS),
            "matrix checks failed")
    workers = sum(a.get("frame_worker") is True for a in r["slots"])
    require(workers == width, "capture workers not started or joined")
    t, s = r["trial"], r["server"]
    require(all(verify(s, r["slots"], t, goals).values()) and t["mode"] == "rotate"
            and t["complete"] == total and t["exit_codes"] == [0]*width
            and not t["failed"], "inconsistent trial")
    pairs = r["paired"]
    require([p["slot"] for p in pairs] == list(range(1, width+1))
            and all(p["client"]["closed"] and p["server"]["closed"]
                    and p["client"]["counts"]["real_steps"] == rounds
                    and p["server"]["counts"]["did"] == 2*rounds for p in pairs),
            "unmatched diagnosis")
    modes = {}
    for name in ("text", "wav"):
        m = t["by_mode"][name]
        row = numbers(m, "expected complete correct missing")
        require(row["expected"] == row["complete"] == row["correct"] == total//2
                and row["missing"] == 0, "incomplete task class")
        for k in ("first_action_ms", "first_action_from_start_ms", "done_ms", "heard_ms"):
            if name == "wav" or k != "heard_ms":
                row[k] = sample(m["timing"][k], total//2)
        modes[name] = row
    server = numbers(s, "max_active max_pending max_model_wait_ms leaked fifo_violations "
                         "nonmonotonic_grants lifecycle_errors")
    events = numbers(s["events"], "connect disconnect frame model_enter model_acquire action "
                                 "model_release did asr_chunk heard")
    for k in ("model_wait_ms", "simulated_hold_ms", "asr_queue_ms", "simulated_asr_ms",
              "changed_packet_decode_ms"):
        # A full refresh or resync can change how many packets carry pixels.
        count = events["asr_chunk"] if "asr" in k else total*2
        if k == "changed_packet_decode_ms":
            count = s[k]["n"]
        server[k] = sample(s[k], count)
    return dict(**numbers(r, "elapsed_s"), **numbers(t, "correct matched"),
                clients=width, rounds=rounds, modes=modes, paired=len(pairs), frame_workers=workers, server=server,
                events=events, observations=resources(r["samples"], width, rounds),
                min_active_s=min(numbers(a, "span_s")["span_s"] for a in r["slots"]))


def replies(get):
    from .turn_order import cases, VERSIONS

    result = {}
    for version, baseline in VERSIONS.items():
        data = get("reply-"+version)
        require(data["schema"] == "windows-reply-order-v1" and
                all(data[p] == (BASE if baseline in (p, "both") else "working")
                    for p in ("client", "server")),
                "unexpected reply test source")
        rows = data["rows"]
        dimensions = [(r["track"], r["ending"], r["edge"], r["delivery"], r["utterances"]) for r in rows]
        require(dimensions == list(cases()) and len(rows) == data["total"] == 240,
                "incomplete reply order matrix")
        out = result[version] = {}
        for row in rows:
            c = Counter(row["counts"])
            require(row["settled"] is True and row["matched"] is True and
                    c["heard"] == row["utterances"] and c["stop"] == 0 and
                    all(type(count) is int and count >= 0 for count in c.values()),
                    "unmatched utterance or interrupted test")
            ok = (row["complete"] is True and c["new"] == c["click"] == 1
                  and not (c["stopped"] or c["guarded"] or c["late_old"]))
            require(ok is row["ok"], "reply outcome mismatch")
            stats = out.setdefault(row["track"], {}).setdefault(row["edge"], Counter())
            stats.update(total=1, passed=int(ok), late_old=c["late_old"],
                         clicked_once=int(c["click"] == 1), new_once=int(c["new"] == 1))
        totals = Counter()
        for track in out.values():
            for stats in track.values():
                totals.update(stats)
        require(all(data[k] == v for k, v in totals.items())
                and data["stops"] == 0 and data["matched"] == data["settled"] == 240,
                "reply counts disagree")
        if version in ("old", "new"):
            require((totals["passed"] == 240) == (version == "new"), "unexpected reply regression")
    return result


def speed(data):
    modes = ("deliberate", "balanced", "fast")
    names = ("click", "double", "triple", "drag", "drag_stop", "drag_takeover", "shortcut", "text")
    require(data["schema"] == "windows-action-speed-v1" and data["repeat"] == 32 and
            data["units"] == "ms" and data["exact_events"] is True and data["synthetic"] is True and
            set(data["samples"]) == set(modes), "incomplete local action speed verification")
    return {m: {k:sample(data["samples"][m][k], 32, "n median p95 worst") for k in names} for m in modes}


def collect(root, kit_dir=None):
    def get(key):
        return read(root/(key+".json"))

    kit = packages(kit_dir or root/"release")
    client_hash = kit[WINDOWS]

    def packaged(key):
        r = get(key+"/evidence")
        require(r.get("transport_sha256") == kit["livenet.dll"],
                f"Missing or different replay transport in {key}")
        return r

    return dict(schema="windows-offline-v1", baseline=BASE, packages=kit,
                ui=screen_metrics(get, client_hash), costs=cost(get),
                voice=voice(get), cancel=cancellations(get("cancel-extended")),
                smoke=smoke(packaged("release-smoke"), client_hash),
                matrix=[trial(packaged(f"release-matrix-{w}"), client_hash, w)
                        for w in WIDTHS],
                soak=trial(packaged("release-soak"), client_hash, 8, long=True),
                frames=frames(get("frames")), replies=replies(get), speed=speed(get("speed")),
                timeline=turn_trace.validate(packaged("release-matrix-8")["timeline"]))


def pictures_for(report):
    # Older exported summaries contain twelve panel images and twelve pairs.
    return UI+PAIRS+(SCENES if "speed" in report else ())


def render(report, pictures):
    require(report["schema"] == "windows-offline-v1", "unexpected schema")
    if "stability" in report:
        with_stability({"packages": report["packages"]}, report["stability"])
    if "timeline" in report:
        turn_trace.compare(report["timeline"], report["matrix"][-1])
    images = {}
    for name in pictures_for(report):
        image = (pictures/f"{name}.png").read_bytes()
        require(image.startswith(b"\x89PNG\r\n\x1a\n"), "expected a PNG snapshot")
        images[name] = "data:image/png;base64," + base64.b64encode(image).decode("ascii")
    page = Path(__file__).with_name("offline_report.html").read_text("utf-8")
    data = json.dumps(dict(report=report, images=images), allow_nan=False,
                      ensure_ascii=True, separators=(",", ":")).replace("<", r"\u003c")
    require(page.count("/*OFFLINE_DATA*/") == 1, "template")
    return page.replace("/*OFFLINE_DATA*/", data)


def with_stability(report, data):
    require(data["schema"] == "windows-stability-v1" and "stability" not in report and
            data["packages"] == report["packages"], "mismatched stability kit")
    links = data["links"]
    repeat = links["repeat"]
    require(type(repeat) is int and 2 <= repeat <= 20 and repeat % 2 == 0, "missing trials")
    scenarios = links["scenarios"]
    expected = {f"{k}-{n}": n for k in ("local", "delay") for n in (1, 4, 8)}
    expected.update({k: 8 for k in ("middle-8", "mixed-8", "stop-up", "stop-down")})
    total = 0
    require(scenarios.keys() == expected.keys(), "missing network profiles")
    for key, width in expected.items():
        record = scenarios[key]
        numbers(record, "max_skew_ms max_wait_ms")
        count = (7 if key.startswith("stop-") else width*4)*repeat
        total += count
        require(record["correct"] == count and record["clients"] == width, "incomplete scenario")
        if key.startswith("stop-"):
            require(len(record["stops"]) == repeat and all(s["receipts"] == 0
                    for s in record["stops"]), "unexpected stop effect")
            for stop in record["stops"]:
                t = numbers(stop, "stop_to_release_ms stop_to_ctrl_ms stop_to_retired_ms blocked_ms")
                require(t["stop_to_release_ms"] <= t["stop_to_ctrl_ms"] <= t["stop_to_retired_ms"]
                        and min(t["stop_to_retired_ms"], t["blocked_ms"]) >= 500
                        and type(stop["sent_actions"]) is int and stop["sent_actions"] in (0, 1),
                        "inconsistent stop record")
        else:
            for cohort, n in [("timing", count//2)] + (
                    [("first", repeat*2), ("peers", repeat*14)] if key in ("mixed-8", "middle-8") else []):
                for mode in ("text", "wav"):
                    for field in ("first_action_ms", "done_ms"):
                        sample(record[cohort][mode][field], n)
    recoveries = data["recoveries"]
    require(links["correct"] == total and links["stop_count"] == repeat*2 and
            recoveries["repeat"] == repeat and recoveries["clients"] == 40*repeat and
            recoveries["notified"] == 3*repeat and recoveries["late_action"] == 0 and
            recoveries["denied_revoked"] == recoveries["denied_closed"] == repeat and
            recoveries["peers_correct"] == 21*repeat and recoveries["reopened_correct"] == 16*repeat,
            "missing stability cases")
    for kind in ("active", "queued", "revoked"):
        rows = recoveries["samples"][kind]
        require(len(rows) == repeat, "missing recovery sample")
        fields = ["process_exit_ms", "disconnected_ms"]
        if kind == "active":
            fields.append("released_ms")
        for k in fields:
            require(distribution(numbers(r, k)[k] for r in rows) == recoveries["distributions"][kind][k],
                    "inconsistent recovery distribution")
    for k in ("previous", "current"):
        c = numbers(data["contention"][k], "read_ok read_denied published rename_denied")
        require(all(type(v) is int for v in c.values()) and c["read_ok"] + c["read_denied"] == 102400
                and c["published"] > 0 and c["published"] + c["rename_denied"] == 12800,
                "incomplete heartbeat contention test")
    return dict(report, stability=data)


def export(dest, report, *, runs=None, pictures=None):
    if dest.exists() or dest.is_symlink():
        raise FileExistsError("Choose a new report directory")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix="report-") as tmp:
        folder = Path(tmp)/"summary"
        gallery = folder/"ui"
        gallery.mkdir(parents=True)
        for name in pictures_for(report):
            if runs is not None:
                base = runs/"paired" if name in PAIRS else runs/"ui-release"/"150"
            else:
                base = pictures or Path("docs/evidence/ui")
            png = name+".png"
            shutil.copyfile(base/png, gallery/png)
        page = render(report, gallery)
        (folder/"offline-windows-v1.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n",
                                                     encoding="utf-8", newline="\n")
        (folder/"report.html").write_text(page, encoding="utf-8", newline="\n")
        folder.rename(dest)
    print(f"Rendered {dest/'report.html'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--runs", type=Path, help="protocol root documented in Offline_Results.md")
    source.add_argument("--data", type=Path, help="render a previously exported summary")
    parser.add_argument("--kit", type=Path, help="verified deploy.kit directory used for --runs")
    parser.add_argument("--pictures", type=Path, help="override the sibling ui folder with --data")
    parser.add_argument("--stability", type=Path, help="attach bench.stability results from the same kit")
    parser.add_argument("--out", required=True, type=Path, help="fresh directory")
    a = parser.parse_args()
    if (a.runs and a.pictures) or (a.data and a.kit):
        parser.error("Choose --runs [--kit] or --data [--pictures]")
    data = collect(a.runs, a.kit) if a.runs else read(a.data)
    if a.stability:
        data = with_stability(data, read(a.stability))
    export(a.out, data, runs=a.runs, pictures=a.pictures or (a.data.parent/"ui" if a.data else None))


if __name__ == "__main__":
    main()
