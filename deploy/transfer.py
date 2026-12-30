"""Seal a local, unconfigured deploy.kit directory as one portable ZIP.

Run this only on the build host. The package includes team/KIT-SHA256SUMS
and the files listed in it, never operator directories or extra files.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import zipfile

from . import kit, release


def check(folder):
    folder = folder.resolve(strict=True)
    for name in (*kit.CONTENTS, kit.MANIFEST):
        path = folder/name
        if path.is_symlink() or not path.is_file() or path.resolve() != folder/name:
            raise ValueError(f"Expected a regular file: {name}")
    expected = kit.manifest(folder)
    if (folder/kit.MANIFEST).read_bytes() != expected:
        raise ValueError("Inconsistent delivery manifest")
    if not release.verify(folder)["tests"]:
        raise ValueError("Service archive does not include the offline checks")
    return expected


def package(folder, dest):
    if dest.exists() or dest.is_symlink():
        raise FileExistsError("Choose a new delivery ZIP")
    folder = folder.resolve(strict=True)
    manifest = check(folder)
    members = (*kit.CONTENTS, kit.MANIFEST)
    hashes = {line[66:]: line[:64] for line in manifest.decode("ascii").splitlines()}
    hashes[kit.MANIFEST] = hashlib.sha256(manifest).hexdigest()
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Windows rejects rename to an existing target. Use exclusive create for
    # publication on all hosts and never truncate another delivery.
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix="seal-") as tmp:
        archive = Path(tmp)/"delivery.zip"
        with zipfile.ZipFile(archive, "x") as z:
            for rel in members:
                item = zipfile.ZipInfo("team/"+rel)
                item.create_system = 3
                item.external_attr = 0o100644 << 16
                with (folder/rel).open("rb") as src, z.open(item, "w") as out:
                    shutil.copyfileobj(src, out)
        with zipfile.ZipFile(archive) as z:
            if z.namelist() != ["team/"+rel for rel in members]:
                raise ValueError("Unexpected transfer contents")
            for rel in members:
                with z.open("team/"+rel) as src:
                    if hashlib.file_digest(src, "sha256").hexdigest() != hashes[rel]:
                        raise ValueError("Input changed during packaging")
        sha256 = release.digest(archive)
        with archive.open("rb") as src, dest.open("xb") as out:
            shutil.copyfileobj(src, out)
        if release.digest(dest) != sha256:
            raise ValueError("Transfer verification failed")
    return dict(sha256=sha256, kit_manifest=hashes[kit.MANIFEST], files=len(members),
                size_bytes=dest.stat().st_size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, required=True, help="a verified deploy.kit directory")
    parser.add_argument("--out", type=Path, required=True, help="a new transfer ZIP")
    a = parser.parse_args()
    print(json.dumps(package(a.dir, a.out), indent=2))


if __name__ == "__main__":
    main()
