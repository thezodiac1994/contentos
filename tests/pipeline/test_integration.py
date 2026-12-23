"""Checks on the joins between slices. Synthetic data only."""
from decimal import Decimal

from contentos.db import ROOT
from contentos.ops import OpsService, PostgresOpsBackend, PostgresOpsStore, TelegramChannelAdapter, TelegramConfig
from contentos.ops.outbox import deliver_pending_alerts
from contentos.ops.tests.test_telegram_adapter import FakeTelegramServer
from contentos.pipeline import ledger
from contentos.quality import lint
from contentos.router.factory import apply_caps


def test_every_slur_blocks_titles_thumbnails_and_narration():
    lines = (ROOT / "policies" / "slurs.txt").read_text().splitlines()
    terms = [line for line in lines if line and not line.startswith("#")]
    assert len(terms) > 40
    # Report positions, never the terms themselves.
    missed = [(number, surface) for number, term in enumerate(terms)
              for surface in ("title", "thumbnail", "narration")
              if not any(h["list"] == "slurs" for h in lint.hits(f"an invented {term} here", surface))]
    assert not missed


def test_the_map_data_is_imported_as_a_verified_public_domain_asset():
    record = ledger.map_record()
    assert (record["status"], record["source_type"]) == ("verified", "cc0_verified")
    assert record["license_url"] and (ROOT / record["receipt_object_key"]).is_file()
    assert "source_files" not in record


def test_a_notice_without_a_breaker_reaches_telegram_and_the_home_screen(db_url, conn):
    channel = conn.execute("INSERT INTO channels (brand_name, track) VALUES ('Synthetic','niche') RETURNING id"
                           ).fetchone()["id"]
    conn.execute("INSERT INTO alert_events (dedupe_key, channel_id, title, body) "
                 "VALUES ('youtube-auth:x',%s,'Reconnect YouTube: Synthetic','Uploads are waiting.')", (channel,))
    telegram = FakeTelegramServer()
    try:
        adapter = TelegramChannelAdapter(TelegramConfig(bot_token="t", webhook_secret="fake-secret",
                                                        allowed_chat_ids=frozenset({"1"}),
                                                        api_base_url=telegram.base_url))
        store = PostgresOpsStore(db_url)
        service = OpsService(channel=adapter, backend=PostgresOpsBackend(db_url), store=store)
        assert deliver_pending_alerts(conn, service, "1") == 1
    finally:
        telegram.stop()
    text = telegram.calls[0][1]["text"]
    assert text.startswith("ACTION NEEDED") and "Reconnect YouTube" in text
    cards = PostgresOpsBackend(db_url).get_home_data(store)["breakers"]
    assert [(c["title"], c["breaker"], c["actions"]) for c in cards] == [("Reconnect YouTube: Synthetic", None, [])]


def test_a_restart_does_not_undo_a_cap_a_person_raised(conn):
    conn.execute("UPDATE spend_caps SET cap_usd = 20, raised_at = now() WHERE period = 'day'")
    apply_caps(conn, {"caps": {"day": 5, "month": 30}})
    caps = {r["period"]: r["cap_usd"] for r in conn.execute(
        "SELECT period::text AS period, cap_usd FROM spend_caps WHERE period <> 'video'")}
    assert caps == {"day": Decimal("20"), "month": Decimal("30")}
