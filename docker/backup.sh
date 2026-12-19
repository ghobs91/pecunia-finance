#!/bin/sh
# Nightly, self-verifying PostgreSQL backups for Pecunia.
#
# Runs inside a postgres:<major>-alpine container so pg_dump/pg_restore always
# match the server's major version. Every dump is:
#   1. written to a .partial file (never visible as a real backup),
#   2. read back with `pg_restore --list` (catches truncation/corruption),
#   3. checked for a plausible size,
#   4. checksummed and renamed into place atomically,
#   5. optionally copied to a second location (BACKUP_OFFSITE_DIR).
#
# Usage:
#   backup.sh          # run once now, then once a day at BACKUP_AT (UTC)
#   backup.sh --once   # single dump, for `make backup` / safety dumps
set -u

log() { printf '%s backup %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
die() { log "ERROR $*" >&2; exit 1; }

: "${PGHOST:=db}"
: "${PGPORT:=5432}"
: "${PGUSER:=pecunia}"
: "${PGDATABASE:=pecunia}"
: "${BACKUP_DIR:=/backups}"
: "${BACKUP_AT:=03:15}"
: "${BACKUP_KEEP_DAYS:=14}"
: "${BACKUP_ON_START:=true}"
: "${BACKUP_OFFSITE_DIR:=}"
: "${BACKUP_OFFSITE_ENABLED:=}"
: "${BACKUP_ENCRYPT_PASSPHRASE:=}"
: "${BACKUP_OFFSITE_ALLOW_PLAINTEXT:=false}"

export PGHOST PGPORT PGUSER PGDATABASE

# The offsite path only exists when compose mounted it; the enabled flag is
# interpolated at compose time from whether BACKUP_OFFSITE_DIR was set.
[ "$BACKUP_OFFSITE_ENABLED" = "true" ] || BACKUP_OFFSITE_DIR=""

validate_settings() {
  case "$BACKUP_AT" in
    [0-9]:[0-9] | [0-9]:[0-9][0-9] | [0-9][0-9]:[0-9] | [0-9][0-9]:[0-9][0-9]) ;;
    *) die "BACKUP_AT must be HH:MM in UTC, got '$BACKUP_AT'" ;;
  esac
  hours=${BACKUP_AT%:*}
  minutes=${BACKUP_AT#*:}
  [ $((10#$hours)) -lt 24 ] && [ $((10#$minutes)) -lt 60 ] \
    || die "BACKUP_AT out of range: '$BACKUP_AT'"
  case "$BACKUP_KEEP_DAYS" in
    '' | *[!0-9]*) die "BACKUP_KEEP_DAYS must be a whole number" ;;
  esac
}

wait_for_db() {
  tries=0
  until pg_isready -q; do
    tries=$((tries + 1))
    [ "$tries" -le 60 ] || return 1
    log "waiting_for_db host=$PGHOST port=$PGPORT"
    sleep 2
  done
}

take_backup() {
  stamp=$(date -u +%Y-%m-%dT%H%M%SZ)
  final="$BACKUP_DIR/pecunia-$stamp.dump"
  part="$BACKUP_DIR/.pecunia-$stamp.dump.partial"
  started=$(date +%s)

  log "dump_start file=$(basename "$final")"
  rm -f "$part"

  if ! pg_dump --format=custom --no-owner --no-privileges --compress=9 \
      --file="$part"; then
    rm -f "$part"
    log "dump_failed file=$(basename "$final")"
    return 1
  fi

  # A archive that pg_restore cannot list is not a backup. Check before the
  # file is allowed to take a real name.
  if ! pg_restore --list "$part" >/dev/null 2>&1; then
    rm -f "$part"
    log "dump_unreadable file=$(basename "$final")"
    return 1
  fi

  bytes=$(wc -c <"$part" | tr -d ' ')
  if [ "$bytes" -lt 1024 ]; then
    rm -f "$part"
    log "dump_too_small bytes=$bytes"
    return 1
  fi

  sha=$(sha256sum "$part" | cut -d' ' -f1)
  printf '%s  %s\n' "$sha" "$(basename "$final")" >"$final.sha256"
  mv "$part" "$final"

  seconds=$(( $(date +%s) - started ))
  printf '{"last_success":"%s","file":"%s","bytes":%s,"seconds":%s,"sha256":"%s","database":"%s"}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$(basename "$final")" "$bytes" "$seconds" "$sha" "$PGDATABASE" \
    >"$BACKUP_DIR/status.json.tmp"
  mv "$BACKUP_DIR/status.json.tmp" "$BACKUP_DIR/status.json"

  log "dump_ok file=$(basename "$final") bytes=$bytes seconds=$seconds sha256=$sha"
  offsite_copy "$final" "$sha"
}

offsite_copy() {
  src=$1
  src_sha=$2
  [ -n "$BACKUP_OFFSITE_DIR" ] || return 0
  [ -d "$BACKUP_OFFSITE_DIR" ] || {
    log "offsite_missing dir=$BACKUP_OFFSITE_DIR"
    return 1
  }

  name=$(basename "$src")
  if [ -n "$BACKUP_ENCRYPT_PASSPHRASE" ]; then
    dest="$BACKUP_OFFSITE_DIR/$name.enc"
    if ! printf '%s' "$BACKUP_ENCRYPT_PASSPHRASE" |
        openssl enc -aes-256-ctr -pbkdf2 -md sha256 -iter 600000 -salt -pass stdin -in "$src" -out "$dest.partial"; then
      rm -f "$dest.partial"
      log "offsite_encrypt_failed file=$name"
      return 1
    fi
    mv "$dest.partial" "$dest"
    csha=$(sha256sum "$dest" | cut -d' ' -f1)
    printf '%s  %s\n' "$csha" "$(basename "$dest")" >"$dest.sha256"
    log "offsite_ok file=$(basename "$dest") encrypted=true"
    return 0
  fi

  # Plaintext offsite copies of a financial database need an explicit opt-in.
  if [ "$BACKUP_OFFSITE_ALLOW_PLAINTEXT" != "true" ]; then
    log "offsite_skipped reason=no_passphrase (set BACKUP_ENCRYPT_PASSPHRASE, or BACKUP_OFFSITE_ALLOW_PLAINTEXT=true if the target disk is encrypted)"
    return 0
  fi

  dest="$BACKUP_OFFSITE_DIR/$name"
  if cp "$src" "$dest.partial" && mv "$dest.partial" "$dest"; then
    printf '%s  %s\n' "$src_sha" "$name" >"$dest.sha256"
    log "offsite_ok file=$name encrypted=false"
  else
    rm -f "$dest.partial"
    log "offsite_copy_failed file=$name"
    return 1
  fi
}

prune() {
  if [ "$BACKUP_KEEP_DAYS" -gt 0 ]; then
    find "$BACKUP_DIR" -maxdepth 1 -type f -name 'pecunia-*.dump' \
      -mtime +"$BACKUP_KEEP_DAYS" -print -exec rm -f {} \;
    find "$BACKUP_DIR" -maxdepth 1 -type f -name 'pecunia-*.dump.sha256' \
      -mtime +"$BACKUP_KEEP_DAYS" -delete
  fi
  # A dump interrupted by a shutdown leaves only this hidden partial; it is
  # never mistaken for a backup and is cleaned up after two hours.
  find "$BACKUP_DIR" -maxdepth 1 -type f -name '.pecunia-*.partial' -mmin +120 -delete
}

seconds_until_next_run() {
  hours=${BACKUP_AT%:*}
  minutes=${BACKUP_AT#*:}
  now=$(date -u +%H:%M:%S)
  nh=${now%%:*}
  rest=${now#*:}
  nm=${rest%%:*}
  ns=${rest##*:}
  now_sec=$((10#$nh * 3600 + 10#$nm * 60 + 10#$ns))
  target=$((10#$hours * 3600 + 10#$minutes * 60))
  [ "$target" -le "$now_sec" ] && target=$((target + 86400))
  echo $((target - now_sec))
}

sleep_interruptible() {
  remaining=$1
  while [ "$remaining" -gt 0 ]; do
    chunk=60
    [ "$remaining" -lt 60 ] && chunk=$remaining
    sleep "$chunk"
    remaining=$((remaining - chunk))
  done
}

main() {
  validate_settings
  mkdir -p "$BACKUP_DIR"

  if [ "${1:-}" = "--once" ]; then
    wait_for_db || die "database not reachable at $PGHOST:$PGPORT"
    take_backup || exit 1
    prune
    exit 0
  fi

  trap 'log "stopping"; exit 0' TERM INT
  log "scheduler_start at=${BACKUP_AT}Z keep_days=$BACKUP_KEEP_DAYS offsite=${BACKUP_OFFSITE_DIR:-none} encrypt=$([ -n "$BACKUP_ENCRYPT_PASSPHRASE" ] && echo true || echo false)"

  wait_for_db || die "database not reachable at $PGHOST:$PGPORT"

  if [ "$BACKUP_ON_START" = "true" ]; then
    take_backup || log "startup_backup_failed"
    prune
  fi

  while :; do
    wait=$(seconds_until_next_run)
    log "next_backup_in_seconds=$wait"
    sleep_interruptible "$wait"
    take_backup || log "scheduled_backup_failed"
    prune
  done
}

main "$@"
