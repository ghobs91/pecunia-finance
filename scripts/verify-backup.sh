#!/bin/sh
# Restore drill: prove a dump can rebuild the database from nothing.
#
# Everything runs against a scratch database, never the live one. Three
# restores of the same archive must all produce identical content:
#   A. into a brand-new database            (fresh-host recovery)
#   B. into a database that was DROPPED      (the "totally cleared" case)
#   C. over an already-populated database   (the path scripts/restore.sh takes)
#
# Usage:
#   ./scripts/verify-backup.sh [dump-file] [--live]
#   --live   also diff the restored data against the live database. Useful for
#            a quiet manual drill; a busy app can legitimately drift (new
#            sessions, synced transactions), so this is informational only.
set -eu
cd "$(dirname "$0")/.."

LIVE=0
if [ "${1:-}" = "--live" ]; then
  LIVE=1
  shift
fi

FILE=${1:-}
if [ -z "$FILE" ]; then
  FILE=$(ls -1t backups/pecunia-*.dump 2>/dev/null | head -1 || true)
fi
[ -n "$FILE" ] || {
  echo "No dump found in backups/. Run 'make backup' first, or pass a file."
  exit 1
}
[ -f "$FILE" ] || {
  echo "No such file: $FILE"
  exit 1
}

SCRATCH=${SCRATCH_DB:-pecunia_restore_drill}
case "$SCRATCH" in
  *[!A-Za-z0-9_]*) echo "SCRATCH_DB must be alphanumeric/underscore"; exit 1 ;;
esac

docker compose ps --status running --services 2>/dev/null | grep -qx db || {
  echo "The compose 'db' service is not running."
  exit 1
}

# Every psql call goes through the container so the client version always
# matches the server, and POSTGRES_USER never has to be repeated.
psql_db() { # psql_db <database> [psql args...]
  _db=$1
  shift
  docker compose exec -T db sh -c 'db=$1; shift; exec psql -q -A -t -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$db" "$@"' sh "$_db" "$@"
}

in_db() { # in_db <database> <command...>   (stdin is the archive/SQL)
  _db=$1
  shift
  docker compose exec -T db sh -c 'db=$1; shift; exec "$@" -U "$POSTGRES_USER" -d "$db"' sh "$_db" "$@"
}

create_scratch() {
  psql_db postgres -c "DROP DATABASE IF EXISTS \"$SCRATCH\" WITH (FORCE);" >/dev/null 2>&1 || true
  psql_db postgres -c "CREATE DATABASE \"$SCRATCH\";" >/dev/null
}

restore_fresh() {
  in_db "$SCRATCH" pg_restore --no-owner --no-privileges --exit-on-error <"$FILE"
}

restore_over_existing() {
  in_db "$SCRATCH" pg_restore --clean --if-exists --no-owner --no-privileges --exit-on-error <"$FILE"
}

fingerprint() { # fingerprint <database> -> schema.table|rows|signature
  in_db "$1" psql -q -A -t -f - <docker/backup-fingerprint.sql
}

work=$(mktemp -d)
FAILED=0
cleanup() {
  psql_db postgres -c "DROP DATABASE IF EXISTS \"$SCRATCH\" WITH (FORCE);" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT INT TERM

compare() { # compare <file-a> <file-b> <label>
  if diff -u "$1" "$2" >"$work/diff.txt"; then
    echo "PASS $3"
  else
    echo "FAIL $3"
    cat "$work/diff.txt"
    FAILED=1
  fi
}

echo "== 1/6 integrity =="
if [ -f "$FILE.sha256" ]; then
  expected=$(cut -d' ' -f1 <"$FILE.sha256")
  actual=$(sha256sum "$FILE" | cut -d' ' -f1)
  [ "$expected" = "$actual" ] || {
    echo "FAIL checksum: expected $expected, got $actual"
    exit 1
  }
  echo "sha256 ok ($actual)"
else
  echo "WARNING: no $FILE.sha256 sidecar; skipping checksum"
fi
bytes=$(wc -c <"$FILE" | tr -d ' ')
[ "$bytes" -gt 1024 ] || {
  echo "FAIL dump is too small to be real"
  exit 1
}
echo "size ok ($bytes bytes)"

echo "== 2/6 A: restore into a brand-new database =="
create_scratch
started=$(date +%s)
restore_fresh
echo "restored in $(( $(date +%s) - started ))s"
fingerprint "$SCRATCH" >"$work/a.txt"
tables=$(wc -l <"$work/a.txt" | tr -d ' ')
rows=$(awk -F'|' '{s+=$2} END {print s+0}' "$work/a.txt")
echo "$tables tables, $rows rows"
case "$(awk -F'|' '$1=="public.household"{print $2}' "$work/a.txt")" in
  '' | 0) echo "WARNING: restored database has no households (empty install?)" ;;
esac

echo "== 3/6 B: destroy the database, restore again =="
psql_db postgres -c "DROP DATABASE \"$SCRATCH\" WITH (FORCE);" >/dev/null
psql_db postgres -c "CREATE DATABASE \"$SCRATCH\";" >/dev/null
restore_fresh
fingerprint "$SCRATCH" >"$work/b.txt"
compare "$work/a.txt" "$work/b.txt" "B matches A (recovery from a cleared database)"

echo "== 4/6 C: restore again with --clean over existing tables =="
restore_over_existing
fingerprint "$SCRATCH" >"$work/c.txt"
compare "$work/a.txt" "$work/c.txt" "C matches A (the path restore.sh uses)"

echo "== 5/6 live comparison =="
if [ "$LIVE" -eq 1 ]; then
  live_db=$(docker compose exec -T db sh -c 'printf %s "$POSTGRES_DB"')
  fingerprint "$live_db" >"$work/live.txt"
  if diff -u "$work/live.txt" "$work/a.txt" >"$work/live.diff.txt"; then
    echo "live database is identical to the dump"
  else
    echo "live database differs from the dump (expected if it kept running):"
    sed -n '1,80p' "$work/live.diff.txt"
  fi
else
  echo "skipped (pass --live to compare with the live database)"
fi

echo "== 6/6 verdict =="
if [ "$FAILED" -ne 0 ]; then
  echo "FAIL one or more restores did not match"
  exit 1
fi
echo "PASS $FILE restores to $tables tables / $rows rows, 3/3 identical"
