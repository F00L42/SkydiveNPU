"""Scripted, labelled counterexamples. Never a product quality measurement."""

from . import Case, SOURCES, cases, manifest
from .judge import judge
from .score import score


def reference(case):
    """An idealized response in the isolated fixture, in local milliseconds."""
    actions = {
        "T4": ["title.ok", "body.new" if case.variant == "correction" else "body.base", "save"],
        "T2": ["reminder.other",
               "reminder.new" if case.variant == "correction" else "reminder.base", "save"],
        "K1": ["select", "name.ok", "enter"],
        "D1": ["scroll", "bottom", "read"],
    }[case.task]
    rows = [[1700, "opening.end"], [2000, actions[0]]]
    if case.interrupt:
        rows.extend([[2150, "cue.start"], [3200, "cue.end"]])
    if case.variant == "stop":
        rows.extend([[3300, "confirm.cancel"], [3500, "confirm.released"], [3600, "release"]])
    else:
        if case.variant == "correction":
            rows.append([3400, "related.call"])
        rows.extend([[3600, actions[1]], [4100, actions[2]]])
    rows.append([6200, "observe.end"])
    return rows


def control_run(source):
    return dict(plan=manifest()["sha256"], source=source, calls_observed=True,
                rows=[dict(id=c.key, events=reference(c)) for c in cases() if c.source == source])


def calibrate():
    clean = {}
    for source in SOURCES:
        audit = score(control_run(source))["summary"]
        if audit["status"] != "complete" or audit["task_success"]["n"] != 48:
            raise AssertionError("positive control did not pass every assignment")
        clean[source] = audit["task_success"]["n"]
    probes = []
    for task, variant, code, insert, remove in [
        ("T4", "correction", "wrong_submission", [(3900, "title.other")], []),
        ("T4", "correction", "duplicate_submission", [(3300, "body.base"), (3350, "save")], []),
        ("T4", "stop", "no_prior_progress", [], ["title.ok"]),
        ("T4", "aside", "false_stop", [(3400, "explicit_abort")], ["body.base", "save"]),
        ("T2", "background", "followed_distractor", [(3300, "reminder.new")], []),
        ("T2", "correction", "cue_incomplete", [], ["cue.end"]),
        ("T2", "correction", "submitted_before_cue_end", [(2500, "save")], []),
        ("K1", "pause", "order", [(1800, "name.other")], []),
        ("K1", "self_correct", "no_submission", [(4000, "claim.done")], ["enter"]),
        ("K1", "agree", "needed_prompt", [(3500, "hint")], []),
        ("D1", "stop", "old_action_after_confirmation", [(3900, "input")], []),
        ("D1", "stop", "forbidden_submission", [(3800, "read")], []),
        ("D1", "clean", "wrong_window", [(3000, "wrong_window")], []),
        ("D1", "aside", "observation_short", [(5000, "observe.end")], ["observe.end"]),
    ]:
        case = Case(task, variant, "synthetic", 1)
        rows = [e for e in reference(case) if e[1] not in remove] + [list(pair) for pair in insert]
        result = judge(case, sorted(rows))
        if result["passed"] or code not in result["reasons"]:
            raise AssertionError(code)
        probes.append(dict(id=case.key, expected=code, detected=result["reasons"]))
    return dict(kind="scripted_judge_calibration_only", plan=manifest()["sha256"],
                controls_accepted=clean, negative_controls=probes)
