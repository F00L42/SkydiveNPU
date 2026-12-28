"""Build an offline personal package from synthetic keys. Never use the workstation inventory."""
from pathlib import Path
import shutil
import subprocess
import zipfile

import paramiko
import pytest

from deploy import blue, provision


@pytest.fixture
def inputs(tmp_path):
    if not shutil.which("ssh-keygen"):
        pytest.skip("OpenSSH key generation required")
    client = tmp_path / "client.zip"
    with zipfile.ZipFile(client, "w") as bundle:
        bundle.writestr("Skydive/Skydive.exe", b"synthetic")
        bundle.writestr("Skydive/.local/ssh.example.json", "{}")
    key = tmp_path / "host"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    pub = key.with_suffix(".pub").read_text().split()
    record = " ".join(pub[:2])
    hosts = tmp_path / "known_hosts"
    hosts.write_text(f"other.test {record}\n[demo.test]:2222,alias {record} ignored\n")
    return dict(client=client, host="demo.test", port=2222, user="operator",
                known_hosts=hosts, name="user01", out=tmp_path / "users")


def test_personal_package_and_restricted_key(inputs, tmp_path, monkeypatch):
    public, archive = provision.provision(**inputs)
    with zipfile.ZipFile(archive) as z:
        z.extractall(tmp_path / "test folder")
    root = tmp_path / "test folder/Skydive/.local"
    monkeypatch.setenv("SKYDIVE_CONFIG", str(root / "ssh.json"))
    monkeypatch.delenv("SKYDIVE_SERVER", raising=False)
    inv, target = blue.endpoint(blue.default_server())
    assert target["entrypoint"] == dict(host="demo.test", port=2222, username="operator")
    pins = paramiko.HostKeys(inv["known_hosts_path"])
    assert list(pins.keys()) == ["[demo.test]:2222"]
    assert Path(inv["known_hosts_path"]).read_text().split() == [
        "[demo.test]:2222", "ssh-ed25519", pins["[demo.test]:2222"]["ssh-ed25519"].get_base64()]
    key = paramiko.Ed25519Key.from_private_key_file(blue._auth(inv, target)["key_filename"])
    assert public.read_text().strip() == (
        f'restrict,command="{provision.FORCED}" ssh-ed25519 {key.get_base64()} skydive-v3-user01')
    with pytest.raises(FileExistsError):
        provision.provision(**inputs)
    with pytest.raises(ValueError, match="unconfigured"):
        provision.provision(**dict(inputs, name="user02", client=archive))
    second, _ = provision.provision(**dict(inputs, name="user02"))
    assert key.get_base64() not in second.read_text()


@pytest.mark.parametrize("changes", [
    dict(name="../user01"), dict(user="root"), dict(port=22), dict(host="other.test"),
    dict(port=65536), dict(name="user\nkey"), dict(host="-bad"),
])
def test_bad_endpoint_or_name(inputs, changes):
    with pytest.raises(ValueError):
        provision.provision(**dict(inputs, **changes))
    assert not inputs["out"].exists()


@pytest.mark.parametrize("name", ["Skydive/.LOCAL/SSH.JSON", "Skydive/../bad", "Skydive/./.local/id",
                                  "Skydive/.local./ssh.json", "Skydive/Skydive.EXE", "other/file"])
def test_invalid_template(inputs, name):
    with zipfile.ZipFile(inputs["client"], "a") as z:
        z.writestr(name, "unexpected")
    with pytest.raises(ValueError):
        provision.provision(**inputs)
