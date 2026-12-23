"""CLI for channel, topic, and video intake: `python -m contentos.intake`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from contentos import db
from contentos.intake.service import VALID_TRACKS, VALID_VIDEO_KINDS, IntakeError, IntakeService


def _resolve_channel_id(channel_ref: str) -> str:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id::text AS id FROM channels WHERE id::text = %s OR brand_name = %s",
            (channel_ref, channel_ref),
        ).fetchone()
        if row is None:
            raise IntakeError(f"Channel not found: {channel_ref}")
        return str(row["id"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m contentos.intake")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ch = sub.add_parser("add-channel", help="Add a channel from a show_bible.json (structural)")
    p_ch.add_argument("--bible", required=True, help="Path to show_bible.json")
    p_ch.add_argument("--track", choices=VALID_TRACKS, default="niche", help="Channel track")
    p_ch.add_argument(
        "--confirm",
        action="store_true",
        help="Explicitly confirm this structural channel creation",
    )
    p_ch.add_argument("--actor", default="cli")

    p_top = sub.add_parser("add-topic", help="Add a topic with source links")
    p_top.add_argument("--channel", required=True, help="Channel brand_name or UUID")
    p_top.add_argument("--headline", required=True, help="Topic headline")
    p_top.add_argument(
        "--source",
        action="append",
        required=True,
        help="Source (repeatable): URL, 'Title|URL' or 'Title|URL|quoted passage'. Figures in a script "
             "can only be traced to a source that has its passage.",
    )
    p_top.add_argument("--actor", default="cli")

    p_vid = sub.add_parser("queue-video", help="Queue a video for a topic")
    p_vid.add_argument("--channel", required=True, help="Channel brand_name or UUID")
    p_vid.add_argument("--topic-id", required=True, help="Topic UUID")
    p_vid.add_argument("--kind", choices=VALID_VIDEO_KINDS, default="long_form")
    p_vid.add_argument("--title", default=None, help="Optional video title override")
    p_vid.add_argument("--idempotency-key", default=None)
    p_vid.add_argument("--actor", default="cli")

    args = parser.parse_args(argv)
    service = IntakeService()

    try:
        if args.cmd == "add-channel":
            bible = json.loads(Path(args.bible).read_text(encoding="utf-8"))
            summary = service.channel_summary(bible, track=args.track)
            if not args.confirm:
                print(json.dumps(summary, indent=2))
                print(
                    "\nRefused without explicit structural confirmation. Re-run with --confirm.",
                    file=sys.stderr,
                )
                return 2
            created = service.confirm_create_channel(
                bible,
                track=args.track,
                confirmed=True,
                actor=args.actor,
                bypass_token_for_cli=True,
            )
            print(json.dumps(created, indent=2))
            return 0

        if args.cmd == "add-topic":
            channel_id = _resolve_channel_id(args.channel)
            sources = []
            for raw in args.source:
                if "|" in raw:
                    title, url, *excerpt = raw.split("|", 2)
                    sources.append({"title": title.strip(), "url": url.strip(), "excerpt": "".join(excerpt)})
                else:
                    sources.append({"url": raw.strip()})
            created = service.add_topic(
                channel_id=channel_id,
                headline=args.headline,
                sources=sources,
                actor=args.actor,
            )
            print(json.dumps(created, indent=2))
            return 0

        if args.cmd == "queue-video":
            channel_id = _resolve_channel_id(args.channel)
            queued = service.queue_video(
                channel_id=channel_id,
                topic_id=args.topic_id,
                kind=args.kind,
                title=args.title,
                idempotency_key=args.idempotency_key,
                actor=args.actor,
            )
            print(json.dumps(queued, indent=2))
            return 0
    except (IntakeError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
