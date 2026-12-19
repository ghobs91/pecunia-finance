#!/bin/sh
# Encrypted backup of the secrets that live OUTSIDE the database.
#
# A database dump alone is not enough to recover: `ENCRYPTION_KEY` decrypts
# every saved bank credential (SimpleFIN/Plaid tokens), and `SECRET_KEY` signs
# sessions. Lose them and the dump restores to a database whose credentials can
# never be read again — the app reports "could not be decrypted".
#
# Usage:
#   BACKUP_PASSPHRASE='a long passphrase' ./scripts/backup-config.sh
#
# The passphrase is never written to disk. Store it in a password manager that
# is NOT on this host, or the archive is only as safe as the host is.
set -eu
cd "$(dirname "$0")/.."

[ -n "${BACKUP_PASSPHRASE:-}" ] || {
  echo "Set BACKUP_PASSPHRASE to a long passphrase (store it in a password manager)."
  exit 1
}
[ -f .env ] || {
  echo "No .env in $(pwd)"
  exit 1
}

umask 077
mkdir -p backups
stamp=$(date -u +%Y-%m-%dT%H%M%SZ)
out="backups/pecunia-config-$stamp.tar.gz.enc"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT INT TERM

grep -E '^(ENCRYPTION_KEY|SECRET_KEY)=' .env >"$work/keys.env" || true
if [ ! -s "$work/keys.env" ]; then
  echo "FAIL: no ENCRYPTION_KEY/SECRET_KEY in .env — refusing to write a useless archive"
  exit 1
fi
cp .env "$work/env.full"

cat >"$work/README.txt" <<'EOF'
Pecunia configuration backup
============================

keys.env   ENCRYPTION_KEY and SECRET_KEY from .env. ENCRYPTION_KEY decrypts
           stored connector credentials; without the original value a restored
           database cannot open any saved bank credential.
env.full   The complete .env as it was when the archive was made (database
           password, ports, LLM settings).

Restore: put the two keys back in .env, then restore the database dump.
Decrypt this archive with:
  openssl enc -d -aes-256-ctr -pbkdf2 -md sha256 -pass env:BACKUP_PASSPHRASE \
    -in pecunia-config-<stamp>.tar.gz.enc | tar -xzf -
EOF

tar -czf - -C "$work" . |
  openssl enc -aes-256-ctr -pbkdf2 -md sha256 -salt -pass env:BACKUP_PASSPHRASE -out "$out.partial"
mv "$out.partial" "$out"
sha256sum "$out" | cut -d' ' -f1 | {
  read -r sum
  printf '%s  %s\n' "$sum" "$(basename "$out")" >"$out.sha256"
}
echo "Wrote $out ($(wc -c <"$out" | tr -d ' ') bytes)"
echo "Store the passphrase somewhere other than this host."
