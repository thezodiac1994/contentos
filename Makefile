PY ?= .venv/bin/python
export PYTHON = $(abspath $(PY))

.PHONY: setup test typecheck e2e worker test-db test-py contracts migrate dev label candidates calibrate

setup:
	python3 -m venv .venv
	.venv/bin/pip install -e ".[dev,models]"
	pnpm install

# Everything: TypeScript types (generated ones included), the schema tests, then pytest, which covers
# the pipeline, uploads (never skipped), media and the end-to-end acceptance run. Allow ten minutes.
test: typecheck test-db test-py

typecheck:
	pnpm -r --if-present typecheck

# A fictional topic to an episode and a Short on the fake YouTube; see tests/e2e/sample.py.
e2e:
	infra/pg.sh --ephemeral $(PY) -m tests.e2e.sample data/e2e

# The queue worker. Needs DATABASE_URL or a local Postgres in data/pg.
worker:
	infra/pg.sh $(PY) -m contentos.pipeline.run

test-db:
	infra/pg.sh --ephemeral tests/db/run_schema_tests.sh

test-py:
	infra/pg.sh --ephemeral $(PY) -m pytest -q

contracts:
	pnpm contracts:generate
	$(PY) packages/contracts/scripts/generate_py.py

migrate:
	infra/pg.sh $(PY) -m contentos.db migrate

label:
	infra/pg.sh sh -c '$(PY) -m contentos.db migrate && $(PY) -m contentos_api'

# make candidates ARGS=--dry-run
candidates:
	infra/pg.sh sh -c '$(PY) -m contentos.db migrate && $(PY) -m contentos.quality candidates $(ARGS)'

calibrate:
	infra/pg.sh sh -c '$(PY) -m contentos.db migrate && $(PY) -m contentos.quality calibrate $(ARGS)'
