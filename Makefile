PY ?= .venv/bin/python
export PYTHON = $(abspath $(PY))

.PHONY: setup test test-db test-py contracts migrate dev label candidates calibrate

setup:
	python3 -m venv .venv
	.venv/bin/pip install -e ".[dev,models]"
	pnpm install

test: test-db test-py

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
