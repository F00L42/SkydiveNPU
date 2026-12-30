import json
import zipfile

import pytest

from bench import team_distribution as delivery


@pytest.mark.parametrize("change", ["none", "altered", "extra", "wrong_site", "credential", "missing"])
def test_only_the_expected_site_may_be_added(tmp_path, change):
    base, private = tmp_path / "base.zip", tmp_path / "private.zip"
    site = dict(id="default", name="Local", invite="test")
    with zipfile.ZipFile(base, "w") as z:
        z.writestr("Skydive/Skydive.exe", b"original")
    with zipfile.ZipFile(private, "w") as z:
        z.writestr("Skydive/Skydive.exe", b"other" if change == "altered" else b"original")
        if change == "extra":
            z.writestr("Skydive/runs/log", b"unexpected")
        actual = dict(site)
        if change == "wrong_site":
            actual["name"] = "unexpected"
        if change == "credential":
            actual["device_token"] = "unexpected"
        if change != "missing":
            z.writestr(delivery.CONFIG, json.dumps(dict(version=1, default="default", sites=[actual])))
    if change == "none":
        delivery.verify_delivery(base, private, site)
    else:
        with pytest.raises(RuntimeError):
            delivery.verify_delivery(base, private, site)


def test_no_stale_receipt_can_pass_a_failed_probe(tmp_path, monkeypatch):
    stale = tmp_path / "runs/check.json"
    stale.parent.mkdir()
    stale.write_text('{"ok":true,"status":"ready"}', encoding="utf8")

    def offline(home, allowed):
        assert home == tmp_path and allowed and not stale.exists()
        return "error"

    monkeypatch.setattr(delivery, "check", offline)
    with pytest.raises(RuntimeError, match="Expected ready"):
        delivery.probe(tmp_path)
