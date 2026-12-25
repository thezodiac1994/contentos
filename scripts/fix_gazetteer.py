"""Restore gazetteer places.json bytes so SHA matches places.provenance.json (Windows CRLF fix)."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PLACES = REPO_ROOT / "workers/contentos/pipeline/gazetteer_data/places.json"
PROVENANCE = REPO_ROOT / "workers/contentos/pipeline/gazetteer_data/places.provenance.json"
GIT_REL = "workers/contentos/pipeline/gazetteer_data/places.json"
WANT_SHA = "81847597a55052f7bcdb138c39fc0bd6fd58ed3cc204f698c47b0514ffd5a19d"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def diagnose() -> None:
    data = PLACES.read_bytes()
    prov = json.loads(PROVENANCE.read_text(encoding="utf-8"))
    got = sha(data)
    want = prov["sha256"]
    print("got: ", got)
    print("want:", want)
    print("match:", got == want)
    print("CRLF lines:", data.count(b"\r\n"))
    print("size bytes:", len(data))


def git_bytes(ref: str) -> bytes:
    return subprocess.check_output(
        ["git", "-c", "core.autocrlf=false", "show", f"{ref}:{GIT_REL}"],
        cwd=REPO_ROOT,
    )


def fix() -> bool:
    for ref in ("HEAD", "origin/main"):
        try:
            data = git_bytes(ref)
        except subprocess.CalledProcessError:
            continue
        if sha(data) == WANT_SHA:
            PLACES.write_bytes(data)
            print(f"restored from {ref} ({len(data)} bytes, sha verified)")
            return True
    data = PLACES.read_bytes().replace(b"\r\n", b"\n")
    if sha(data) == WANT_SHA:
        PLACES.write_bytes(data)
        print("fixed by converting CRLF to LF")
        return True
    print("could not restore gazetteer; run: git fetch origin main", file=sys.stderr)
    return False


def verify() -> None:
    from contentos.pipeline.gazetteer import natural_earth, record

    r = record()
    print("status:", r["status"])
    natural_earth()
    print("gazetteer OK")


def main() -> None:
    import os

    os.chdir(REPO_ROOT)
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        diagnose()
        return
    print("before:")
    diagnose()
    if not fix():
        raise SystemExit(1)
    print("after:")
    diagnose()
    verify()


if __name__ == "__main__":
    main()