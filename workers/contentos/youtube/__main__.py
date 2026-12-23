"""python -m contentos.youtube keygen | connect | check | resolve"""
from __future__ import annotations

import argparse
import base64
import os
import sys

from psycopg.types.json import Jsonb

from contentos import db

from .api import AuthRequired
from .connect import ConnectError, connect_channel, loopback_code
from .upload import Settings


def check(conn, settings: Settings) -> int:
    """Refresh every channel's authorization. Exit code 1 if any needs reconnecting."""
    failed = 0
    for row in conn.execute("SELECT c.id, c.brand_name FROM channels c JOIN oauth_credentials o "
                            "ON o.channel_id = c.id ORDER BY c.brand_name").fetchall():
        try:
            settings.channel(conn, row["id"]).refresh()
            print(f"{row['brand_name']}: ok")
        except AuthRequired as e:
            failed = 1
            print(f"{row['brand_name']}: RECONNECT ({e})")
    return failed


def resolve(conn, settings: Settings, video_id: str, youtube_id: str | None) -> None:
    """A person's answer to 'upload state unclear', after looking in Studio."""
    video = conn.execute("SELECT * FROM videos WHERE id = %s AND state = 'uploading'", (video_id,)).fetchone()
    attempt = conn.execute("SELECT * FROM upload_attempts WHERE video_id = %s AND status = 'session_open'",
                           (video_id,)).fetchone()
    if not video or not attempt or video["hold"] is None:
        raise SystemExit("that video has no held, unfinished upload")
    with conn.transaction():
        if youtube_id:
            items = settings.channel(conn, video["channel_id"]).videos([youtube_id], "snippet,status", video_id)
            channel = conn.execute("SELECT youtube_channel_id FROM channels WHERE id = %s",
                                   (video["channel_id"],)).fetchone()["youtube_channel_id"]
            if (not items or items[0]["snippet"]["channelId"] != channel
                    or items[0]["status"]["privacyStatus"] != "unlisted"):
                raise SystemExit("that ID is not an unlisted video on this channel")
            conn.execute("UPDATE upload_attempts SET status = 'uploaded', youtube_video_id = %s, response_echo = %s, "
                         "reconcile_evidence = %s WHERE id = %s",
                         (youtube_id, Jsonb(items[0]), Jsonb({"resolved_by": "owner"}), attempt["id"]))
            conn.execute("UPDATE videos SET youtube_video_id = %s, privacy = 'unlisted' WHERE id = %s",
                         (youtube_id, video_id))
        else:
            conn.execute("UPDATE upload_attempts SET status = 'abandoned', reconcile_evidence = %s WHERE id = %s",
                         (Jsonb({"resolved_by": "owner", "why": "not in Studio"}), attempt["id"]))
        conn.execute("UPDATE videos SET hold = NULL, hold_reason = NULL, lease_expires_at = NULL WHERE id = %s",
                     (video_id,))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m contentos.youtube")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("keygen", help="print a new token encryption key")
    c = commands.add_parser("connect", help="authorize one channel")
    c.add_argument("--channel", required=True, help="ContentOS brand name")
    c.add_argument("--google-account", required=True, help="email of the Google account that owns the channel")
    c.add_argument("--port", type=int, default=8765)
    commands.add_parser("check", help="verify every stored authorization")
    r = commands.add_parser("resolve", help="settle an upload held as unclear")
    r.add_argument("video_id")
    how = r.add_mutually_exclusive_group(required=True)
    how.add_argument("--youtube-id", help="the video exists in Studio with this ID")
    how.add_argument("--not-uploaded", action="store_true", help="it is not in Studio; upload it again")
    args = parser.parse_args(argv)

    if args.command == "keygen":
        print(base64.urlsafe_b64encode(os.urandom(32)).decode())
        return 0
    settings = Settings.from_env()
    with db.connect() as conn:
        if args.command == "check":
            return check(conn, settings)
        if args.command == "resolve":
            resolve(conn, settings, args.video_id, args.youtube_id)
            return 0
        try:
            youtube_id = connect_channel(
                conn, args.channel, args.google_account, settings.vault, settings.client, settings.endpoints,
                confirm=lambda q: input(f"{q} [y/N] ").strip().lower() == "y",
                get_code=lambda url, state: loopback_code(url, state, args.port))
        except ConnectError as e:
            print(f"Not connected: {e}", file=sys.stderr)
            return 1
        print(f"Connected {args.channel} to {youtube_id}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
