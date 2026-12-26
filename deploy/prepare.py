"""Finalize a trusted runtime archive on the Linux host, without exposing LIVE_KEY."""
import ctypes
import os
from pathlib import Path
import secrets


def prepare(root):
    os.umask(0o077)
    incoming = root / "liblivenet.new"
    lib = root / "liblivenet.so"
    key = root / "live.key"
    if any(f.is_symlink() for f in (incoming, lib, key)):
        raise ValueError("Unexpected link in service directory")
    if incoming.exists():
        ctypes.CDLL(str(incoming))
        incoming.replace(lib)
    else:
        ctypes.CDLL(str(lib))
    if not key.exists():
        with key.open("x", encoding="ascii") as out:
            out.write(secrets.token_hex(32))
    if not key.is_file() or not key.read_bytes().strip():
        raise ValueError("Invalid live.key")
    key.chmod(0o600)
    print("Linux livenet loaded")


if __name__ == "__main__":
    prepare(Path(__file__).resolve().parents[1])
