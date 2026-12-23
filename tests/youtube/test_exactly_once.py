"""The guarantee: whatever dies, one video row becomes exactly one video on YouTube (or a question)."""
import hashlib
import subprocess
import sys
import threading
import uuid

import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

pytest.importorskip("cryptography")

from contentos import db  # noqa: E402
from contentos.pipeline.machine import Worker, retry  # noqa: E402
from contentos.youtube.__main__ import resolve  # noqa: E402
from contentos.youtube.upload import Uploader  # noqa: E402

from .fake_youtube import FakeYouTube  # noqa: E402
from .helpers import attempts, drive, ready_video, settings, state, step  # noqa: E402


@pytest.fixture
def fake():
    server = FakeYouTube()
    yield server
    server.close()


@pytest.fixture
def objects(tmp_path):
    return tmp_path / "objects"


def assert_one_video(conn, fake, objects, video_id):
    video = state(conn, video_id)
    assert video["state"] == "soaking", (video["state"], video["hold_reason"])
    assert [v["id"] for v in fake.videos] == [video["youtube_video_id"]]
    assert fake.videos[0]["sha256"] == video["master_sha256"]
    assert video["privacy"] == "unlisted" and fake.videos[0]["status"]["privacyStatus"] == "unlisted"
    live = [a for a in attempts(conn, video_id) if a["status"] != "abandoned"]
    assert [(a["status"], a["youtube_video_id"]) for a in live] == [("uploaded", video["youtube_video_id"])]
    assert len(fake.thumbnails[video["youtube_video_id"]]) >= 1


def test_killing_the_process_halfway_leaves_one_video(db_url, conn, fake, objects):
    video_id = ready_video(conn, fake, objects, size=8 * 256 * 1024)
    halfway = fake.stop_halfway = threading.Event()
    worker = subprocess.Popen([sys.executable, "-m", "tests.youtube.helpers", fake.url, str(objects), db_url],
                              cwd=db.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert halfway.wait(30), worker.stderr.read() if worker.poll() is not None else "never reached halfway"
    finally:
        worker.kill()
        worker.communicate()
    fake.release.set()
    assert worker.returncode == -9
    session, = fake.sessions.values()
    assert 0.5 <= len(session["data"]) / session["size"] < 1 and not fake.videos

    assert_attempt = attempts(conn, video_id)
    assert [a["status"] for a in assert_attempt] == ["session_open"]
    drive(conn, settings(fake.url, objects), video_id)
    assert_one_video(conn, fake, objects, video_id)
    assert len(fake.sessions) == 1, "the same session was resumed, not restarted"


def test_a_lost_final_response_is_recovered_from_the_session(conn, fake, objects):
    video_id = ready_video(conn, fake, objects)
    fake.drop_final_response = 1
    assert step(conn, settings(fake.url, objects)) == "retry_later"
    assert len(fake.videos) == 1 and state(conn, video_id)["youtube_video_id"] is None
    drive(conn, settings(fake.url, objects), video_id)
    assert_one_video(conn, fake, objects, video_id)
    assert fake.count("POST", "/upload/youtube/v3/videos") == 1


def test_lost_response_and_expired_session_is_found_in_the_uploads_playlist(conn, fake, objects):
    video_id = ready_video(conn, fake, objects)
    fake.drop_final_response, fake.expire_after_drop = 1, True
    step(conn, settings(fake.url, objects))
    channel, = fake.channels
    for n in range(3):          # newer uploads push ours onto a later page
        fake.channels[channel].append({"id": f"other{n}", "snippet": {"publishedAt": "2999-01-01T00:00:00Z",
                                       "tags": []}, "status": {"privacyStatus": "unlisted"}, "fileDetails": {}})
    drive(conn, settings(fake.url, objects), video_id)
    del fake.channels[channel][1:]
    assert_one_video(conn, fake, objects, video_id)
    assert fake.count("GET", "/youtube/v3/playlistItems") >= 2
    assert fake.count("POST", "/upload/youtube/v3/videos") == 1


def test_an_unfindable_upload_is_held_and_never_sent_again(conn, fake, objects):
    video_id = ready_video(conn, fake, objects)
    fake.drop_final_response, fake.expire_after_drop, fake.playlist_hides_unlisted = 1, True, True
    config = settings(fake.url, objects)
    step(conn, config)
    video = drive(conn, config, video_id)
    assert video["hold"] == "quality_floor" and "will not be uploaded again" in video["hold_reason"]
    assert conn.execute("SELECT count(*) AS n FROM alert_events WHERE video_id = %s", (video_id,)).fetchone()["n"] == 1

    for _ in range(3):          # a person tapping Retry only looks again
        retry(conn, video_id)
        assert drive(conn, config, video_id)["hold"] == "quality_floor"
    assert fake.count("POST", "/upload/youtube/v3/videos") == 1 and len(fake.videos) == 1

    resolve(conn, config, str(video_id), fake.videos[0]["id"])
    drive(conn, config, video_id)
    assert_one_video(conn, fake, objects, video_id)


def test_a_session_that_expired_before_the_last_byte_is_replaced(conn, fake, objects):
    video_id = ready_video(conn, fake, objects, size=8 * 256 * 1024)
    fake.stop_halfway = threading.Event()
    fake.release.set()
    config = settings(fake.url, objects)
    assert step(conn, config) == "retry_later"
    fake.expire_sessions()
    drive(conn, config, video_id)
    assert_one_video(conn, fake, objects, video_id)
    assert [a["status"] for a in attempts(conn, video_id)] == ["abandoned", "uploaded"]
    assert attempts(conn, video_id)[0]["reconcile_evidence"]["last_byte_sent"] is False


class Crash(BaseException):
    """Stands for the process dying: nothing in the worker catches it, and nothing after it runs."""


class Fuse:
    def __init__(self, at):
        self.left, self.blown = at, False

    def tick(self):
        self.left -= 1
        if self.blown or self.left == 0:
            self.blown = True
            raise Crash


class CrashingConn:
    def __init__(self, conn, fuse):
        self._conn, self._fuse = conn, fuse

    def execute(self, *args):
        self._fuse.tick()
        return self._conn.execute(*args)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def crash_once(database, config, at) -> bool:
    """Run the upload, dying at the `at`th database statement, request or response. True if it died."""
    fuse = Fuse(at)
    real = config.http

    def http(*args):
        fuse.tick()                 # died before sending
        reply = real(*args)
        fuse.tick()                 # died with the reply unread
        return reply

    config.http = http
    try:
        for _ in range(4):
            with db.connect(database) as c:
                c.execute("UPDATE videos SET lease_expires_at = NULL")
                try:
                    Worker(CrashingConn(c, fuse), "dying", Uploader(config).handlers()).run_once()
                except Crash:
                    return True
        return False
    finally:
        config.http = real


def test_dying_at_every_database_write_and_request_leaves_one_video(template_db, fake, objects):
    base = db.database_url()
    at = 0
    while True:
        at += 1
        name = f"crash_{uuid.uuid4().hex[:8]}"
        with db.connect(base) as admin:
            admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(template_db)))
        database = make_conninfo(base, dbname=name)
        try:
            for part in (fake.channels, fake.refresh, fake.sessions, fake.thumbnails, fake.access):
                part.clear()
            fake.calls.clear()
            config = settings(fake.url, objects)
            with db.connect(database) as c:
                video_id = ready_video(c, fake, objects, size=2 * 256 * 1024 + 99)
            died = crash_once(database, config, at)
            with db.connect(database) as c:
                drive(c, config, video_id)
                assert_one_video(c, fake, objects, video_id)
        except AssertionError as e:
            raise AssertionError(f"crash point {at}: {e}") from e
        finally:
            with db.connect(base) as admin:
                admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        if not died:
            break
    print(f"\n{at - 1} crash points, one video at every one")
    assert at > 40, "the sweep should cross many boundaries"


def test_the_fake_receives_exactly_the_master_bytes(conn, fake, objects):
    video_id = ready_video(conn, fake, objects)
    drive(conn, settings(fake.url, objects), video_id)
    data = (objects / f"{video_id}.mp4").read_bytes()
    assert fake.videos[0]["sha256"] == hashlib.sha256(data).hexdigest()
