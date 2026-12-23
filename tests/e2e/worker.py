"""The real worker loop with fake providers: `python -m tests.e2e.worker DATABASE_URL YOUTUBE_URL CALL_LOG`."""
import json
import logging
import sys
import threading
from datetime import timedelta
from pathlib import Path

from contentos.pipeline.handlers import Pipeline
from contentos.pipeline.production import Production
from contentos.pipeline.run import serve
from contentos.router.factory import build_router
from contentos.router.providers import FakeProvider
from contentos.storage import object_store_from_env
from contentos.youtube.api import OAuthClient
from contentos.youtube.upload import CHUNK_UNIT, Settings, Uploader
from contentos.youtube.vault import Vault
from tests.e2e.harness import FIXTURE, TOKEN_KEY
from tests.pipeline.test_handlers import fake_embed
from tests.youtube.fake_youtube import endpoints_at


def main(url: str, youtube: str, call_log: str) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    def answer(request):
        with open(call_log, "a") as f:
            f.write(json.dumps({"task": request.task}) + "\n")
        return FIXTURE["answers"][request.task]

    settings = Settings(Vault(TOKEN_KEY), OAuthClient("client-id", "client-secret"), endpoints_at(youtube),
                        chunk_bytes=CHUNK_UNIT, gap=timedelta(0), store=object_store_from_env())
    handlers = {**Pipeline(embed=fake_embed, target_minutes=1.2).handlers(), 
                **Production(youtube=settings.endpoints, store=settings.store).handlers(),
               
                **Uploader(settings).handlers()}
    serve(url, "e2e-worker", handlers,
          lambda conn: build_router(conn, providers={"anthropic": FakeProvider(answer)}),
          threading.Event(), poll_s=0.5)


if __name__ == "__main__":
    main(*sys.argv[1:])
