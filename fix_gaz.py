"""One-shot: restore gazetteer places.json from Git (fixes Windows CRLF SHA mismatch)."""
import hashlib
import subprocess
from pathlib import Path

p = Path("workers/contentos/pipeline/gazetteer_data/places.json")
d = subprocess.check_output(
    [
        "git",
        "-c",
        "core.autocrlf=false",
        "show",
        "HEAD:workers/contentos/pipeline/gazetteer_data/places.json",
    ],
)
p.write_bytes(d)
print("sha", hashlib.sha256(d).hexdigest())
print("wrote", p)