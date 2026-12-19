# Backup & disaster recovery

How Pecunia protects the one thing that cannot be regenerated: the household's
financial history in PostgreSQL.

## 1. What can go wrong, and what covers it

| Failure | Covered by | Time to recover |
|---|---|---|
| Accidental `DROP SCHEMA`, bad migration, `make seed` | nightly dumps in `./backups` | ~10 s |
| `docker compose down -v` (the volume is deleted) | dumps are ordinary host files | ~10 s |
| Disk dies / host is lost | offsite copy (§5) | minutes + rebuild |
| Ransomware encrypts the host | offsite copy, append-only and encrypted | minutes |
| `ENCRYPTION_KEY` lost or rotated | `make backup-config` (§6) | without it, every saved bank credential must be re-entered |
| Power loss mid-dump | dumps are written as `.partial` and only renamed after verification | none — the last good dump is intact |

The backup's job is to answer one question with evidence: *can this install be
rebuilt from nothing?* `make backup-verify` answers it by actually doing it.

## 2. Why a logical dump and not a copy of the data volume

The obvious idea — tar up the `pgdata` volume — is the one that fails when it
matters:

- **Consistency.** Copying files under a running server captures a torn state
  (half-written pages, WAL in flight). `pg_dump` runs in a single repeatable-read
  transaction, so it is a consistent snapshot while the app keeps serving.
- **Portability.** A data directory is tied to the exact PostgreSQL major
  version, architecture and page layout. A dump restores into any PostgreSQL
  that is at least as new.
- **Verifiability.** A dump can be read back (`pg_restore --list`) and restored
  into a scratch database *before* you need it. A tarball can only be tested by
  replacing the real volume.
- **Size.** 19 MB of data becomes a 467 KB dump.

The cost is that a dump is a point-in-time logical copy, not continuous
protection: the recovery point is the last successful dump (§8).

## 3. What runs

```
        ┌──────────────┐   pg_dump -Fc    ┌──────────────────┐
        │  db          │ ───────────────► │  backup          │
        │  postgres:16 │                  │  postgres:16 +   │
        └──────────────┘                  │  openssl         │
                                          └────────┬─────────┘
                                                   │ verify, checksum,
                                                   │ atomic rename
                                                   ▼
                              ./backups/pecunia-<UTC>.dump  (+ .sha256)
                                                   │
                            BACKUP_OFFSITE_DIR ────┴──► encrypted .dump.enc
```

- The `backup` service is built from `docker/backup.Dockerfile`: the stock
  PostgreSQL 16 client tools plus `openssl`. It contains no application code and
  has no ability to modify the database.
- Keeping the client at the same **major** version as the server matters: a
  `pg_dump` older than the server refuses to run.
- The schedule lives in `docker/backup.sh`: one dump on container start
  (`BACKUP_ON_START`), then every day at `BACKUP_AT` (UTC).

## 4. What makes a dump trustworthy

Every dump goes through the same five steps before it is allowed to exist under
its final name:

1. written to `.pecunia-<ts>.dump.partial` (never listed as a backup);
2. read back with `pg_restore --list` — catches truncation and corruption;
3. rejected if smaller than 1 KB;
4. SHA-256 written to `<dump>.sha256` and a `status.json` updated atomically;
5. renamed into place.

A failed run logs `dump_failed` / `dump_unreadable` / `dump_too_small`, keeps
the previous dumps, and is visible in `docker compose ps` as an unhealthy
container once the newest success is more than two days old.

```bash
docker compose logs backup          # what happened
make backup-status                  # last success, size, checksum
```

Retention: dumps older than `BACKUP_KEEP_DAYS` (default 14) are deleted locally.
Offsite copies are **never** deleted by Pecunia.

## 5. Offsite copies (second disk, NAS, or second host)

A dump on the same disk survives `down -v`, but not a dead disk or ransomware.
Point `BACKUP_OFFSITE_DIR` at a second physical location:

```bash
# macOS: an external disk
BACKUP_OFFSITE_DIR=/Volumes/Backup/pecunia

# Linux: a mounted NAS share
BACKUP_OFFSITE_DIR=/mnt/nas/pecunia
```

Each nightly dump is then also written there as `pecunia-<ts>.dump.enc`,
encrypted with `BACKUP_ENCRYPT_PASSPHRASE`:

```bash
BACKUP_ENCRYPT_PASSPHRASE='a long passphrase'   # in .env
```

Offsite copies are **not** written in plaintext unless you explicitly set
`BACKUP_OFFSITE_ALLOW_PLAINTEXT=true` (only sensible when the target disk is
itself encrypted with FileVault/LUKS). The log says which happened:

```
backup offsite_ok file=pecunia-2026-12-10T110737Z.dump.enc encrypted=true
backup offsite_skipped reason=no_passphrase
```

Decrypt with the same container that wrote it, so the KDF parameters cannot
drift between OpenSSL and LibreSSL:

```bash
docker compose run --rm --no-deps backup sh -c \
  'printf %s "$BACKUP_ENCRYPT_PASSPHRASE" | openssl enc -d -aes-256-ctr -pbkdf2 -md sha256 -iter 600000 -pass stdin -in /offsite/pecunia-<ts>.dump.enc' \
  > backups/pecunia-<ts>.dump
```

**Recreate the backup container after changing these values** (`docker compose
up -d backup`), because the offsite path is a bind mount fixed at container
creation.

### Toward a second host

The container handles a second *disk*. For a second *machine*, `make
backup-offsite` rsyncs `./backups` to `BACKUP_REMOTE=user@host:/path` over SSH.
It is append-only — no `--delete` — so pruning locally never removes history
there. Schedule it from the host (cron or launchd):

```cron
15 4 * * * cd /path/to/pecunia-finance && ./scripts/backup-offsite.sh >> backups/offsite.log 2>&1
```

## 6. The secrets that are not in the database

A dump restores the rows, but two values in `.env` decide whether the app can
*use* them:

- `ENCRYPTION_KEY` decrypts stored connector credentials (SimpleFIN today).
  Change it and every saved credential becomes unreadable — the app reports
  `encryption_key_mismatch` and asks you to paste each credential again.
- `SECRET_KEY` signs sessions (users simply log in again if it changes).

```bash
BACKUP_PASSPHRASE='another long passphrase' make backup-config
# → backups/pecunia-config-<ts>.tar.gz.enc  (keys.env + env.full)
```

Store the passphrase in a password manager that is **not on this host**, or the
archive shares the host's fate. Re-run `make backup-config` whenever either key
changes.

## 7. Restore runbook

### Restore in place

```bash
ls -1t backups/pecunia-*.dump | head        # choose a dump
make backup-verify FILE=backups/pecunia-<ts>.dump   # optional, but cheap
make restore FILE=backups/pecunia-<ts>.dump
```

`scripts/restore.sh` is deliberately slow and loud:

1. verifies the checksum and that `pg_restore` can read the archive;
2. asks you to type `restore`;
3. takes a **fresh safety dump** of the current state first;
4. stops the backend so nothing writes mid-restore;
5. `pg_restore --clean --if-exists` (replaces every object, including a
   half-dropped schema);
6. starts the backend, which runs `alembic upgrade head` — restoring an older
   dump migrates it forward on boot;
7. waits for `/api/health` before declaring success.

Automation can pass `--yes` (or `make restore ... YES=1`). Do not use it
interactively.

### Rebuild on a new host

```bash
git clone <repo> && cd pecunia-finance
cp .env.example .env        # or restore the config archive from §6
docker compose up -d db
docker compose up -d backup
make restore FILE=<copied-dump>       # or place it in ./backups first
docker compose up -d
```

If the old host is gone but the config archive survived, decrypt it first
(`openssl enc -d ... | tar -xzf -`) and put `keys.env` values back into `.env`
before starting the backend.

## 8. The drill

```bash
make backup-verify
```

It restores the newest dump three ways — into a brand-new database, into a
database that was dropped, and with `--clean` over an already-populated
database — and requires all three to produce a byte-identical, order-independent
fingerprint of every table. Observed on the live installation:

```
== 2/6 A: restore into a brand-new database ==
32 tables, 5405 rows
== 3/6 B: destroy the database, restore again ==
PASS B matches A (recovery from a cleared database)
== 4/6 C: restore again with --clean over existing tables ==
PASS C matches A (the path restore.sh uses)
== 6/6 verdict ==
PASS backups/pecunia-2026-12-10T110830Z.dump restores to 32 tables / 5405 rows, 3/3 identical
```

Run it after every upgrade, after changing the PostgreSQL major version, and
monthly as a habit. `--live` additionally diffs the restored copy against the
running database; that is informational, because a busy app legitimately
drifts (new sessions, synced transactions).

## 9. Limits you should know

- **RPO is one day.** The newest dump is at most 24 h old, and there is no
  point-in-time recovery (no WAL archiving). If minutes of loss are
  unacceptable, the next step is continuous archiving (pgBackRest or `wal-g`),
  not a bigger cron.
- **Local dumps are not immutable.** Ransomware that can write to the host can
  delete `./backups`. The offsite copy, on a separate medium, is the answer.
- **The offsite passphrase is stored on the host** in `.env` for automation.
  That protects the copy in transit and at rest away from the host, but not
  against an attacker who reads `.env` and also reaches the offsite medium.
  Keep a copy of the passphrase in a password manager; a truly hostile-host
  design needs a key the host never holds.
- **Dumps contain real financial data.** `./backups` is gitignored; keep the
  directory `0700` and encrypt anything that leaves the machine.
- **Backup runs as root in the container** by default. On Linux the dump files
  are root-owned; set `BACKUP_UID`/`BACKUP_GID` to your user in `.env` if you
  want to manage them without `sudo`.

## 10. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `pg_dump: error: server version: 16.x; pg_dump version: 15.x` | The backup image's PostgreSQL major must match `db`. Change both tags together. |
| `offsite_skipped reason=no_passphrase` | Set `BACKUP_ENCRYPT_PASSPHRASE`, or opt in to plaintext with `BACKUP_OFFSITE_ALLOW_PLAINTEXT=true`. |
| Offsite directory never gets files | `BACKUP_OFFSITE_DIR` was changed without recreating the container, or the host path is not mounted. `docker compose up -d backup`. |
| Backup container unhealthy | `docker compose logs backup`; newest `status.json` is older than 48 h. Check the db is reachable. |
| `FAIL checksum` on restore | The dump was modified or truncated. Pick another one; never restore past a mismatch. |
| `database is being accessed by other users` | Something other than the backend is connected. Stop it, or `make restore` will retry after `pg_restore` fails. |
| Restore succeeded but the app shows 502 | The backend is still migrating. `docker compose logs -f backend`. |
| `make seed` | Now takes a safety dump and requires typing `seed`; `FORCE=1` skips the prompt. |
