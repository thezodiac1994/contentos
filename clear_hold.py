"""Clear hold and claim backoff for one video (dashboard Retry equivalent)."""
import sys
from contentos.db import connect
from contentos.pipeline.machine import retry, wake_backoff

vid = sys.argv[1]
with connect() as c:
    retry(c, vid)
    wake_backoff(c, vid)
    row = c.execute(
        "SELECT state::text, hold::text, hold_reason FROM videos WHERE id = %s", (vid,)
    ).fetchone()
print("hold cleared:", dict(row))