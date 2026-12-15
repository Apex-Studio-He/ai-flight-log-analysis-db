"""Build the pinned upstream decoder locally on Windows, with a project-local Zig compiler."""
from pathlib import Path
import concurrent.futures
import hashlib
import json
import os
import subprocess
import urllib.request

ROOT = Path(__file__).resolve().parent
BASE = ROOT / ".tools"
COMMIT = "49e18cac31e657f9bdb1ecccc32bd401803f66f6"
REPO = "betaflight/blackbox-tools"
SOURCES = "parser tools platform stream decoders units blackbox_fielddefs semver utils blackbox_decode gpxwriter imu battery stats".split()


def fetch(url):
    with urllib.request.urlopen(url, timeout=40) as response:
        return response.read()


def build():
    tree = json.loads(fetch(f"https://api.github.com/repos/{REPO}/git/trees/{COMMIT}?recursive=1"))
    dest = BASE / ("bf-" + COMMIT)
    (dest / "src").mkdir(parents=True, exist_ok=True)

    def get(item):
        name = item["path"]
        if not (name in ("LICENSE", "Makefile", "Readme.md") or
                (name.startswith("src/") and (name.endswith(".h") or name in [f"src/{s}.c" for s in SOURCES]))):
            return
        path = (dest / name).resolve()
        if not path.is_relative_to(dest.resolve()):
            raise ValueError("Invalid upstream path")
        for i in range(3):
            try:
                raw = path.read_bytes() if i == 0 and path.is_file() else fetch(
                    f"https://raw.githubusercontent.com/{REPO}/{COMMIT}/{name}")
                actual = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
                if actual != item["sha"]:
                    raise ValueError("Upstream blob mismatch")
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(raw)
                return
            except (OSError, ValueError):
                if i == 2:
                    raise

    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        list(pool.map(get, tree["tree"]))
    zig = BASE / "compiler/ziglang/zig.exe"
    env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(BASE / "zig-cache"))
    subprocess.run([str(zig), "cc", "-O2", "-std=gnu99", "-I.", *[s + ".c" for s in SOURCES],
                    "-o", str(BASE / "blackbox_decode.exe")], cwd=dest / "src", env=env, check=True)


if __name__ == "__main__":
    build()
