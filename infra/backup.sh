#!/usr/bin/env bash
set -euo pipefail

# ContentOS backup script: dumps PostgreSQL (custom format) + optional local object directory
# and writes SHA-256 checksums. Works with either DATABASE_URL or Docker Compose's `db` service.

BACKUP_ROOT="${1:-${CONTENTOS_BACKUP_DIR:-./backups}}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DEST="${BACKUP_ROOT%/}/contentos-${STAMP}"
mkdir -p "${DEST}"

if [[ -n "${DATABASE_URL:-}" ]]; then
  echo "[backup] Dumping PostgreSQL via DATABASE_URL -> ${DEST}/db.dump"
  # In a shared database (Supabase), dump only our schemas, so a restore cannot touch another app.
  SCHEMAS=()
  if [[ -n "${CONTENTOS_DB_SCHEMA:-}" ]]; then
    SCHEMAS=(--schema="${CONTENTOS_DB_SCHEMA}" --schema=contentos_meta)
  fi
  pg_dump --format=custom --no-owner --no-privileges "${SCHEMAS[@]}" --dbname="${DATABASE_URL}" --file="${DEST}/db.dump"
else
  COMPOSE_FILE="${COMPOSE_FILE:-$(dirname "$0")/compose.yaml}"
  PG_USER="${POSTGRES_USER:-contentos}"
  PG_DB="${POSTGRES_DB:-contentos}"
  echo "[backup] Dumping PostgreSQL via docker compose (${COMPOSE_FILE}) -> ${DEST}/db.dump"
  docker compose -f "${COMPOSE_FILE}" exec -T db \
    pg_dump --format=custom --no-owner --no-privileges -U "${PG_USER}" -d "${PG_DB}" > "${DEST}/db.dump"
fi

OBJECT_DIR="${CONTENTOS_OBJECT_DIR:-}"
if [[ -n "${OBJECT_DIR}" && -d "${OBJECT_DIR}" ]]; then
  echo "[backup] Archiving object directory ${OBJECT_DIR} -> ${DEST}/objects.tar.gz"
  tar -czf "${DEST}/objects.tar.gz" -C "${OBJECT_DIR}" .
fi

(cd "${DEST}" && sha256sum * > SHA256SUMS)
echo "[backup] Complete: ${DEST}"
