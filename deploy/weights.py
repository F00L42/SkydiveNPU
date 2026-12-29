"""Download exact per-file revisions from ModelScope. Run on the Linux host, Python 3.9+."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import subprocess
from urllib.parse import quote


def digest(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def fetch(repo, manifest, *, verify_only=False):
    root = Path(repo.split("/")[-1])
    base = f"https://www.modelscope.cn/models/{repo}/resolve"

    def download(item):
        name = item["Path"]
        path = root / name
        if not path.is_relative_to(root) or ".." in path.parts or path.is_symlink():
            raise ValueError("Invalid file path")
        if verify_only:
            if not path.is_file() or path.stat().st_size != item["Size"] or digest(path) != item["Sha256"]:
                raise ValueError(f"Missing or unverified file: {path}")
            print("verified", path, flush=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".part")
        if not path.is_file() and (not partial.exists() or partial.stat().st_size < item["Size"]):
            subprocess.run(["curl", "-fsSL", "--retry", "5", "--retry-all-errors",
                            "--connect-timeout", "20", "--speed-limit", "16384", "--speed-time", "90",
                            "-C", "-", "-o", str(partial), f"{base}/{item['Revision']}/{quote(name)}"],
                           check=True)
        source = path if path.exists() else partial
        if source.stat().st_size != item["Size"] or digest(source) != item["Sha256"]:
            raise ValueError(f"Unverified file: {source}")
        if source == partial:
            partial.rename(path)
        print("verified", path, flush=True)

    with concurrent.futures.ThreadPoolExecutor(12) as pool:
        list(pool.map(download, manifest))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true", help="offline, require all manifest files")
    args = parser.parse_args()
    for name, items in json.loads(Path(__file__).with_name("weights.json").read_text()).items():
        fetch(name, items, verify_only=args.verify_only)
