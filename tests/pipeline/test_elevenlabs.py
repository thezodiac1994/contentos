"""The ElevenLabs adapter against a mock of its HTTP API. No key and no network; all data is synthetic."""
import json
import subprocess
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest

from contentos.pipeline import elevenlabs, thumbnails
from contentos.pipeline.machine import ProvenanceError, Worker
from contentos.pipeline.production import Production
from contentos.router import router as routing
from contentos.router.providers import ProviderRejected, ProviderUncertain
from contentos.router.router import ModelRouter, NarrationLost, SpendCapExceeded
from contentos.youtube.api import Endpoints

from .test_handlers import QUILL, Model, fake_embed, objects, run, seed, video  # noqa: F401

TEXT = "The mail boat waited for the tide before it left the harbour."
VOICE = "synthetic-voice"


@pytest.fixture(scope="module")
def mp3(tmp_path_factory):
    path = tmp_path_factory.mktemp("mp3") / "tone.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=200:duration=4", str(path)],
                   check=True)
    return path.read_bytes()


@dataclass
class Fake:
    audio: bytes
    tier: str = "creator"
    history: list = field(default_factory=list)
    posts: list = field(default_factory=list)
    lose_reply: int = 0      # the audio is made, the answer never arrives
    status: int = 200
    history_down: bool = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/user/subscription":
            return httpx.Response(200, json={"tier": self.tier})
        if path.startswith("/v1/text-to-speech/"):
            body = json.loads(request.content)
            self.posts.append(body["text"])
            if self.status != 200:
                return httpx.Response(self.status, json={"detail": "synthetic refusal"})
            item = {"history_item_id": f"h{len(self.history)}", "request_id": f"r{len(self.history)}",
                    "text": body["text"], "voice_id": path.rsplit("/", 1)[1]}
            self.history.append(item)
            if self.lose_reply:
                self.lose_reply -= 1
                raise httpx.ReadTimeout("synthetic timeout", request=request)
            return httpx.Response(200, content=self.audio,
                                  headers={"request-id": item["request_id"], "character-cost": str(len(body["text"]))})
        if path == "/v1/history":
            if self.history_down:
                return httpx.Response(503)
            return httpx.Response(200, json={"history": self.history, "has_more": False})
        if path.startswith("/v1/history/"):
            return httpx.Response(200, content=self.audio)
        return httpx.Response(404)


def adapter(fake, router, video_id=None, **kw):
    return elevenlabs.ElevenLabsTTS("synthetic-key", transport=httpx.MockTransport(fake), **kw).bound(router, video_id)


def speak(tts, tmp_path, text=TEXT, **kw):
    return tts.synthesize(text, VOICE, tmp_path / "out.wav", target_wpm=150, **kw)


def spent(conn):
    return conn.execute("SELECT status::text AS status, reserved_usd, actual_usd, billed_units, tier::text AS tier "
                        "FROM token_ledger ORDER BY created_at").fetchall()


def test_narration_is_reserved_bought_once_and_receipted(conn, tmp_path, mp3):
    fake = Fake(mp3)
    tts = adapter(fake, ModelRouter(conn, {}))
    first = speak(tts, tmp_path)
    again = speak(tts, tmp_path)
    assert fake.posts == [TEXT] and first.duration_s == again.duration_s > 0
    usd = (Decimal("0.08") * len(TEXT) / 1000).quantize(Decimal("0.000001"))
    assert spent(conn) == [{"status": "settled", "reserved_usd": usd, "actual_usd": usd,
                            "billed_units": len(TEXT), "tier": "tts"}]
    assert (first.source["ai_provider"], first.source["ai_model"]) == ("elevenlabs", "eleven_multilingual_v2")
    receipt = (thumbnails.object_dir() / first.source["receipt_object_key"]).read_text()
    for evidence in ("account plan when generated: creator", "elevenlabs.io/terms-of-use", "request_id: r0",
                     "commercial license"):
        assert evidence in receipt
    assert "synthetic-key" not in receipt + repr(tts)


def test_an_answer_that_never_arrived_is_fetched_from_history_not_bought_again(conn, tmp_path, mp3):
    fake = Fake(mp3, lose_reply=1)
    router = ModelRouter(conn, {})
    with pytest.raises(ProviderUncertain):
        speak(adapter(fake, router), tmp_path)
    assert [r["status"] for r in spent(conn)] == ["reserved"]  # what a kill at this point leaves too
    speak(adapter(fake, ModelRouter(conn, {})), tmp_path)
    assert len(fake.posts) == 1 and [r["status"] for r in spent(conn)] == ["settled"]


def test_nothing_is_bought_while_history_cannot_answer(conn, tmp_path, mp3):
    fake = Fake(mp3, lose_reply=1, history_down=True)
    tts = adapter(fake, ModelRouter(conn, {}))
    for _ in range(3):
        with pytest.raises(ProviderUncertain):
            speak(tts, tmp_path)
    assert len(fake.posts) == 1


def test_a_lost_file_is_recovered_and_audio_nobody_has_is_not_rebought(conn, tmp_path, mp3):
    fake = Fake(mp3)
    tts = adapter(fake, ModelRouter(conn, {}))
    speak(tts, tmp_path)
    for path in (thumbnails.object_dir() / "narration").iterdir():
        path.unlink()
    speak(tts, tmp_path)
    assert len(fake.posts) == 1
    for path in (thumbnails.object_dir() / "narration").iterdir():
        path.unlink()
    fake.history.clear()
    with pytest.raises(NarrationLost):
        speak(tts, tmp_path)
    assert len(fake.posts) == 1


def test_a_request_the_provider_never_made_is_sent_again_after_a_wait(conn, tmp_path, mp3, monkeypatch):
    fake = Fake(mp3, lose_reply=1)
    tts = adapter(fake, ModelRouter(conn, {}))
    with pytest.raises(ProviderUncertain):
        speak(tts, tmp_path)
    fake.history.clear()
    with pytest.raises(ProviderUncertain, match="still be running"):
        speak(tts, tmp_path)
    monkeypatch.setattr(routing, "SPEECH_IN_FLIGHT", timedelta(0))
    speak(tts, tmp_path)
    assert len(fake.posts) == 2 and [r["status"] for r in spent(conn)] == ["released", "settled"]


def test_a_retake_of_the_same_words_is_not_confused_with_the_first(conn, tmp_path, mp3):
    fake = Fake(mp3)
    tts = adapter(fake, ModelRouter(conn, {}))
    speak(tts, tmp_path)
    fake.lose_reply = 1
    with pytest.raises(ProviderUncertain):
        speak(tts, tmp_path, take=1)
    # History holds two items with these words; both carry the same audio here, so neither may stand in for take 1.
    with pytest.raises(ProviderUncertain):
        speak(tts, tmp_path, take=1)
    assert len(fake.posts) == 2


def test_the_free_plan_refusals_and_caps_cost_nothing(conn, tmp_path, mp3):
    free = Fake(mp3, tier="free")
    with pytest.raises(ProvenanceError, match="commercial"):
        speak(adapter(free, ModelRouter(conn, {})), tmp_path)
    assert free.posts == [] and spent(conn) == []

    refused = Fake(mp3, status=401)
    with pytest.raises(ProviderRejected):
        speak(adapter(refused, ModelRouter(conn, {})), tmp_path)
    assert [r["status"] for r in spent(conn)] == ["released"]

    conn.execute("UPDATE spend_caps SET cap_usd = 0.001 WHERE period = 'day'")
    capped = Fake(mp3)
    with pytest.raises(SpendCapExceeded):
        speak(adapter(capped, ModelRouter(conn, {})), tmp_path, text=TEXT + " Twice over.")
    assert capped.posts == []


def to_preflight(conn, production, model=None, wpm=150):
    """A synthetic video taken as far as `rendering`, without paying for a render."""
    a = seed(conn, {**QUILL, "voice_id": VOICE, "target_wpm": wpm}, "Vellum tolls at the Quillby lock")
    run(conn, model)
    worker = Worker(conn, "w1", {k: v for k, v in production.handlers().items()
                                 if k in ("voicing", "mastering", "provenance_check")},
                    router=ModelRouter(conn, {}))
    for _ in range(8):
        worker.run_once()
    return a


def preflight(conn, production, video_id):
    from contentos.pipeline.machine import Context

    conn.execute("UPDATE videos SET master_object_key = 'masters/none.mp4' WHERE id = %s", (video_id,))
    ctx = Context(conn, video(conn, video_id), None, "w1", "10 minutes")
    production.preflight(ctx)


class SteadyPace(elevenlabs.ElevenLabsTTS):
    """The mock's audio is a fixed tone, so stretch it to the pace the mastering step expects."""

    def bound(self, router, video_id):
        out = super().bound(router, video_id)
        paid = out.synthesize

        def synthesize(text, voice_id, out_path, **kw):
            speech = paid(text, voice_id, out_path, **kw)
            seconds = len(text.split()) / kw["target_wpm"] * 60
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=220:duration={seconds}",
                            "-ar", "48000", "-ac", "1", str(out_path)], check=True)
            return type(speech)(out_path, seconds, speech.source)

        out.synthesize = synthesize
        return out


def test_preflight_takes_a_real_voice_and_refuses_the_placeholder(conn, mp3):
    real = Production(SteadyPace("synthetic-key", transport=httpx.MockTransport(Fake(mp3))))
    a = to_preflight(conn, real)
    assert video(conn, a)["state"] == "rendering", video(conn, a)["hold_reason"]
    row = conn.execute(
        "SELECT DISTINCT a.ai_provider, a.status::text AS status, a.license_url, a.receipt_object_key IS NOT NULL "
        "AS receipt FROM video_assets va JOIN asset_provenance a ON a.id = va.asset_id WHERE va.role = 'voice'"
    ).fetchall()
    assert row == [{"ai_provider": "elevenlabs", "status": "verified", "license_url": elevenlabs.TERMS_URL,
                    "receipt": True}]
    with pytest.raises(Exception, match="master file is missing"):  # past the voice gate
        preflight(conn, real, a)


def test_preflight_fails_a_placeholder_voice_unless_bound_for_the_fake_server(conn):
    # flite reads the invented words slowly, so this show asks for a slow pace.
    a = to_preflight(conn, Production(), wpm=105)
    assert video(conn, a)["state"] == "rendering", video(conn, a)["hold_reason"]
    for youtube in (None, Endpoints()):
        with pytest.raises(ProvenanceError, match="placeholder voice"):
            preflight(conn, Production(youtube=youtube), a)
    local = "http://127.0.0.1:1"
    with pytest.raises(Exception, match="master file is missing"):
        preflight(conn, Production(youtube=Endpoints(local, local, local, local)), a)
    # One real URL among local ones is not the fake server.
    with pytest.raises(ProvenanceError):
        preflight(conn, Production(youtube=Endpoints(local, Endpoints().upload, local, local)), a)
