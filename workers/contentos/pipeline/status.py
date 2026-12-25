"""Video pipeline progress and spend: `python -m contentos.pipeline.status <video-id>`.

Use ``--watch`` to refresh (default every 30s). Reads ``DATABASE_URL`` and optional ``CONTENTOS_DB_SCHEMA``.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from contentos import db

TZ = ZoneInfo("America/Los_Angeles")


def _money(x: Decimal | float) -> str:
    return f"${Decimal(x):.4f}"


def snapshot(conn, video_id: str) -> dict:
    video = conn.execute(
        "SELECT v.id, v.state::text AS state, v.hold::text AS hold, v.hold_reason, v.kind::text AS kind, "
        "v.lease_owner, v.lease_expires_at, c.brand_name AS channel "
        "FROM videos v LEFT JOIN channels c ON c.id = v.channel_id WHERE v.id = %s",
        (video_id,),
    ).fetchone()
    if not video:
        raise SystemExit(f"no video with id {video_id}")

    revision = conn.execute(
        "SELECT coalesce(max(revision), 0) AS rev FROM scenes WHERE video_id = %s", (video_id,)
    ).fetchone()["rev"]
    scenes_total = conn.execute(
        "SELECT count(*) AS n FROM scenes WHERE video_id = %s AND revision = %s", (video_id, revision)
    ).fetchone()["n"]
    voiced = conn.execute(
        "SELECT count(*) AS n FROM job_steps WHERE video_id = %s AND step LIKE 'voice:%%' AND status = 'succeeded'",
        (video_id,),
    ).fetchone()["n"]
    spend = conn.execute(
        "SELECT coalesce(sum(coalesce(actual_usd, reserved_usd)), 0) AS usd FROM token_ledger "
        "WHERE video_id = %s AND status <> 'released'",
        (video_id,),
    ).fetchone()["usd"]
    cap_row = conn.execute(
        "SELECT cap_usd FROM spend_caps WHERE period = 'video' AND kind = %s AND channel_id IS NULL",
        (video["kind"],),
    ).fetchone()
    cap = cap_row["cap_usd"] if cap_row else None
    by_step = conn.execute(
        "SELECT step, provider, coalesce(sum(coalesce(actual_usd, reserved_usd)), 0) AS usd, count(*) AS n "
        "FROM token_ledger WHERE video_id = %s AND status <> 'released' "
        "GROUP BY step, provider ORDER BY usd DESC",
        (video_id,),
    ).fetchall()
    tts = conn.execute(
        "SELECT coalesce(sum(coalesce(actual_usd, reserved_usd)), 0) AS usd, "
        "coalesce(sum(billed_units), 0) AS chars, count(*) AS n "
        "FROM token_ledger WHERE video_id = %s AND status <> 'released' AND step = 'tts'",
        (video_id,),
    ).fetchone()
    return {
        "video": video,
        "revision": revision,
        "scenes_total": scenes_total,
        "voiced": voiced,
        "spend_usd": spend,
        "cap_usd": cap,
        "by_step": by_step,
        "tts": tts,
    }


def format_report(video_id: str, data: dict) -> str:
    v = data["video"]
    lines = [
        f"ContentOS video {video_id}",
        f"as of {datetime.now(TZ).strftime('%Y-%m-%d %H:%M:%S %Z')}",
        "",
        f"channel:     {v['channel'] or '(none)'}",
        f"kind:        {v['kind']}",
        f"state:       {v['state']}",
        f"hold:        {v['hold'] or '—'}",
    ]
    if v["hold_reason"]:
        lines.append(f"hold_reason: {v['hold_reason']}")
    if v["lease_expires_at"]:
        lines.append(f"lease_until: {v['lease_expires_at']}")
    if v["lease_owner"]:
        lines.append(f"lease_owner: {v['lease_owner']}")

    total = data["scenes_total"]
    voiced = data["voiced"]
    pct = (100.0 * voiced / total) if total else 0.0
    lines.extend([
        "",
        f"voicing:     {voiced} / {total} scenes ({pct:.1f}%)  [revision {data['revision']}]",
    ])
    spend = data["spend_usd"]
    cap = data["cap_usd"]
    if cap is not None:
        headroom = Decimal(cap) - Decimal(spend)
        lines.append(f"spend:       {_money(spend)} / {_money(cap)} video cap  (headroom {_money(headroom)})")
    else:
        lines.append(f"spend:       {_money(spend)}  (no video cap row for kind {v['kind']!r})")

    tts = data["tts"]
    if tts["n"]:
        lines.append(
            f"tts:         {_money(tts['usd'])}  ({int(tts['chars'])} chars, {tts['n']} purchases)"
        )
    if voiced and tts["n"]:
        per_scene = Decimal(tts["usd"]) / Decimal(voiced)
        if total:
            est = per_scene * Decimal(total) + (Decimal(spend) - Decimal(tts["usd"]))
            lines.append(f"tts estimate at {total} scenes (linear): ~{_money(est)} tts+fixed-other")

    if data["by_step"]:
        lines.append("")
        lines.append("ledger by step:")
        for row in data["by_step"]:
            lines.append(f"  {row['step']:24} {row['provider']:16} {_money(row['usd']):>12}  ({row['n']} rows)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Show pipeline progress and spend for one video.")
    p.add_argument("video_id", help="video UUID")
    p.add_argument("--watch", "-w", type=float, metavar="SECS", nargs="?", const=30.0,
                   help="refresh every SECS seconds (default 30)")
    args = p.parse_args(argv)

    def once() -> None:
        with db.connect() as conn:
            data = snapshot(conn, args.video_id)
        print(format_report(args.video_id, data))

    if args.watch is None:
        once()
        return
    interval = max(5.0, float(args.watch))
    try:
        while True:
            if sys.stdout.isatty():
                print("\033[2J\033[H", end="")
            once()
            sys.stdout.flush()
            time.sleep(interval)
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()