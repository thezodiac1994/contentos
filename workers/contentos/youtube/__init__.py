"""YouTube uploads (spec sections 5.2, 5.5, 12.1). Videos are only ever uploaded as unlisted.

Wire in with `Worker(conn, id, {**pipeline_handlers, **Uploader(Settings.from_env()).handlers()})`.
"""
from .api import Endpoints
from .upload import Settings, Uploader

__all__ = ["Endpoints", "Settings", "Uploader"]
