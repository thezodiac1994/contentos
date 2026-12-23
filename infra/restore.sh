#!/usr/bin/env bash
set -euo pipefail

# ContentOS restore script: verifies SHA-256 checksums and restores PostgreSQL + optional local objects.
# Requires --confirm because restoring overwrites the target database.

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <backup-dir> --confirm" >&2
  exit 2
fi

BACKUP_DIR="$1"
CONFIRM="${2:-}"
if [[ "${CONFIRM}" != "--confirm" ]]; then
  echo "Refusing to overwrite database without explicit --confirm flag." >&2
  echo "Usage: $0 <backup-dir> --confirm" >&2
  exit 2
fi

if [[ ! -f "${BACKUP_DIR}/db.dump" || ! -f "${BACKUP_DIR}/SHA256SUMS" ]]; then
  echo "Invalid backup directory: missing db.dump or SHA256SUMS in ${BACKUP_DIR}" >&2
  exit 1
fi

echo "[restore] Verifying SHA-256 checksums..."
(cd "${BACKUP_DIR}" && sha256sum -c SHA256SUMS)

if [[ -n "${DATABASE_URL:-}" ]]; then
  PREFIX=""
  if [[ -n "${CONTENTOS_DB_SCHEMA:-}" ]]; then
    PREFIX="${CONTENTOS_DB_SCHEMA}."
    # --clean drops whatever the dump holds; refuse one that reaches into another app's tables.
    if pg_restore --list "${BACKUP_DIR}/db.dump" | grep -qE ' (TABLE|TYPE|FUNCTION|SCHEMA) (- )?public '; then
      echo "This dump holds public objects; refusing to restore it over a shared database." >&2
      exit 1
    fi
  fi
  echo "[restore] Restoring PostgreSQL via DATABASE_URL..."
  pg_restore --clean --if-exists --no-owner --no-privileges \
    --dbname="${DATABASE_URL}" "${BACKUP_DIR}/db.dump"
  echo "[restore] Verification query:"
  psql "${DATABASE_URL}" -c "SELECT count(*) AS channels FROM ${PREFIX}channels; SELECT count(*) AS videos FROM ${PREFIX}videos;"
else
  COMPOSE_FILE="${COMPOSE_FILE:-$(dirname "$0")/compose.yaml}"
  PG_USER="${POSTGRES_USER:-contentos}"
  PG_DB="${POSTGRES_DB:-contentos}"
  echo "[restore] Restoring PostgreSQL via docker compose (${COMPOSE_FILE})..."
  docker compose -f "${COMPOSE_FILE}" exec -T db \
    pg_restore --clean --if-exists --no-owner --no-privileges -U "${PG_USER}" -d "${PG_DB}" \
    < "${BACKUP_DIR}/db.dump"
fi

if [[ -f "${BACKUP_DIR}/objects.tar.gz" && -n "${CONTENTOS_OBJECT_DIR:-}" ]]; then
  echo "[restore] Restoring objects into ${CONTENTOS_OBJECT_DIR}..."
  mkdir -p "${CONTENTOS_OBJECT_DIR}"
  tar -xzf "${BACKUP_DIR}/objects.tar.gz" -C "${CONTENTOS_OBJECT_DIR}"
fi

echo "[restore] Complete."
