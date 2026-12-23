"""Which narration may be published.

Only speech from a provider named here counts as real. Everything else, including every fake and any
file whose origin is not recorded, is a stand-in: it may be uploaded to the fake YouTube server on this
machine and nowhere else. There is deliberately no setting that switches this off.
"""
from __future__ import annotations

from dataclasses import fields
from urllib.parse import urlsplit

REAL_VOICE_PROVIDERS = ("elevenlabs",)
LOOPBACK = ("127.0.0.1", "::1")


def is_fake_youtube(endpoints) -> bool:
    """True only when every YouTube and Google URL points back at this machine."""
    return endpoints is not None and all(
        urlsplit(getattr(endpoints, f.name)).hostname in LOOPBACK for f in fields(endpoints))


def stand_in_voices(conn, video_id) -> list[str]:
    """Names of the stand-in providers behind any narration in this video's ledger."""
    rows = conn.execute(
        "SELECT DISTINCT coalesce(a.ai_provider, 'unknown') AS provider FROM video_assets va "
        "JOIN asset_provenance a ON a.id = va.asset_id WHERE va.video_id = %s AND va.role = 'voice' "
        "AND coalesce(a.ai_provider, '') <> ALL (%s) ORDER BY 1",
        (video_id, list(REAL_VOICE_PROVIDERS))).fetchall()
    return [r["provider"] for r in rows]
