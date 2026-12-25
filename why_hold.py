"""Print hold reason and latest preflight audit for a video."""
import json
import sys
from contentos.db import connect

vid = sys.argv[1] if len(sys.argv) > 1 else None
if not vid:
    print("usage: python why_hold.py <video-id>", file=sys.stderr)
    raise SystemExit(2)

with connect() as c:
    v = c.execute(
        "SELECT state::text, hold::text, hold_reason FROM videos WHERE id = %s", (vid,)
    ).fetchone()
    print("video:", dict(v) if v else None)
    row = c.execute(
        "SELECT verdict, findings, created_at FROM compliance_audits "
        "WHERE video_id = %s AND gate = 'preflight' ORDER BY created_at DESC LIMIT 1",
        (vid,),
    ).fetchone()
    if row:
        print("preflight audit:", row["verdict"], row["created_at"])
        findings = row["findings"]
        if isinstance(findings, str):
            findings = json.loads(findings)
        print(json.dumps(findings, indent=2))