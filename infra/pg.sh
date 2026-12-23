#!/usr/bin/env bash
# Run a command against a local Postgres. Uses DATABASE_URL if set; otherwise starts a
# private cluster (in data/pg, or a throwaway one with --ephemeral) and stops it afterwards.
set -euo pipefail
ephemeral=0
if [[ "${1:-}" == "--ephemeral" ]]; then ephemeral=1; shift; fi
if [[ -n "${DATABASE_URL:-}" ]]; then exec "$@"; fi

root="$(cd "$(dirname "$0")/.." && pwd)"
bin="${PG_BINDIR:-$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -1)}"
[[ -x "$bin/initdb" ]] || { echo "PostgreSQL 15+ with pgvector not found. Set PG_BINDIR or DATABASE_URL." >&2; exit 1; }

if (( ephemeral )); then dir="$(mktemp -d)/pg"; else dir="$root/data/pg"; fi
sock="$(mktemp -d)"
[[ -f "$dir/PG_VERSION" ]] || "$bin/initdb" -D "$dir" -U contentos --auth=trust >/dev/null
"$bin/pg_ctl" -D "$dir" -l "$dir.log" -w -o "-k $sock -c listen_addresses=''" start >/dev/null
cleanup() {
  "$bin/pg_ctl" -D "$dir" -m fast stop >/dev/null || true
  rm -rf "$sock"
  if (( ephemeral )); then rm -rf "$(dirname "$dir")"; fi
}
trap cleanup EXIT
"$bin/createdb" -h "$sock" -U contentos contentos 2>/dev/null || true
export DATABASE_URL="postgresql://contentos@/contentos?host=$sock"
export PG_BINDIR="$bin"
"$@"
