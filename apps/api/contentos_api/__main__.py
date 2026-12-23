import os

import uvicorn

host = os.environ.get("HOST", "127.0.0.1")
if host not in ("127.0.0.1", "::1", "localhost") and not os.environ.get("LABEL_TOKEN"):
    raise SystemExit("LABEL_TOKEN is required when the page listens beyond this machine")
# Access logs would record the ?token= link.
uvicorn.run("contentos_api.app:app", host=host, port=int(os.environ.get("PORT", "8000")), access_log=False)
