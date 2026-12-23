# ContentOS

Milestone 1, first slice: the foundation and the offline quality lab. Nothing here calls a paid API,
talks to YouTube or deploys anything. The spec is `ARCHITECTURE.md` in the project library.

## Layout

| Path | What it holds |
|---|---|
| `db/migrations/` | `0001` is Appendix A of the spec; `0002` adds what labelling needs |
| `packages/contracts/` | JSON Schemas and the generated TypeScript (`make contracts` also writes the Pydantic types) |
| `workers/contentos/router/` | ModelRouter: reservations, spend caps, checkpointed results. Fake providers only |
| `workers/contentos/pipeline/` | State machine, leases, resumable steps, critique loops |
| `workers/contentos/quality/` | The quality lab: checks, judges, labels, calibration |
| `apps/api/` | The labelling page |
| `shows/placeholder-show/` | A fictional show bible. No niche has been chosen |
| `policies/` | Price book |
| `infra/` | Compose file for development and a local Postgres helper |

## Setup

With Docker:

```bash
cp .env.example .env        # set POSTGRES_PASSWORD and LABEL_TOKEN
docker compose --env-file .env -f infra/compose.yaml up --build
```

Open <http://localhost:8000/label?token=YOUR_TOKEN>. The port is published on this machine only.
To label from a phone without Docker, see below.

Without Docker (Ubuntu 24.04):

```bash
sudo apt-get install postgresql-16 postgresql-16-pgvector tesseract-ocr ffmpeg espeak-ng python3-venv
make setup
make label                  # http://localhost:8000/label
```

`make label` keeps its database in `data/pg` and stops it when you press Ctrl-C. Set `DATABASE_URL`
to use your own Postgres 15+ with pgvector instead.

On a phone on the same trusted Wi-Fi:

```bash
HOST=0.0.0.0 LABEL_TOKEN="$(openssl rand -hex 16)" sh -c 'echo $LABEL_TOKEN; make label'
```

Then open `http://<computer-ip>:8000/label?token=<token>`. This is plain HTTP, so use it only at home.

## Labelling

1. Add strong human narration to compare against (at least 3 of each):
   `python -m contentos.quality reference narration *.txt` and `reference voice *.wav`.
2. Add examples to judge, about 60 per check:

```bash
python -m contentos.quality import naturalness opening.txt      # also: grip, uniqueness
python -m contentos.quality import voice clip.wav --transcript "The exact words read."
python -m contentos.quality import packaging thumb.png --title "Title" --thumbnail-text "WORDS"
```

3. Label them on the page. Every third good and every third bad label is hidden from the judges for good.
4. `make calibrate` prints the report and writes `gold/reports/calibration.md`.

A check may block videos only with at least 40 of your labels, at least 80% agreement and at most 10%
of bad examples passed, both measured on the hidden third, with 5 or more good and 5 or more bad hidden.
Synthetic fixtures (`--synthetic`) never count. A fake judge never records anything.

Use `python -m contentos.quality` with the environment's interpreter (`.venv/bin/python`) and with
`DATABASE_URL` set for `calibrate`.

## Tests

```bash
make test-db    # fresh database, migrations, behavioural schema tests
make test-py    # state machine, router, quality lab, labelling page
make test       # both
CONTENTOS_LOCAL_MODELS=1 make test-py   # also runs MiniLM and Whisper (downloads about 230 MB once)
```
