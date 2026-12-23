import logging
import re
import threading
import urllib.request
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

pytest.importorskip("cryptography")

from contentos.pipeline.machine import Worker  # noqa: E402
from contentos.youtube import api  # noqa: E402
from contentos.youtube.__main__ import check  # noqa: E402
from contentos.youtube.connect import ConnectError, connect_channel, loopback_code  # noqa: E402
from contentos.youtube.upload import Uploader  # noqa: E402
from contentos.youtube.vault import Vault  # noqa: E402

from .fake_youtube import FakeYouTube  # noqa: E402
from .helpers import CLIENT, KEY, add_asset, drive, ready_video, settings, state, step  # noqa: E402


@pytest.fixture
def fake():
    server = FakeYouTube()
    yield server
    server.close()


@pytest.fixture
def objects(tmp_path):
    return tmp_path / "objects"


def inserts(fake):
    return fake.count("POST", "/upload/youtube/v3/videos")


@pytest.mark.parametrize("kind", ["long_form", "trending_short"])
def test_upload_is_unlisted_disclosed_and_gets_its_thumbnail(conn, fake, objects, kind):
    video_id = ready_video(conn, fake, objects, kind=kind)
    fake.processing_polls = 2
    config = settings(fake.url, objects)
    step(conn, config)
    step(conn, config)
    assert state(conn, video_id)["state"] == "processing" and not fake.thumbnails, "not before processing ends"
    video = drive(conn, config, video_id)
    assert video["state"] == "soaking" and video["soak_until"] is not None
    sent = next(iter(fake.sessions.values()))["body"]
    assert sent["status"]["privacyStatus"] == "unlisted" and "publishAt" not in sent["status"]
    assert sent["paidProductPlacementDetails"] == {"hasPaidProductPlacement": False}
    assert sent["status"]["containsSyntheticMedia"] is True and video["contains_synthetic_media"] is True
    assert len(fake.thumbnails[video["youtube_video_id"]]) == 1
    assert fake.count("PUT", "/youtube/v3/videos") == 0, "nothing ever updates a video's visibility"


@pytest.mark.parametrize("role,ai,photoreal,expected", [
    ("visual", False, False, False), ("visual", True, False, False), ("visual", True, True, True),
    ("music", True, False, True)])
def test_the_synthetic_flag_comes_from_the_ledger(conn, fake, objects, role, ai, photoreal, expected):
    video_id = ready_video(conn, fake, objects, voice_ai=False)
    add_asset(conn, video_id, role, "original_ai_generated" if ai else "code_rendered", ai=ai, photoreal=photoreal)
    drive(conn, settings(fake.url, objects), video_id)
    assert fake.videos[0]["status"]["containsSyntheticMedia"] is expected


def test_incomplete_provenance_never_reaches_youtube(conn, fake, objects):
    video_id = ready_video(conn, fake, objects)
    conn.execute("DELETE FROM video_assets WHERE video_id = %s AND role = 'voice'", (video_id,))
    video = drive(conn, settings(fake.url, objects), video_id)
    assert video["hold"] == "provenance" and not fake.calls


def test_an_expired_license_never_reaches_youtube(conn, fake, objects):
    video_id = ready_video(conn, fake, objects)
    asset = add_asset(conn, video_id, "music")
    conn.execute("UPDATE asset_provenance SET license_expires_at = now() - interval '1 day' WHERE id = %s", (asset,))
    assert drive(conn, settings(fake.url, objects), video_id)["hold"] == "provenance" and not fake.calls


def test_a_license_revoked_mid_upload_stops_before_the_last_byte(conn, fake, objects):
    video_id = ready_video(conn, fake, objects, size=8 * 256 * 1024)
    fake.stop_halfway = threading.Event()
    fake.release.set()
    config = settings(fake.url, objects)
    step(conn, config)
    conn.execute("UPDATE asset_provenance SET status = 'revoked' WHERE id IN "
                 "(SELECT asset_id FROM video_assets WHERE video_id = %s AND role = 'voice')", (video_id,))
    for _ in range(3):
        step(conn, config)
    assert state(conn, video_id)["hold"] == "provenance" and not fake.videos


def test_a_changed_master_file_is_refused(conn, fake, objects):
    video_id = ready_video(conn, fake, objects)
    (objects / f"{video_id}.mp4").write_bytes(b"something else")
    assert drive(conn, settings(fake.url, objects), video_id)["hold"] == "provenance" and not fake.calls


def test_upload_limit_blocks_the_channel_without_a_breaker(conn, fake, objects):
    video_id = ready_video(conn, fake, objects)
    channel, = fake.channels
    fake.upload_limit.add(channel)
    config = settings(fake.url, objects)
    step(conn, config)
    step(conn, config)
    video = state(conn, video_id)
    assert video["hold"] is None and video["state"] == "uploading" and inserts(fake) == 1
    wait = conn.execute("SELECT blocked_until - now() AS d FROM youtube_upload_blocks").fetchone()["d"]
    assert timedelta(hours=23) < wait <= timedelta(hours=24)

    fake.upload_limit.clear()
    conn.execute("UPDATE youtube_upload_blocks SET blocked_until = now()")
    assert drive(conn, config, video_id)["state"] == "soaking" and len(fake.videos) == 1


@pytest.mark.parametrize("where", ["our ledger", "youtube"])
def test_exhausted_quota_waits_for_midnight_pacific(conn, fake, objects, where):
    video_id = ready_video(conn, fake, objects)
    if where == "our ledger":
        conn.execute("UPDATE quota_limits SET daily_limit = 1 WHERE bucket = 'videos_insert'")
        conn.execute("INSERT INTO youtube_quota_ledger (gcp_project, bucket, method, units, idempotency_key) "
                     "VALUES ('contentos-prod','videos_insert','videos.insert',1,'used')")
    else:
        fake.quota_exceeded = True
    for _ in range(7):          # waiting never counts against the retry limit
        step(conn, settings(fake.url, objects))
    video = state(conn, video_id)
    assert video["hold"] is None and video["state"] == "uploading" and not fake.videos
    local = conn.execute("SELECT (%s AT TIME ZONE 'America/Los_Angeles')::time AS t",
                         (video["lease_expires_at"],)).fetchone()["t"]
    assert (local.hour, local.minute) == (0, 5)


def test_each_call_is_counted_in_its_own_bucket(conn, fake, objects):
    video_id = ready_video(conn, fake, objects)
    drive(conn, settings(fake.url, objects), video_id)
    used = {(r["bucket"], r["method"]): r["units"] for r in conn.execute(
        "SELECT bucket::text, method, sum(units) AS units FROM youtube_quota_ledger GROUP BY 1, 2")}
    assert used[("videos_insert", "videos.insert")] == 1
    assert used[("general", "thumbnails.set")] == 50
    assert used[("general", "videos.list")] >= 1
    assert not [k for k in used if k[1] == "search.list"]
    for method, (bucket, _) in api.QUOTA.items():
        api.reserve_quota(conn, method)
    assert {r["b"] for r in conn.execute("SELECT DISTINCT bucket::text AS b FROM youtube_quota_ledger")} == {
        "videos_insert", "search_list", "general", "videos_batch_get_stats"}


def test_uploads_are_staggered_and_capped_per_day(conn, fake, objects):
    first = ready_video(conn, fake, objects, key="synthetic:a")
    second = ready_video(conn, fake, objects, key="synthetic:b")
    config = settings(fake.url, objects, gap=timedelta(minutes=30))
    step(conn, config)
    conn.execute("UPDATE videos SET lease_expires_at = NULL")
    conn.execute("UPDATE videos SET created_at = now() + interval '1 hour' WHERE id = %s", (first,))
    Worker(conn, "w", {"uploading": Uploader(config).uploading}).run_once()
    assert inserts(fake) == 1 and state(conn, second)["state"] == "uploading"
    wait = conn.execute("SELECT %s - now() AS d", (state(conn, second)["lease_expires_at"],)).fetchone()["d"]
    assert timedelta(minutes=28) < wait <= timedelta(minutes=30)

    conn.execute("UPDATE upload_attempts SET session_opened_at = now() - interval '31 minutes' "
                 "WHERE session_opened_at IS NOT NULL")
    drive(conn, config, second)
    assert inserts(fake) == 2


def test_one_upload_a_day_per_channel(conn, fake, objects):
    video_id = ready_video(conn, fake, objects)
    config = settings(fake.url, objects)
    drive(conn, config, video_id)
    row = state(conn, video_id)
    other = conn.execute(
        "INSERT INTO videos (idempotency_key, channel_id, series_id, show_bible_version_id, kind) "
        "VALUES ('synthetic:2',%s,%s,%s,'long_form') RETURNING id",
        (row["channel_id"], row["series_id"], row["show_bible_version_id"])).fetchone()["id"]
    today = conn.execute("SELECT count(*) AS n FROM upload_attempts WHERE session_opened_at IS NOT NULL").fetchone()["n"]
    assert today == 1 and state(conn, other)["state"] == "queued"


def test_two_channels_stay_separate_and_a_revoked_one_does_not_stop_the_other(conn, fake, objects, caplog):
    caplog.set_level(logging.DEBUG)
    a = ready_video(conn, fake, objects, key="synthetic:a", youtube_channel="UC-aviation")
    b = ready_video(conn, fake, objects, key="synthetic:b", youtube_channel="UC-travel")
    secrets = list(fake.refresh)
    fake.refresh = {t: c for t, c in fake.refresh.items() if c != "UC-aviation"}       # revoked
    config = settings(fake.url, objects)
    worker = Worker(conn, "w", Uploader(config).handlers())
    for _ in range(8):          # the channel that needs reconnecting waits; it does not block the queue
        worker.run_once()
    assert state(conn, b)["state"] == "soaking"
    assert [v["snippet"]["channelId"] for v in fake.videos] == ["UC-travel"]
    blocked = state(conn, a)
    assert blocked["state"] == "uploading" and blocked["hold"] is None
    alert, = conn.execute("SELECT * FROM alert_events WHERE channel_id = %s", (blocked["channel_id"],)).fetchall()
    assert alert["title"].startswith("Reconnect YouTube")
    assert check(conn, config) == 1

    stored = b"".join(bytes(r["refresh_token_enc"]) for r in conn.execute("SELECT * FROM oauth_credentials"))
    everything = caplog.text + str(conn.execute("SELECT * FROM alert_events").fetchall()) + str(
        conn.execute("SELECT * FROM upload_attempts").fetchall())
    assert not [s for s in secrets + list(fake.access) if s in everything or s.encode() in stored]
    assert "upload_id=secret" not in everything


def test_a_token_row_copied_to_another_channel_does_not_open():
    vault = Vault(KEY)
    sealed = vault.seal("token", "refresh:channel-a")
    with pytest.raises(Exception):
        vault.open(sealed, "refresh:channel-b")


def test_a_rejected_video_trips_the_brand_safety_breaker(conn, fake, objects):
    video_id = ready_video(conn, fake, objects)
    fake.upload_status = "rejected"
    video = drive(conn, settings(fake.url, objects), video_id)
    assert video["hold"] == "brand_safety_or_claim" and video["state"] == "processing" and not fake.thumbnails


def consent_as(fake, channel_id):
    """Plays the browser: approves and returns to the loopback redirect."""
    def get_code(auth_url, state):
        url = auth_url("http://127.0.0.1:9999")
        query = parse_qs(urlsplit(url).query)
        assert query["access_type"] == ["offline"] and query["code_challenge_method"] == ["S256"]
        fake.challenge = query["code_challenge"][0]
        fake.codes["code-1"] = channel_id
        return "code-1", "http://127.0.0.1:9999"
    return get_code


def test_connect_binds_each_channel_to_its_own_account(conn, fake):
    def connect(brand, account, channel, agree=True):
        return connect_channel(conn, brand, account, Vault(KEY), CLIENT, fake.endpoints,
                               confirm=lambda q: agree, get_code=consent_as(fake, channel))

    assert connect("Blueprint", "one@example.invalid", "UC-one") == "UC-one"
    with pytest.raises(ConnectError, match="already belongs"):
        connect("Maps", "one@example.invalid", "UC-two")
    with pytest.raises(ConnectError, match="already belongs"):
        connect("Maps", "two@example.invalid", "UC-one")
    with pytest.raises(ConnectError, match="bound to UC-one"):
        connect("Blueprint", "one@example.invalid", "UC-two")
    with pytest.raises(ConnectError, match="cancelled"):
        connect("Maps", "two@example.invalid", "UC-two", agree=False)
    connect("Maps", "two@example.invalid", "UC-two")
    connect("Blueprint", "one@example.invalid", "UC-one")          # reconnecting replaces the token
    rows = conn.execute("SELECT c.brand_name, c.youtube_channel_id, c.autopilot_consent_at, o.* FROM channels c "
                        "JOIN oauth_credentials o ON o.channel_id = c.id ORDER BY 1").fetchall()
    assert [(r["brand_name"], r["youtube_channel_id"]) for r in rows] == [("Blueprint", "UC-one"), ("Maps", "UC-two")]
    for r in rows:
        token = Vault(KEY).open(r["refresh_token_enc"], f"refresh:{r['channel_id']}")
        assert fake.refresh[token] == r["youtube_channel_id"] and r["autopilot_consent_at"]


def test_the_loopback_listener_only_accepts_our_state(capsys):
    def browser(redirect):
        for query in ("code=evil&state=wrong", "code=good&state=s3cret"):
            try:
                urllib.request.urlopen(f"{redirect}/?{query}", timeout=5).read()
            except urllib.error.HTTPError:
                pass

    def auth_url(redirect):
        threading.Thread(target=browser, args=(redirect,), daemon=True).start()
        return "https://accounts.example.invalid/auth"

    code, redirect = loopback_code(auth_url, "s3cret", timeout=10)
    assert code == "good" and redirect.startswith("http://127.0.0.1:")
    assert "good" not in capsys.readouterr().err


def test_the_source_has_no_path_to_public():
    source = "".join(p.read_text() for p in Path(api.__file__).parent.glob("*.py"))
    assert not re.search(r"[\"']public[\"']|videos\.update|publishAt", source)
