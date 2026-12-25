"""Report static-shot runs in a rendered master MP4."""
import sys
from pathlib import Path

from contentos.media import audit


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: python audit_master.py <path-to.mp4>", file=sys.stderr)
        raise SystemExit(2)
    p = Path(sys.argv[1])
    for r in audit.shot_runs(p):
        tag = "FAIL" if r.duration_s > audit.MAX_STATIC_S else "ok"
        print(f"{tag}  {r.start_s:.1f}s - {r.end_s:.1f}s  ({r.duration_s:.1f}s)")


if __name__ == "__main__":
    main()