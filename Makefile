PY ?= .venv/bin/python
export PYTHON = $(abspath $(PY))

.PHONY: setup test typecheck e2e worker test-db test-py contracts migrate dev label candidates calibrate doctor

# Verify local or container worker environment for ContentOS.
doctor:
	@echo "=== ContentOS Worker Doctor ==="
	@status=0; \
	check_cmd() { \
		name="$$1"; bin="$$2"; \
		if command -v "$$bin" >/dev/null 2>&1; then \
			echo "[OK]   $$name -> $$(command -v "$$bin")"; \
		else \
			echo "[FAIL] $$name ($$bin not found on PATH)"; \
			status=1; \
		fi; \
	}; \
	check_cmd "Python" "python3"; \
	check_cmd "ffmpeg" "ffmpeg"; \
	check_cmd "tesseract" "tesseract"; \
	check_cmd "Node" "node"; \
	check_cmd "pnpm" "pnpm"; \
	if python3 -m pytest --version >/dev/null 2>&1; then \
		echo "[OK]   pytest -> $$(python3 -m pytest --version | head -n 1)"; \
	else \
		echo "[FAIL] pytest (python3 -m pytest not available)"; \
		status=1; \
	fi; \
	if [ -n "$$REMOTION_DIR" ] && [ -d "$$REMOTION_DIR" ]; then \
		echo "[OK]   REMOTION_DIR -> $$REMOTION_DIR"; \
	elif [ -d "packages/remotion" ]; then \
		echo "[WARN] REMOTION_DIR unset (defaulting to ./packages/remotion)"; \
	else \
		echo "[FAIL] REMOTION_DIR unset and ./packages/remotion not found"; \
		status=1; \
	fi; \
	if [ -n "$$CONTENTOS_YT_CLIENT_SECRETS" ] && [ -f "$$CONTENTOS_YT_CLIENT_SECRETS" ]; then \
		echo "[OK]   CONTENTOS_YT_CLIENT_SECRETS -> $$CONTENTOS_YT_CLIENT_SECRETS"; \
	else \
		echo "[WARN] CONTENTOS_YT_CLIENT_SECRETS unset or file missing (YouTube upload disabled)"; \
	fi; \
	exit $$status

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
