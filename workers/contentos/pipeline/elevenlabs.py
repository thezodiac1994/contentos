"""ElevenLabs narration behind the TTS interface.

Audio is bought through `ModelRouter.narrate` (reserved against the caps first, at most once) and kept in
the object directory under a hash of everything that decides what is spoken, with a receipt of the licence
it was made under. Retries, revoicing for pace and Shorts read that copy.

Terms and endpoints as read on 2026-12-23:
  https://elevenlabs.io/terms-of-use (last updated 2026-10-09)
  https://elevenlabs.io/docs/help-center/legal/can-i-publish-the-content-i-generate-on-the-platform
  https://elevenlabs.io/docs/api-reference/text-to-speech/convert, .../history/list, .../user/subscription/get
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx

from contentos.media import ffmpeg
from contentos.media.tts import Speech, trim_and_fit
from contentos.pipeline import thumbnails
from contentos.pipeline.machine import ProvenanceError
from contentos.router.providers import ProviderRejected, ProviderUnavailable, ProviderUncertain

API = "https://api.elevenlabs.io"
DEFAULT_MODEL = "eleven_multilingual_v2"
# Available on every plan, and the history endpoint returns the same file.
OUTPUT_FORMAT = "mp3_44100_128"
TERMS_URL = "https://elevenlabs.io/terms-of-use"
PUBLISHING_URL = ("https://elevenlabs.io/docs/help-center/legal/"
                  "can-i-publish-the-content-i-generate-on-the-platform")
TERMS_EVIDENCE = f"""Terms of Use (last updated 09 October 2026), read 2026-12-23: {TERMS_URL}
"if you access or use our Services through a paid subscription plan (such a user, a "Paid User"), you may
use the Services for commercial purposes"
"as between you and ElevenLabs, you retain all rights in and to your Output."
Help centre, read 2026-12-23: {PUBLISHING_URL}
"All paid plans include a commercial license, provided you're not using Beta Services."
"""
# The paid narration is stretched only this far toward the show's pace; more would be audible.
SLOWEST, FASTEST = 0.9, 1.12
HISTORY_CLOCK_SKEW_S = 120


class ElevenLabsTTS:
    name = "elevenlabs"

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, voice_id: str | None = None,
                 transport: httpx.BaseTransport | None = None):
        self.model, self.voice_id = model, voice_id
        self.router = self.video_id = None
        self._client = httpx.Client(base_url=API, headers={"xi-api-key": api_key}, transport=transport,
                                    timeout=httpx.Timeout(120, connect=10))

    def __repr__(self) -> str:
        return f"ElevenLabsTTS(model={self.model!r})"

    @classmethod
    def from_env(cls) -> ElevenLabsTTS:
        key = os.environ.get("ELEVENLABS_API_KEY")
        if not key:
            raise SystemExit("CONTENTOS_TTS=elevenlabs needs ELEVENLABS_API_KEY")
        return cls(key, os.environ.get("ELEVENLABS_MODEL", DEFAULT_MODEL), os.environ.get("ELEVENLABS_VOICE_ID"))

    def bound(self, router, video_id) -> ElevenLabsTTS:
        """The same adapter, charging this router and video."""
        if router is None:
            raise ProviderUnavailable("paid narration needs a ModelRouter to reserve the cost")
        out = copy.copy(self)
        out.router, out.video_id = router, video_id
        return out

    def _voice(self, show_voice: str) -> str:
        if not show_voice.startswith(("fake:", "placeholder")):
            return show_voice
        if not self.voice_id:
            raise ProviderRejected("the show has no ElevenLabs voice and ELEVENLABS_VOICE_ID is not set")
        return self.voice_id

    def synthesize(self, text: str, voice_id: str, out_path: Path, *, target_wpm: int, take: int = 0) -> Speech:
        if self.router is None:
            raise ProviderUnavailable("paid narration needs a ModelRouter to reserve the cost")
        voice = self._voice(voice_id)
        identity = [self.name, self.model, voice, OUTPUT_FORMAT, text, take]
        key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        folder = thumbnails.object_dir() / "narration"
        audio, meta = folder / f"{key}.mp3", folder / f"{key}.json"

        def cached() -> bool:
            return (meta.is_file() and audio.is_file()
                    and json.loads(meta.read_text())["audio_sha256"] == hashlib.sha256(audio.read_bytes()).hexdigest())

        tier = None if cached() else self._paid_tier()

        def buy() -> None:
            reply = self._request("POST", f"/v1/text-to-speech/{voice}", params={"output_format": OUTPUT_FORMAT},
                                  json={"text": text, "model_id": self.model})
            if not reply.content:
                raise ProviderUncertain("ElevenLabs answered without audio")
            self._save(audio, meta, reply.content, text, voice, tier,
                       {"request_id": reply.headers.get("request-id"),
                        "character_cost": reply.headers.get("character-cost")})

        def recover(since: datetime) -> bool:
            # Earlier takes of the same words are in the history too; they are not this one.
            taken = {json.loads(p.read_text())["audio_sha256"] for p in folder.glob("*.json")
                     if p != meta and json.loads(p.read_text())["text"] == text}
            for item in self._history(voice, int(since.timestamp()) - HISTORY_CLOCK_SKEW_S):
                if item.get("text") != text:
                    continue
                found = self._request("GET", f"/v1/history/{item['history_item_id']}/audio").content
                if found and hashlib.sha256(found).hexdigest() not in taken:
                    self._save(audio, meta, found, text, voice, tier or self._paid_tier(),
                               {"request_id": item.get("request_id"), "history_item_id": item["history_item_id"]})
                    return True
            return False

        self.router.narrate(key, self.model, len(text), self.video_id, cached=cached, buy=buy, recover=recover)
        source = json.loads(meta.read_text())["source"]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        trim_and_fit(audio, text, out_path, target_wpm, SLOWEST, FASTEST)
        return Speech(out_path, ffmpeg.wav_duration_s(out_path), source)

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            reply = self._client.request(method, path, **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise ProviderUnavailable(f"ElevenLabs cannot be reached: {e}") from e
        except httpx.HTTPError as e:
            raise ProviderUncertain(f"no answer from ElevenLabs: {e}") from e
        if reply.status_code == 429:
            raise ProviderUnavailable("ElevenLabs is rate limiting")
        if reply.status_code >= 500:
            raise ProviderUncertain(f"ElevenLabs failed with {reply.status_code}")
        if reply.status_code != 200:
            raise ProviderRejected(f"ElevenLabs refused with {reply.status_code}: {reply.text[:300]}")
        return reply

    def _paid_tier(self) -> str:
        """Only a paid plan carries the right to publish commercially, so check before buying."""
        tier = str(self._request("GET", "/v1/user/subscription").json().get("tier") or "free")
        if tier == "free":
            raise ProvenanceError("the ElevenLabs account is on the free plan, which gives no commercial licence")
        return tier

    def _history(self, voice: str, after_unix: int):
        params = {"voice_id": voice, "model_id": self.model, "date_after_unix": after_unix, "source": "TTS",
                  "page_size": 100}
        while True:
            page = self._request("GET", "/v1/history", params=params).json()
            yield from page.get("history", [])
            if not page.get("has_more"):
                return
            params["start_after_history_item_id"] = page["last_history_item_id"]

    def _save(self, audio: Path, meta: Path, content: bytes, text: str, voice: str, tier: str, ids: dict) -> None:
        sha = hashlib.sha256(content).hexdigest()
        receipt = (f"ElevenLabs narration\n\naccount plan when generated: {tier}\nmodel: {self.model}\n"
                   f"voice: {voice}\naudio sha256: {sha}\ntext sha256: {hashlib.sha256(text.encode()).hexdigest()}\n"
                   + "".join(f"{k}: {v}\n" for k, v in ids.items() if v)
                   + f"saved: {datetime.now(timezone.utc).isoformat(timespec='seconds')}\n\n{TERMS_EVIDENCE}")
        receipt_key = f"receipts/{hashlib.sha256(receipt.encode()).hexdigest()}.txt"
        source = {"source_type": "original_ai_generated", "attribution_text": "Narration generated with ElevenLabs",
                  "ai_provider": self.name, "ai_model": self.model, "license_url": TERMS_URL,
                  "receipt_object_key": receipt_key}
        _write(thumbnails.object_dir() / receipt_key, receipt.encode())
        _write(audio, content)
        # Written last: its presence means the audio and the receipt are complete.
        _write(meta, json.dumps({"audio_sha256": sha, "text": text, "source": source, **ids}, indent=2).encode())


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    partial.write_bytes(content)
    os.replace(partial, path)
