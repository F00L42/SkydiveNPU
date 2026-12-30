"""Catch stale input, an early grant or a lost completion on the actual TEAM paths."""
import json

import pytest

from bench import cancel_lab


def test_control_barriers_and_late_arrival(tmp_path):
    out = tmp_path / "trial.json"
    cancel_lab.run(out, [8], 1, False)
    assert list(tmp_path.iterdir()) == [out]
    row, = json.loads(out.read_bytes())["trials"]
    assert row["resumed"] == row["mixed"] == 8
    assert row["holders"] == row["peak"] == 4
    assert row["withdrawn"] == row["corrections"] == 2
    assert row["stop_to_retired_ms"]["n"] == row["stop_to_release_ms"]["n"] == 6
    assert row["stop_to_ctrl_ms"]["n"] == 6
    assert row["late_packets"] == 3
    assert row["leaks"] == row["fifo_errors"] == 0
    assert row["acquire"] == row["release"] == 50
    with pytest.raises(ValueError):
        cancel_lab.run(out, [8], 1, False)


def test_cannot_claim_an_unacknowledged_stop(tmp_path):
    folder = tmp_path / "slot-1"
    folder.mkdir()
    (folder / "events.jsonl").write_text('{"kind":"stop","requested":2,"released":4}\n')
    with pytest.raises(AssertionError, match="unconfirmed"):
        cancel_lab.client_timings(tmp_path)
    events = folder / "events.jsonl"
    with events.open("a") as f:
        f.write('{"kind":"retired","t":5}\n')
    with pytest.raises(AssertionError, match="missing stop"):
        cancel_lab.client_timings(tmp_path)
    events.write_text('{"kind":"stop","requested":2,"released":4,"sent":3}\n{"kind":"retired","t":5}\n')
    with pytest.raises(AssertionError, match="invalid release"):
        cancel_lab.client_timings(tmp_path)
