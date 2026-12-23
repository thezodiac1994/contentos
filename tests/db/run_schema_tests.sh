#!/usr/bin/env bash
# Migrates a fresh database and runs the behavioural schema tests against it.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
py="${PYTHON:-python3}"
name="schema_test_$$"
psql="${PG_BINDIR:+$PG_BINDIR/}psql"
base="$DATABASE_URL"
"$psql" "$base" -qc "CREATE DATABASE $name"
trap '"$psql" "$base" -qc "DROP DATABASE $name WITH (FORCE)"' EXIT
url="$("$py" -c 'import sys; from psycopg.conninfo import make_conninfo as m; print(m(sys.argv[1], dbname=sys.argv[2]))' "$base" "$name")"
DATABASE_URL="$url" "$py" -m contentos.db migrate
"$psql" "$url" -v ON_ERROR_STOP=1 -f "$here/schema_tests.sql" 2>&1 >/dev/null | tee "/tmp/$name.log"
echo "schema tests: $(grep -c 'PASS  ' "/tmp/$name.log") passed"
rm -f "/tmp/$name.log"
