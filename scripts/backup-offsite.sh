#!/bin/sh
# Copy the local dump directory to a second machine over SSH.
#
# The in-container offsite copy (BACKUP_OFFSITE_DIR in .env) covers an external
# disk or a mounted NAS share. This target covers a second server, and is
# append-only: it never deletes anything on the remote, so a ransomware event
# on this host cannot remove the history there.
#
# Usage:
#   BACKUP_REMOTE=backup@nas.local:/volume1/pecunia ./scripts/backup-offsite.sh
#
# Requires non-interactive SSH (key in ssh-agent or ~/.ssh/config).
set -eu
cd "$(dirname "$0")/.."

read_env() { # read_env <name>
  eval "_value=\${$1:-}"
  if [ -z "$_value" ] && [ -f .env ]; then
    _value=$(grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2-)
    _value=${_value%\"}
    _value=${_value#\"}
  fi
  printf '%s' "$_value"
}

REMOTE=$(read_env BACKUP_REMOTE)
[ -n "$REMOTE" ] || {
  echo "Set BACKUP_REMOTE=user@host:/path in .env (or the environment)."
  exit 1
}
[ -d backups ] || {
  echo "No backups/ directory yet."
  exit 1
}

# --partial + no --delete: interrupted copies resume, and the remote keeps
# every dump this host prunes locally.
rsync -a --partial --human-readable \
  --exclude '.pecunia-*' \
  --exclude 'status.json.tmp' \
  backups/ "$REMOTE"/

echo "Copied backups/ to $REMOTE"
