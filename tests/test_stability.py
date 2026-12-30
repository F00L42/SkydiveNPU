from dataclasses import asdict
import json
from pathlib import Path
from statistics import median

import pytest

from bench import offline_report as report
from bench import stability as s, team_links as links

DLL = "0" * 64
HASHES = {s.WINDOWS: "f" * 64, "livenet.dll": DLL}


def test_rebuild_published_totals_and_check_run_order():
    """Regenerate the aggregates and check the comparisons described in the handbook."""
    folder = Path(__file__).resolve().parents[1] / "docs/evidence"
    raw = report.read(folder / "windows-trials-v1.json")
    data = report.read(folder / "offline-stability-v1.json")
    primary = report.read(folder / "offline-windows-v1.json")
    report.with_stability(primary, data)
    packages = primary["packages"]
    assert data["links"] == s.links(raw["links"], packages, 10)
    assert data["recoveries"] == s.recoveries(raw["recoveries"], packages)
    assert data["contention"] == s.contention(raw["contention"])
    rows = raw["links"]["runs"]
    assert sum(r["clients"] for r in rows) == 580
    assert sum(r["tasks"]["matched"] for r in rows) == 840
    assert sum(r["tasks"]["correct"] for r in rows) == 1820

    def maxima(scenario, mode, metric):
        values = {}
        for r in rows:
            if r["scenario"] == scenario:
                samples = [t[metric] for t in r["samples"] if t["mode"] == mode and t["slot"] > 1]
                assert len(samples) == 14
                values[r["repetition"]] = max(samples)
        assert list(values) == list(range(1, 11))
        return values

    # Per repetition and modality the 7 peers produced 14 tasks. Nearest-rank
    # P95 is the maximum here, unlike the P95 pooled over 140 observations.
    for metric, mode, slower, typical in [
        ("first_action_ms", "text", 6, 3.47), ("first_action_ms", "wav", 0, -106.795),
        ("done_ms", "text", 4, -12.375), ("done_ms", "wav", 0, -123.20),
    ]:
        ref, trial_values = (maxima(k, mode, metric) for k in ("middle-8", "mixed-8"))
        delta = [trial_values[k] - ref[k] for k in ref]
        assert sum(x > 0 for x in delta) == slower
        assert median(delta) == pytest.approx(typical)


def server(clients, hits, voice, stopped=0):
    return dict(all_disconnected=True, clients=clients, lifecycle_errors=0, leaked=0,
                fifo_violations=0, max_active=min(clients, 4), max_model_wait_ms=650,
                events=dict(connect=clients, disconnect=clients, model_acquire=2*hits+stopped,
                            action=2*hits+stopped, model_enter=2*hits+stopped,
                            model_release=2*hits+stopped, did=2*hits, heard=voice))


def lane(profile, block=None):
    return dict(profile=asdict(profile),
                directions={side: dict(bytes=600, segments=2, max_depth=1, max_ms=17,
                                       delayed=int(side == block), max_blocked_ms=1200 if side == block else 0)
                            for side in ("up", "down")})


def run(name, rep=1):
    width, profile, blocked = links.SCENARIOS[name]
    count = 1 if blocked else 4
    total = 7 if blocked else width * 4
    voice = 0 if blocked else total // 2
    rows = []
    for slot in range(2 if blocked else 1, width+1):
        for n in range(1, count+1):
            wav = s.voice_round(slot, n)
            first = rep*300 + slot + n + (200 if wav else 0)
            rows.append(dict(round=n, slot=slot, ok=True, mode="wav" if wav else "text",
                             first_action_ms=first, done_ms=first+800, heard_ms=30 if wav else None,
                             first_action_from_start_ms=first+1))
    stopped = int(bool(blocked))
    data = dict(scenario=name, samples=rows, repetition=rep, passed=True, transport_sha256=DLL,
                rounds=count, frame_workers=width, clients=width, new_devices=width, profile=asdict(profile),
                timing=links.group_metrics(rows), server=server(width, total, voice, stopped),
                links={"first": lane(profile, blocked)},
                tasks=dict(correct=total, expected=total, transcripts=voice, matched=voice, stopped=stopped,
                           max_start_skew_ms=6, missing=0, wrong=0, failed=0, duplicate=0, steps_after_stop=0))
    if blocked or name in ("mixed-8", "middle-8"):
        data["links"]["peers"] = lane(links.MIDDLE)
    if blocked:
        data["interruption"] = dict(receipts=0, sent_actions=1, grants=1, delays=dict(
            stop_to_release_ms=.02, stop_to_ctrl_ms=.12, stop_to_retired_ms=1200))
    else:
        data.update(paired=width, checks={k: True for k in report.CHECKS if k != "paired"})
    return data


def trial():
    order = list(links.SCENARIOS)
    return dict(schema="windows-local-links-v1", base_sha256=HASHES[s.WINDOWS],
                passed=True, rounds=4, repeat=2, scenarios=order,
                runs=[run(k, i) for i in (1, 2) for k in (order if i == 1 else reversed(order))])


def recovery():
    srv = server(40, 37, 16)
    srv["events"].update(gateway_disconnect=3, model_cancel=1, model_acquire=75, model_release=75)
    disruptions = [dict(status=k, expected=8, interrupted=1, before_acquire=int(k == "active"),
                        after_acquire=0, after_did=0, after_action=0, cancelled=int(k == "queued"),
                        notices=1, peers_ok=7, process_exit_ms=12, disconnected_ms=120,
                        released_ms=3 if k == "active" else None) for k in ("active", "queued", "revoked")]
    return dict(ok=True, notified=True, devices=8, base_sha256=HASHES[s.WINDOWS], transport_sha256=DLL,
                revoked_probe="invalid_device", closed_invite_probe="invalid_invite",
                server=srv, disruptions=disruptions,
                recovery=[dict(stage="reopen-"+k, correct=8, matched=8) for k in ("active", "queued")])


def fixture():
    return dict(schema="windows-stability-v1", packages=HASHES, links=s.links(trial(), HASHES, 2),
                contention={k: dict(read_ok=102390, read_denied=10, published=12800, rename_denied=0)
                            for k in ("previous", "current")},
                recoveries=s.recoveries([recovery(), recovery()], HASHES))


@pytest.mark.parametrize("change", [
    lambda d: d["links"]["scenarios"]["mixed-8"].update(max_skew_ms=float("nan")),
    lambda d: d["links"]["scenarios"]["stop-up"]["stops"][0].update(sent_actions=2),
    lambda d: d["links"]["scenarios"]["stop-up"]["stops"][1].update(stop_to_retired_ms=0.11),
    lambda d: d["links"]["scenarios"]["stop-down"]["stops"][0].update(blocked_ms=0),
    lambda d: d["contention"]["previous"].update(read_ok=0),
    lambda d: d["contention"]["current"].update(rename_denied=1),
    lambda d: d["recoveries"]["samples"]["queued"].pop(),
    lambda d: d["recoveries"]["distributions"]["active"]["released_ms"].update(n=1),
    lambda d: d["recoveries"].update(peers_correct=41),
])
def test_export_rechecks_counts_and_recovery_times(change):
    data = fixture()
    change(data)
    with pytest.raises(ValueError):
        report.with_stability(dict(packages=HASHES), data)
    with pytest.raises(ValueError):
        report.render(dict(schema="windows-offline-v1", packages=HASHES, stability=data), None)


def test_pooled_not_averaged_percentiles_and_matched_controls():
    result = fixture()
    groups = result["links"]["scenarios"]
    assert result["links"]["correct"] == 364 and result["links"]["stop_count"] == 4
    assert groups["mixed-8"]["first"]["wav"]["first_action_ms"]["n"] == 4
    assert groups["mixed-8"]["peers"]["text"]["first_action_ms"]["n"] == 28
    assert groups["mixed-8"]["peers"]["text"]["first_action_ms"]["p95"] > 600
    assert groups["stop-up"]["correct"] == 14
    assert result["recoveries"]["clients"] == 80
    assert report.with_stability(dict(packages=HASHES), result)["stability"] == result
    with pytest.raises(ValueError):
        report.with_stability(dict(packages={}), result)
    groups["mixed-8"]["peers"]["text"]["first_action_ms"]["n"] -= 1
    with pytest.raises(ValueError):
        report.with_stability(dict(packages=HASHES), result)


@pytest.mark.parametrize("change", [
    lambda r: r["runs"].pop(),
    lambda r: r["runs"].reverse(),
    lambda r: r["runs"][0].update(transport_sha256="x"),
    lambda r: r["runs"][1]["samples"][1].update(mode="text"),
    lambda r: r["runs"][0]["samples"][0].update(first_action_ms=-1),
    lambda r: r["runs"][0]["samples"].pop(),
    lambda r: r["runs"][2]["server"].update(fifo_violations=1),
    lambda r: r["runs"][3]["server"]["events"].update(did=0),
    lambda r: r["runs"][4]["checks"].update(exact_rounds=False),
    lambda r: r["runs"][5].update(frame_workers=0),
    lambda r: r["runs"][6].update(new_devices=7),
    lambda r: r["runs"][7]["links"]["peers"]["profile"].update(one_way_ms=10),
    lambda r: r["runs"][8]["interruption"].update(receipts=1),
    lambda r: r["runs"][8]["interruption"]["delays"].update(stop_to_retired_ms=100),
    lambda r: r["runs"][9]["links"]["first"]["directions"]["down"].update(delayed=0),
    lambda r: r["runs"][9]["links"]["peers"]["directions"]["down"].update(delayed=1),
])
def test_do_not_mix_or_count_missing_trials(change):
    data = trial()
    change(data)
    with pytest.raises(ValueError):
        s.links(data, HASHES, 2)


@pytest.mark.parametrize("change", [
    lambda r: r.update(ok=False),
    lambda r: r.update(revoked_probe="ready"),
    lambda r: r["recovery"].pop(),
    lambda r: r["disruptions"][0].update(after_action=1),
    lambda r: r["disruptions"][1].update(after_acquire=1),
    lambda r: r["disruptions"][2].update(peers_ok=6),
    lambda r: r["server"]["events"].update(gateway_disconnect=2),
])
def test_denials_and_no_late_work(change):
    data = recovery()
    change(data)
    with pytest.raises(ValueError):
        s.recoveries([data], HASHES)


def test_numeric_allowlist_and_export():
    data = trial()
    data["runs"][0]["samples"][0]["secret"] = "unwanted"
    result = s.links(data, HASHES, 2)
    assert "unwanted" not in json.dumps(result)
    sample = run("delay-1")["samples"][0]
    assert "secret" not in links.samples([dict(rounds=[dict(**sample, stopped=False, secret="hidden")])])[0]
    assert links.samples([dict(rounds=[dict(stopped=True)])]) == []


def test_file_replace_budget():
    raw = dict(readers=8, iterations=3200, repeat=4, results=[
        dict(round=i, method=m, read_ok=25590, read_denied=10, published=2700, rename_denied=500)
        for i in range(1, 5) for m in ("previous", "current")])
    assert s.contention(raw)["current"]["read_denied"] == 40
    raw["results"][0]["published"] += 1
    with pytest.raises(ValueError):
        s.contention(raw)



def test_slots_are_distinct_and_credential_files_never_carry_over(tmp_path):
    import zipfile
    from contextlib import ExitStack

    base, site = tmp_path/"base.zip", tmp_path/"site.zip"
    member = "Skydive/.local/sites.json"
    with zipfile.ZipFile(base, "x") as archive:
        archive.writestr("Skydive/Skydive.exe", b"fixture")
        archive.writestr("Skydive/.local/ssh.example.json", b"{}")
    with zipfile.ZipFile(site, "x") as archive:
        archive.writestr(member, b"disposable")
    with links.installations(base, tmp_path, 2) as copies:
        assert not (copies/"1/Skydive/Skydive.exe").samefile(copies/"2/Skydive/Skydive.exe")
        with ExitStack() as stack:
            links.provision_slots(stack, site, copies, [1])
            first = copies/"1"/member
            assert first.read_bytes() == b"disposable" and not (copies/"2"/member).exists()
            with pytest.raises(FileExistsError):
                links.provision_slots(stack, site, copies, [1])
            assert first.exists()
        assert not first.exists()
        with ExitStack() as stack:
            links.provision_slots(stack, site, copies, [1, 2])
            assert first.exists() and (copies/"2"/member).exists()
    assert not copies.exists()
