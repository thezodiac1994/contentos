# ContentOS

Milestone 1: a topic with sources becomes a mastered episode and one Short, uploaded as unlisted. Nothing calls
a paid API unless you put a key in the environment, and nothing talks to YouTube until you connect a channel
(`docs/youtube-setup.md`). There is no real speech provider yet: narration is an offline placeholder voice.
The spec is `ARCHITECTURE.md` in the project library.

## Run it all

```bash
make setup
make e2e     # fictional topic -> episode + Short on a fake YouTube, files in data/e2e (about 5 minutes)
make test    # type-check, schema tests, unit tests, media checks and the end-to-end acceptance tests
make worker  # the real queue worker; resumes where it stopped
python -m contentos.pipeline.run --force-restart <video-id>  # skip retry backoff (Retry if held)
```

Windows worker and first-upload pitfalls: `docs/windows-production-runbook.md`.  
Creative review via Gemini (Drive + GitHub): `docs/gemini-video-review.md`.

## Layout

| Path | What it holds |
|---|---|
| `db/migrations/` | `0001` is Appendix A of the spec; `0002` adds what labelling needs |
| `packages/contracts/` | JSON Schemas and the generated TypeScript (`make contracts` also writes the Pydantic types) |
| `workers/contentos/router/` | ModelRouter: reservations, spend caps, checkpointed results, Anthropic and OpenAI adapters |
| `workers/contentos/pipeline/` | State machine, the step handlers up to upload, the asset ledger and the worker process |
| `workers/contentos/quality/` | The quality lab: checks, judges, labels, calibration |
| `workers/contentos/media/`, `packages/remotion/` | Voice interface, mastering, Shorts selection and the compositions |
| `workers/contentos/youtube/` | Resumable unlisted uploads and channel authorization |
| `workers/contentos/ops/`, `apps/web/` | Telegram alerts and the phone home screen |
| `apps/api/` | The labelling page and the home screen's API |
| `shows/placeholder-show/` | A fictional show bible. No niche has been chosen |
| `policies/` | Price book, profiles, brand-safety word lists, candidate subjects |
| `infra/` | The Compose stack, backup and restore, and a local Postgres helper |

## Setup

With Docker:

```bash
cp .env.example .env        # set POSTGRES_PASSWORD, LABEL_TOKEN and CONTENTOS_SIGNING_SECRET
docker compose --env-file .env -f infra/compose.yaml up --build
```

Open <https://localhost/> for the app and <https://localhost/label?token=YOUR_TOKEN> for labelling.

Without Docker (Ubuntu 24.04):

```bash
sudo apt-get install postgresql-16 postgresql-16-pgvector tesseract-ocr ffmpeg espeak-ng python3-venv
make setup
make label                  # http://localhost:8000/label
```

Rendering needs Node.js, pnpm, and a `pnpm install` at the repo root (the worker shells out to Remotion under
`packages/remotion`). `make setup` installs the JavaScript deps on Linux and macOS; on Windows install Node and
pnpm yourself, then run `pnpm install` and `cd packages/remotion && pnpm exec remotion browser ensure`.

`make label` keeps its database in `data/pg` and stops it when you press Ctrl-C. Set `DATABASE_URL`
to use your own Postgres 15+ with pgvector instead.

On a phone on the same trusted Wi-Fi:

```bash
HOST=0.0.0.0 LABEL_TOKEN="$(openssl rand -hex 16)" sh -c 'echo $LABEL_TOKEN; make label'
```

Then open `http://<computer-ip>:8000/label?token=<token>`. This is plain HTTP, so use it only at home.

## Sign-in and intake

The app uses passkeys for at most two people. Make the first one-time code on the server, then enter it
at `/signin` (it lasts 15 minutes and works once):

```bash
python -m contentos.auth bootstrap --name "Your name"
```

`CONTENTOS_RP_ORIGIN` must be exactly the address in the browser: requests from any other origin are
refused. Secrets have no defaults; `CONTENTOS_SIGNING_SECRET` must be set for media links, and
`CONTENTOS_CLI_TOKEN` (optional, for scripts) must be at least 16 random characters.

Add work from `/intake` or the command line. A figure in a script can only be traced to a source whose
quoted passage you give, and a long video needs at least five sources:

```bash
python -m contentos.intake add-channel --bible show_bible.json --confirm
python -m contentos.intake add-topic --channel "Name" --headline "..." --source "Title|URL|Quoted passage"
python -m contentos.intake queue-video --channel "Name" --topic-id <id>
python -m contentos.youtube connect --channel "Name" --google-account you@example.com
```

A new channel starts paused; the factory switch on the home screen starts it.

## Gemini packets

Packaging and script drafts can come from the Gemini app in place of the paid model call. Sign in, open
`/gemini` (linked from `/intake`), tap **Copy for Gemini**, run the prompt in Gemini, paste the whole answer
back and tap **Save packet**. A packet is refused unless its step and input ID match the video's current input
and its output passes the step's schema. ContentOS never calls Gemini.

- Packaging can be pasted while a video is `queued` or `packaging`, a script while it is `scripting`.
- With `ANTHROPIC_API_KEY` set, a step runs as soon as the worker reaches it, so pause the channel first if
  you mean to supply it by hand (new channels start paused).
- Only these two drafts are covered. The critiques that follow still need a model key.
- Shorts cut from an episode take no packets.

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

## Keys, profiles and spend

Keys are read from `ANTHROPIC_API_KEY` and `OPENAI_API_KEY` and nowhere else. `CONTENTOS_PROFILE` is `dev`
by default: Sonnet for writing, and the database's day and month caps are lowered to $5 and $30.
`production` uses the spec's models. A profile never raises a cap; to raise one, update `spend_caps`.
Prices and their sources are in `policies/price_book.yaml`.

With a key, write candidates to label (18 calls; it prints the estimate and asks first):

```bash
make candidates ARGS=--dry-run          # estimate only, no key needed
make candidates ARGS="--cap-usd 2"      # stops at the cap; a rerun does not pay twice
python -m contentos.quality calibrate uniqueness --use-models --cap-usd 5
```

Candidates are model output, not labels. Voice clips and human narration references come from you.
The uniqueness judge searches the web up to 6 times per example, so calibrating 60 costs up to about
$3.60 in searches alone.

## The steps up to voicing

`contentos.pipeline.handlers.Pipeline().handlers()` plugs into `Worker`. It needs a video with a topic whose
`sources` hold at least five `{"title", "url"}` records; the script may cite nothing else. Channels differ
only by show bible. There is no worker daemon yet, and voicing onwards is not wired.

## Narration, alignment and the diagram guard

A video whose narration came from anything but a real provider (`elevenlabs`) fails pre-flight and is
refused by the uploader, unless the upload URLs all point at this machine (the fake YouTube server). No
setting turns this off.

To narrate for real, set `CONTENTOS_TTS=elevenlabs`, `ELEVENLABS_API_KEY` and a voice id, and install the
aligner: `pip install torch==2.8.0 torchaudio==2.8.0 torchvision==0.23.0 --index-url
https://download.pytorch.org/whl/cpu`, then `pip install -e ".[align]"`. It also needs NLTK's `punkt_tab`
data. Audio is cached under `objects/narration` with a licence receipt under `objects/receipts`; keep
both, since losing them means asking ElevenLabs' history for the file again.

Maps take place names ("Town, Country") and get coordinates from Natural Earth. It lists about 7,300
towns, so small places are missing. A figure shown on screen must appear in the `excerpt`, `text`,
`notes` or `title` of a topic source that the scene cites, or be a declared calculation.

## Tests

```bash
make test-db    # fresh database, migrations, behavioural schema tests
make test-py    # state machine, router, quality lab, labelling page
make test       # both
CONTENTOS_LOCAL_MODELS=1 make test-py   # also runs MiniLM and Whisper (downloads about 230 MB once)
```
