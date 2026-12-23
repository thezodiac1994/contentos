"""One command: intake of a fictional topic to a mastered episode and one Short, uploaded to the fake YouTube
and played back through signed links from the API.

    make e2e                      # or: infra/pg.sh --ephemeral python -m tests.e2e.sample OUT_DIR

Writes e2e-sample-episode.mp4, e2e-sample-short.mp4 and e2e-sample-report.json to OUT_DIR.
"""
import json
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path

from psycopg import sql
from psycopg.conninfo import make_conninfo

from contentos import db
from tests.e2e.harness import Factory, all_soaking, seed, videos


def main(out: Path) -> None:
    name = f"e2e_{uuid.uuid4().hex[:8]}"
    with db.connect() as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_conninfo(db.database_url(), dbname=name)
    db.migrate(url)
    out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    factory = Factory(url, Path(tempfile.mkdtemp(prefix="contentos-e2e-")))
    try:
        seed(factory)
        factory.start()
        factory.wait(all_soaking)
        report = {"wall_seconds": round(time.monotonic() - started), "videos": []}
        with db.connect(url) as conn:
            for video, label in zip(videos(conn), ("episode", "short")):
                target = out / f"e2e-sample-{label}.mp4"
                played = factory.play(video["id"], target)
                if (played["sha256"] != video["master_sha256"] or played["range_status"] != 206
                        or played["tampered_status"] != 403 or played["unsigned_status"] == 200):
                    raise AssertionError(f"signed playback of the {label} is wrong: {played}")
                full = conn.execute("SELECT integrated_lufs, true_peak_dbtp, max_static_s, render_seconds "
                                    "FROM render_jobs WHERE video_id = %s AND kind = 'full'", (video["id"],)).fetchone()
                assets = conn.execute(
                    "SELECT va.role, a.source_type::text AS source, a.status::text AS status, count(*) AS n "
                    "FROM video_assets va JOIN asset_provenance a ON a.id = va.asset_id WHERE va.video_id = %s "
                    "GROUP BY 1,2,3 ORDER BY 1,2", (video["id"],)).fetchall()
                uploaded = next(v for v in factory.fake.videos if v["id"] == video["youtube_video_id"])
                report["videos"].append({
                    "kind": video["kind"], "file": target.name, "title": video["title"],
                    "duration_s": float(video["duration_s"]), "youtube_id": video["youtube_video_id"],
                    "signed_link_playback": played,
                    "privacy": uploaded["status"]["privacyStatus"],
                    "synthetic_media": uploaded["status"]["containsSyntheticMedia"],
                    **{k: float(v) for k, v in full.items() if v is not None}, "ledger": assets})
            report["videos_on_fake_youtube"] = len(factory.fake.videos)
        (out / "e2e-sample-report.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2))
    finally:
        factory.close()
        shutil.copyfile(factory.log, out / "e2e-worker.log")
        with db.connect() as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "data/e2e"))
