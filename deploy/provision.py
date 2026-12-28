"""Personalize a verified public client ZIP offline. Never install login keys here."""
import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile


FORCED = "python3 -I -S -u /opt/skydive-stage1/deploy/tunnel.py --gateway q4"
PREFIX = "Skydive/.local/"


def pins(path, host, port):
    """Carry only the verified public key records for this exact endpoint."""
    token = host if port == 22 else f"[{host}]:{port}"
    result = []
    for line in path.read_text("utf-8-sig").splitlines():
        fields = line.strip().split()
        if not fields or fields[0].startswith("#") or token not in fields[0].split(","):
            continue
        if len(fields) < 3 or fields[1] not in {
                "ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521"}:
            raise ValueError("Unsupported host key entry")
        pub = f"{fields[1]} {fields[2]}\n"
        if subprocess.run(["ssh-keygen", "-l", "-f", "-"], input=pub.encode("ascii"),
                          capture_output=True).returncode:
            raise ValueError("Invalid SSH host public key")
        result.append(token + " " + pub)
    if not result:
        raise ValueError("No exact known_hosts record for this host and port")
    return "".join(result)


def validate_client(path):
    with zipfile.ZipFile(path) as bundle:
        names = set()
        for entry in bundle.infolist():
            name = entry.filename
            p = PurePosixPath(name)
            if (not name.startswith("Skydive/") or "\\" in name or ".." in p.parts or ":" in name
                    or str(p) != name.removesuffix("/") or any(part.endswith((" ", ".")) for part in p.parts)
                    or stat.S_ISLNK(entry.external_attr >> 16) or str(p).casefold() in names):
                raise ValueError("Unexpected path in client ZIP")
            names.add(str(p).casefold())
            if (name.lower().startswith(PREFIX.lower()) and not entry.is_dir()
                    and name != PREFIX + "ssh.example.json"):
                raise ValueError("Expected the original, unconfigured public client ZIP")
        if "Skydive/Skydive.exe" not in bundle.namelist():
            raise ValueError("Missing Skydive/Skydive.exe")


def provision(client, host, port, user, known_hosts, name, out):
    if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", name)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", host)
            or not 1 <= port <= 65535 or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", user)
            or user == "root"):
        raise ValueError("Expected a safe name, SSH hostname/port and non-root gateway user")
    archive, public = out / f"{name}.zip", out / f"{name}.pub"
    if any(p.exists() or p.is_symlink() for p in (archive, public)):
        raise FileExistsError("Use a fresh name. Existing packages and authorizations are never overwritten.")
    validate_client(client)
    records = pins(known_hosts, host, port)
    config = {"default_server": "yellow", "known_hosts_path": "known_hosts", "endpoints": [{
        "id": "yellow", "entrypoint": {"host": host, "port": port, "username": user},
        "private_key_path": "id_ed25519"}]}
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        key = Path(tmp) / "id_ed25519"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C",
                        "skydive-v2-" + name, "-f", str(key)], check=True)
        entry = f'restrict,command="{FORCED}" ' + key.with_suffix(".pub").read_text("ascii")
        package = Path(tmp) / archive.name
        with package.open("xb") as stream, client.open("rb") as source:
            package.chmod(0o600)
            shutil.copyfileobj(source, stream)
        with zipfile.ZipFile(package, "a") as z:
            z.writestr(PREFIX + "ssh.json", json.dumps(config, indent=2))
            z.writestr(PREFIX + "known_hosts", records)
            z.write(key, PREFIX + "id_ed25519")
        # Same filesystem. Publish only complete files and never follow or
        # replace a concurrently created output path.
        pub = Path(tmp) / public.name
        pub.write_text(entry, encoding="ascii", newline="\n")
        pub.chmod(0o600)
        publish = os.rename if os.name == "nt" else os.link
        publish(pub, public)
        publish(package, archive)
    return public, archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", required=True, type=Path)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--user", required=True)
    parser.add_argument("--known-hosts", required=True, type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    public, archive = provision(**vars(args))
    print("Install the restricted public key on the gateway:", public)
    print("Private client package. Deliver ONLY to the intended user:", archive)


if __name__ == "__main__":
    main()
