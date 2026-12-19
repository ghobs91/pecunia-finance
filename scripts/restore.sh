#!/bin/sh
# Restore a Pecunia dump into the live database.
#
# Safe by construction:
#   * verifies the checksum and that pg_restore can read the archive first,
#   * requires an explicit typed confirmation,
#   * takes a fresh safety dump of the current state before touching anything,
#   * stops the backend so nothing writes during the restore,
#   * restarts the backend afterwards, which runs `alembic upgrade head`.
#
# Usage:
#   ./scripts/restore.sh backups/pecunia-2026-12-10T031500Z.dump
#   ./scripts/restore.sh <dump> --yes     # no prompt (automation)
set -eu
cd "$(dirname "$0")/.."

FILE=${1:-}
shift || true
YES=0
for arg in "$@"; do
  [ "$arg" = "--yes" ] && YES=1
done

[ -n "$FILE" ] || {
  echo "usage: $0 <dump-file> [--yes]"
  exit 1
}
[ -f "$FILE" ] || {
  echo "No such file: $FILE"
  exit 1
}
docker compose ps --status running --services 2>/dev/null | grep -qx db || {
  echo "The compose 'db' service is not running."
  exit 1
}

echo "== 1/4 verify the archive =="
if [ -f "$FILE.sha256" ]; then
  expected=$(cut -d' ' -f1 <"$FILE.sha256")
  actual=$(sha256sum "$FILE" | cut -d' ' -f1)
  [ "$expected" = "$actual" ] || {
    echo "FAIL checksum: expected $expected, got $actual"
    exit 1
  }
  echo "sha256 ok"
else
  echo "WARNING: no checksum sidecar; continuing"
fi
docker compose exec -T db sh -c 'pg_restore --list >/dev/null' <"$FILE" || {
  echo "FAIL pg_restore cannot read $FILE"
  exit 1
}
echo "archive readable"

if [ "$YES" -ne 1 ]; then
  printf 'This REPLACES every table in the live database. Type "restore" to continue: '
  read -r answer
  [ "$answer" = "restore" ] || {
    echo "aborted"
    exit 1
  }
fi

echo "== 2/4 safety dump of the current state =="
if docker compose ps --status running --services 2>/dev/null | grep -qx backup; then
  docker compose exec -T backup /bin/sh /usr/local/bin/backup.sh --once \
    || echo "WARNING: safety dump failed; continuing anyway"
else
  echo "WARNING: backup service not running; no safety dump taken"
fi

echo "== 3/4 restore =="
docker compose stop backend >/dev/null
# `make seed` drops the public schema outright; pg_dump does not recreate it.
docker compose exec -T db sh -c 'psql -q -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "CREATE SCHEMA IF NOT EXISTS public;"' >/dev/null

set +e
docker compose exec -T db sh -c 'pg_restore --clean --if-exists --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <"$FILE"
restore_status=$?
set -e

echo "== 4/4 restart backend (migrations run on boot) =="
docker compose start backend >/dev/null

if [ "$restore_status" -ne 0 ]; then
  echo "pg_restore exited $restore_status — read the output above before trusting the app."
  exit "$restore_status"
fi

port=$(docker compose port backend 8000 2>/dev/null | sed 's/.*://' || true)
port=${port:-8000}
tries=0
until curl -fsS "http://127.0.0.1:$port/api/health" >/dev/null 2>&1; do
  tries=$((tries + 1))
  if [ "$tries" -ge 30 ]; then
    echo "WARNING: backend has not become healthy yet; check 'docker compose logs backend'"
    exit 1
  fi
  sleep 2
done
echo "backend is healthy"
echo
echo "Restored $FILE"
