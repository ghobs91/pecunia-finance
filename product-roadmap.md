# Pecunia — Product Roadmap

> Living document, refreshed daily by an automated analysis run.
> Last updated: 2026-12-14 · Run 8 · basis: `7b4d5bc` on `main` (+ an uncommitted working tree of 136 entries)

## What this is

Pecunia is a self-hosted, LAN/VPN-only household finance app: a FastAPI + PostgreSQL backend that
computes every number deterministically, a React SPA that renders it (Sankey flows, net worth,
budgets, goals, properties, alerts, recurring, rules, an advisor with an allocation plan and a
federal tax-break catalog, a categorizer wizard), and a local LLM that may only *explain* those
precomputed numbers through a read-only tool gateway.

This document is the product view of where that system is weak and what to do next. It is
deliberately biased toward four things the architecture already promises and does not yet fully
deliver: **ingestion fidelity** (nothing silently lost, invented or misreported), **arithmetic you
can audit**, **a backup you have actually restored**, and **a trust boundary that survives
untrusted input**. Everything proposed here is one PR for a coding agent; where work already exists
in the tree, the item says so and scopes itself to the half that is missing. The project's
non-goals — no trading, no money movement, no cloud, no personalized tax or security advice — are
treated as constraints, not gaps.

Run 8's headline is that there is no headline, and that is now itself the finding. For the **eighth
consecutive run nothing has been committed** (`HEAD` is still `7b4d5bc`, 2026-12-01), and for the
**second run in a row the tree did not change at all**: 136 entries, 5,772+/830−, newest source
edit `analytics/tax_breaks.py` at 2026-12-11 08:15 — **~72 hours with no code movement**. The only
bytes that moved are in `backups/`: a ninth dump, `pecunia-2026-12-14T033715Z.dump`, 566,236 bytes,
written 03:37:15Z, and `status.json` advanced to match. But the dumps are also the first hard
evidence that **the app is in daily use** — the ledger has grown 478,587 → 566,236 bytes (+18 %) in
four days — while the code that computes every number from it exists only as an uncommitted tree
that `main` does not contain, and the analysis you are reading is itself an untracked file
(`git status` reports `?? product-roadmap.md`). So Run 8 **adds nothing**: no code changed, nothing
shipped, nothing invalidated, and a proposal invented today would not be grounded in anything a
reader could open. Instead it sharpens two items with what the dumps revealed — **R23** must record
*which* trigger wrote a dump, because `BACKUP_ON_START=true` means a container restart resets the
48-hour freshness clock just as convincingly as the nightly job does; **R20** must commit this file
and `docs/` too, in its own slice. Active stays at 14.

## Where it stands today

- **`HEAD` has not moved in eight runs.** `7b4d5bc` ("serve the app as an installable PWA behind
  security headers") on `main`, committed 2026-12-01 07:54 -0500; **15** commits, 2026-08-15 →
  2026-12-01. `.github/workflows/ci.yml` still exists only as an untracked file last written
  2026-12-07, so no workflow has ever gated a commit.
- **The tree is flat for the second consecutive run: 136 entries** (93 modified, 43 untracked;
  tracked diff 5,772 insertions / 830 deletions across 93 files). Newest source edit is still
  `backend/app/analytics/tax_breaks.py` at 2026-12-11 08:15 — **~72 hours**, against runs 3–6 each
  of which added a subsystem. Nothing is half-edited; work stopped cleanly.
- **The database is demonstrably in daily use.** `backups/` now holds 19 files (4.5 MB): nine dumps
  `pecunia-2026-12-10T110830Z` … `pecunia-2026-12-14T033715Z`, each with a `.sha256` sibling, plus
  `status.json`. `status.json` reads
  `{"last_success":"2026-12-14T03:37:15Z","file":"pecunia-2026-12-14T033715Z.dump","bytes":566236,"seconds":0,"sha256":"133b740a…c873","database":"pecunia"}`.
  Dump sizes rise monotonically — 478,587 (Dec-10) → 496,352 → 524,569 → 546,409 → **566,236**
  (Dec-14), +18 % in four days, ~22 KB/day — which is the ledger accumulating rows, not a schema
  change. So the numbers this roadmap argues about are live numbers.
- **The dump cadence is not the nightly cadence.** `BACKUP_ON_START` defaults to `true`
  (`docker/backup.sh:30`, used at `:197-200`) and `take_backup` writes the same `status.json` for a
  startup dump as for the 03:15 scheduled one. The evidence is in the filenames: three dumps inside
  75 seconds on Dec-10 (`110830Z`, `110929Z`, `110943Z`) and three on Dec-12 (`031729Z`, `101409Z`,
  `114711Z`) — a compose restart produces a full dump and **resets the freshness clock**. Nine
  dumps cover five days; "green" therefore means "a container started or a timer fired recently",
  not "the nightly job succeeded".
- **Still nothing proves a dump restores.** `docker/backup.sh:86-90` does verify the archive with
  `pg_restore --list` before renaming it into place, so truncation is caught at write time; what is
  never proven is that the archive *loads into a database and matches the live one*.
  `scripts/verify-backup.sh` can prove exactly that — `docker/backup-fingerprint.sql` produces an
  order-independent `md5` per table and the script diffs restored-vs-live fingerprints (`:120-143`)
  — but it writes no result anywhere (`grep -n "status.json\|verified" scripts/verify-backup.sh`
  is empty), so a rehearsal lives only in scrollback. `docker-compose.yml:63` still asserts only
  that `status.json`'s mtime is under 172 800 s, and `api/health.py` returns `status`, `database`,
  `version`, `llm`, `time` — no backup field.
- **The dumps are the most sensitive artifact in the house and the least protected.** Every dump is
  `-rw-r--r--` (0644) plaintext `pg_dump` output — the whole ledger plus every stored bank
  credential row. `prune()` (`docker/backup.sh:150-160`) deletes only inside `BACKUP_DIR`, and
  offsite copies are never deleted by design (`docs/backup.md:84`), so the encrypted second copy is
  the household's to manage.
- **The tax subsystem from Dec-11 is unchanged and still untracked.** `analytics/tax_breaks.py`
  (2,290 lines) parses `backend/app/data/tax_breaks.md` (386 items, catalog year 2026, CC BY 4.0),
  with `api/advisor.py`, migration `b7e4c9d1a2f3`, a Tax tab in `pages/advisor.tsx` (1,087 lines)
  and a 20th LLM tool. Both runtime inputs in `backend/app/data/` are still untracked and
  unprotected. `README.md` contains the word "tax" exactly **once**, at `:291` ("pre-tax") — the
  newest product surface still ships undocumented, though the tab itself does render its
  attribution (`pages/advisor.tsx:951`: title, `source_url`, `license` from `tax_breaks.py:125-126`).
- **The gateway is read-only and wider than its docs:** 20 entries in `TOOL_REGISTRY`
  (`llm/tools.py:280-301`) and 20 in `TOOL_DEFINITIONS` (from `:330`); `README.md:58` and `:487`
  still say "14 read-only tools".
- **The leak on `main` is still live.** `git show main:backend/app/services/export.py` has
  `def _rows(db, model)` at `:37` and calls it unscoped at `:81`; the working tree's replacement
  (`_household_select` at `:90`, used at `:141`) remains uncommitted, so the branch anyone would
  deploy still exports every household's rows.
- **Security seams are unchanged:** CSRF is still 72 hand-written `enforce_csrf(` calls across 16
  non-test files and there is no CSP anywhere in `docker/` or `frontend/`; `.env.example` still
  ships `ENV=production` with `ALLOW_OPEN_REGISTRATION=true` and `SEED_DEMO=true`; the login
  throttle still keys on client-supplied `X-Forwarded-For` (`api/auth.py:37-38`); `base_url` is
  still length-validated only (`schemas/llm_endpoints.py:14`).
- **Two clocks, still:** 13 non-test, non-seed `date.today()` sites against 38 non-test
  `today_utc()` sites, with `TZ=America/New_York` in a UTC container.
- **Even this document is untracked.** `git status --porcelain product-roadmap.md` → `??`. Eight
  runs of analysis live in a file that has never been committed, next to a `docs/` directory whose
  two files (`architecture.md`, `backup.md`) are untracked as well.
- **Scale, for reference:** 137 modules / ~35 k lines under `backend/app/`, 20 router modules, 14
  Alembic migrations, 31 test modules under `backend/app/tests/`; 95 TS/TSX files under
  `frontend/src`.

## Gaps and tensions

1. **Eight runs, zero commits — and the tree has now been static for 72 hours, so the "still being
   written" excuse is gone in both directions.** Runs 3–6 each argued "commit before it grows
   again"; it is not growing. What remains is a 5,772-line diff nobody has reviewed, a live
   cross-household leak on `main` (`services/export.py:37` on `main`, fixed only in the tree), a
   105 KB licensed catalog that exists on one laptop, an untracked roadmap and `docs/`, and a CI
   workflow that has never run. Meanwhile the *database* is being used every day (dump sizes
   +18 % in four days), so the unreviewed code is not a draft — it is production.
2. **"Nightly backups" is a claim about a timer, and the evidence cannot tell a timer from a
   restart.** `BACKUP_ON_START=true` plus a single `status.json` written identically by both paths
   means the health signal is "some process dumped within 48 h". The filenames show what that
   hides: three dumps in 75 seconds on Dec-10, three on Dec-12, one per compose restart, each
   writing `seconds: 0`. A host that crash-loops every night at 02:00 and never reaches 03:15 would
   look perfectly healthy indefinitely. The distinction costs one field.
3. **The restore rehearsal is capable and unrecorded.** `verify-backup.sh` already does the hard
   part — restore into a fresh DB, a wiped DB, and compare `backup-fingerprint.sql` output against
   the live database (`:120-143`) — but its result is a shell exit code. The one sentence a
   household needs, *this dump restored on this date and matched the live ledger*, is written
   nowhere and exposed by no endpoint, so the SPA cannot show it.
4. **The backups are the crown jewels at 0644 in plaintext.** Nineteen copies of the full ledger are
   `-rw-r--r--` in a gitignored directory, and only the *offsite* copy is encrypted, only when a
   passphrase happens to be set. `backups/` is invisible to review, so nobody would notice if the
   mode or the retention changed.
5. **The tax subsystem's data is outside version control, and its documentation is one word.**
   `backend/app/data/tax_breaks.md` (105,214 bytes) and `market_history.json` (12,121 bytes) are read
   at runtime by `analytics/tax_breaks.py` (`CATALOG_PATH`) and `market/history.py:33`, `:115`;
   `git ls-tree HEAD` has neither and `git check-ignore` does not exclude them. A scoped `git add
   backend/app/api backend/app/analytics` ships an engine whose catalog is missing, failing at first
   request.
6. **The import audit trail is more truthful than the screen, and rollback cannot undo what it
   counts.** `ImportBatch.rows_probable` / `rows_updated` (migration `a8d3e1f7c2b6`) are computed,
   persisted and serialized but the batches table renders only Imported / Duplicates / Errors
   (`pages/imports.tsx:549-590`), and `delete_import_batch` (`services/imports.py:606-614`) removes
   only rows with this batch id — so a re-import that rewrote twelve rows reads as
   "0 imported · 40 duplicates" and stays rewritten.
7. **"Local LLM" is still a label, on a wider surface than when it was written.** `base_url` is
   `Field(min_length=8, max_length=300)` and nothing else; three callers now reach a model — the
   assistant client, the categorizer (`services/category_suggestions.py:346`, interpolation of raw
   merchant strings, no audit row) and the tax narrator. Any member can point all three at a public
   API and the advisor will POST the household bundle. The default install is simultaneously
   insecure by configuration: `.env.example` says `ENV=production` next to an open registration
   switch and a demo login, and the login throttle trusts a client-chosen header.

## Proposed improvements

| ID | Proposal | Why | Size | Confidence | Status |
|----|----------|-----|------|------------|--------|
| R20 | Commit eight runs of work in reviewable slices | `main` still serves the leak; a live database runs unreviewed code | M | high | proposed |
| R23 | Make a backup's status record a restore, not a dump | Green means "a process wrote a file" — a restart counts | S | high | proposed |
| R5 | Ship a restore path for the household export | Backup is one-way; `decrypt_export` only ever met a test | M | high | partly in tree |
| R19 | One trust boundary for every model path | Unvalidated `base_url` + unaudited categorizer = one hole | M | high | proposed |
| R6 | Refuse to run production on development defaults | Open registration + demo login + dev secret in "production" | S | high | proposed |
| R22 | Make an import batch tell the whole story | Corrections are counted, hidden, and not rolled back | S | high | proposed |
| R17 | One file-permission story for every household artifact | Session files and now the dumps are 0644, sweeps incomplete | S | high | half in tree |
| R8 | Declare CSRF and CSP once, at the edge | 72 hand-called checks across 16 files; no CSP at all | M | high | proposed |
| R21 | Use one clock for "today" | 13 sites and 38 sites disagree for five hours a day | S | high | proposed |
| R10 | Show the model's toolbox and the tools it used | Provenance is the product's claim and the count rots (20 vs "14") | S | high | proposed |
| R9 | Give passwords a schema and sessions an exit | 500 on a missing key; password change leaves old sessions alive | S | high | proposed |
| R7 | Rate-limit on an address the client cannot choose | Login throttle trusts `X-Forwarded-For` | S | high | proposed |
| R13 | Reconcile stored balances against the ledger | Detects missing months and unimported accounts | M | medium | proposed |
| R12 | Make money exact where decisions are made | "Over budget" and "tax saved" must not depend on float drift | M | medium | proposed |

### R20 — Commit eight runs of work in reviewable slices
(Size M · confidence high · status proposed)

**Problem.** `HEAD` is `7b4d5bc`, dated 2026-12-01; the tree holds 93 modified files and 43
untracked paths, 5,772 added lines in tracked files alone, and has now been static since 2026-12-11
08:15 — a full 72 hours, with the database growing underneath it (dumps +18 % in four days). Both
consequences are live rather than hypothetical: `main` still serves `def _rows(db, model)` at
`services/export.py:37` (called unscoped at `:81`), so the cross-household leak is on the branch
anyone would deploy; `.github/workflows/ci.yml` has never run; and the tree holds the only copy of a
105 KB licensed catalog (`backend/app/data/tax_breaks.md`) that a test pins at 386 items, plus
`docs/` and this roadmap, neither of which git has ever seen.

**Proposal.** Purely a packaging PR — **no behaviour change**. Branch off `main`, then land the tree
as thirteen ordered commits that each pass on their own:
(1) `feat(imports): server-side sessions and the 5 000-row guard` (`services/import_sessions.py`,
`api/imports.py`, `schemas/`, `test_import_sessions.py`);
(2) `fix(imports): token dedupe, pending→posted promotion, update counters` (`services/imports.py`,
`models/imports.py`, migration `a8d3e1f7c2b6`, `schemas/transactions.py`, `test_imports.py`);
(3) `fix(export): household-scope every table and strip credentials` (`services/export.py`,
`test_export.py`);
(4) `feat(llm): advisor, allocation plan, household profile` (`analytics/allocation_plan.py`,
`analytics/opportunities.py`, `api/advisor.py`, `llm/`, `schemas/advisor.py`, migrations
`f6b9c3d8a1e4`, `a3c1f7e2b9d5`, `d7f2a05c9b31`);
(5) `feat(imports): statement PDF parsing` (`imports/pdf_import.py`, `api/imports.py`,
`test_pdf_import.py`);
(6) `feat(spending): categorizer wizard` (`services/category_suggestions.py`,
`components/categorizer-wizard.tsx`, `test_category_suggestions.py`);
(7) `feat(spending): card payments are transfers, and uncovered payments are visible`
(`services/card_payments.py`, `services/recognition.py`, `analytics/spending.py`,
`analytics/income_allocation.py`, `analytics/data_quality.py`, `test_card_payments.py`);
(8) `feat(networth): daily snapshot backfill` (`services/snapshots.py`, `analytics/networth.py`,
`api/accounts.py`, `test_snapshots.py`);
(9) `feat(tax): federal tax-break catalog, matches and plan` (`analytics/tax_breaks.py`,
`backend/app/data/tax_breaks.md`, `api/advisor.py`, `models/planning.py`, migration
`b7e4c9d1a2f3`, `schemas/advisor.py`, `test_advisor.py`) — **plus the README section the tab has
never had**;
(10) `feat(ui): mobile layout, toaster, pull-to-refresh, overview caveats, advisor tabs`
(`frontend/src/**`);
(11) `feat(backup): nightly dumps and a rehearsed restore` (`docker/backup.sh`,
`docker/backup.Dockerfile`, `docker/backup-fingerprint.sql`, `scripts/*.sh`, `Makefile`,
`docker-compose.yml`, `docs/backup.md`);
(12) `chore(ci): add the workflow` (`.github/workflows/ci.yml`);
(13) `docs: architecture, backup and product roadmap` (`docs/architecture.md`, `docs/backup.md`,
`product-roadmap.md`) — the analysis record gets a history of its own, so the next run diffs a
commit instead of a scratch file.
Then open one PR with those thirteen commits and let CI run on it.

**Touch points.** `.gitignore` (`/backups/` at `:160` must stay; confirm `backend/app/data/` is
*not* ignored), `.github/workflows/ci.yml`, `docs/`, `product-roadmap.md`, and the file groups
above. Nothing else should be edited in this PR; if a test fails, that is a finding for a follow-up,
not a reason to rewrite the feature.

**Acceptance.** `git rev-list --count main..HEAD` = 13; each commit's diff is confined to one area;
`git diff main..HEAD --stat` matches the working tree's current byte content (no rewrite);
`git ls-files backend/app/data` lists **both** `tax_breaks.md` and `market_history.json`;
`git ls-files docker/backup.sh docs/backup.md product-roadmap.md` is non-empty; `grep -n -i "tax
break" README.md` returns the new section; CI's first run on the PR is green or its failures are
opened as separate issues; after merge, `git show main:backend/app/services/export.py` contains
`_household_select` and `git log --oneline -1 main` is not `7b4d5bc`.

**Risk.** A test that only passes on the author's machine will surface here. Do not fix it by
loosening the test in the same commit — that is exactly the review the split exists to enable. Do
not squash; the point is revertability. Keep the backup scripts their own slice: they are shell,
they run unattended, and they are the piece most likely to need a targeted revert. If thirteen
slices cost more than a day, collapse 4–8 into "feat(analytics): advisor, allocation, tax,
snapshots" but keep 9, 11 and 13 separate — two introduce operational or licensed surface and the
third is the record of why.

### R23 — Make a backup's status record a restore, not a dump
(Size S · confidence high · status proposed)

**Problem.** The system produces dumps nightly and can say nothing about whether they work.
`docker/backup.sh:96-101` writes `status.json` with `last_success`, `file`, `bytes`, `seconds`,
`sha256`, `database`; `docker-compose.yml:63` declares the service healthy when that file is younger
than 172 800 s. Two things are wrong with that. First, it describes the *writer*, not the artifact:
`pg_restore --list` (`:86-90`) proves the archive is readable, never that it loads or contains
today's rows, and a truncated-but-listed dump stays green for two days. Second, it cannot say what
triggered the dump: `BACKUP_ON_START` defaults to `true` (`:30`) and `main` calls `take_backup` both
at startup (`:198`) and on the timer (`:208`), writing identical fields — and the filenames show
both paths in use (three dumps inside 75 seconds on Dec-10, three on Dec-12), so a restart resets
the freshness clock and masks a broken timer indefinitely. `scripts/verify-backup.sh` — the one
script that restores into a new DB, a wiped DB and compares `backup-fingerprint.sql` against the
live database — writes no record, and `api/health.py` has no backup field, so the SPA cannot show
any of it.

**Proposal.** (1) Extend `status.json`, atomically and preserving existing keys, with
`trigger` (`scheduled | startup | manual`, from `main`'s call site), `verified_at`,
`verified_dump`, `verified_rows` written by `verify-backup.sh` on success and `verify_failed_at` +
`verify_error` on failure; give the script `--json` so it can run unattended. (2) `GET /health`
gains a read-only `backup` object — `{last_success_hours, last_scheduled_hours,
last_verified_hours, state}` where `state` is one of `fresh | stale | missing | unverified`
(fresh = a **scheduled** dump < 36 h old and a verified restore < 168 h) — computed from
`status.json`, never gating startup and never 503. (3) Change the compose healthcheck to require
`state != missing` **and** `last_verified_hours < 168`, so green means "restored this week".
(4) Surface the same object in the data-quality envelope so the advisor's caveats and the Overview
page inherit it, and document a weekly `make backup-verify` cron in `docs/backup.md` §7.

**Touch points.** `docker/backup.sh` (`:96-101`, `:190-210`), `scripts/verify-backup.sh`,
`docker-compose.yml` (`:63`), `backend/app/api/health.py`, `backend/app/config.py`
(`BACKUP_STATUS_PATH`, default `backups/status.json`), `backend/app/analytics/data_quality.py`,
`docs/backup.md`, `Makefile`, new `backend/app/tests/test_health.py`.

**Acceptance.** With a fixture `status.json` that has `last_success` but no `verified_at`,
`/health` reports `state: "unverified"` and the compose healthcheck **fails**; a `status.json` whose
only recent entry has `trigger: "startup"` reports `stale` and names the last scheduled dump's age;
after `verify-backup.sh` runs against a scratch database, the file contains
`verified_at`/`verified_rows` and `/health` reports `fresh`; a dump whose sha256 does not match is
recorded as `verify_failed_at` with a reason and health stays `unverified`; deleting `status.json`
yields `missing` with HTTP 200 (no 500, no startup failure); the existing health test still passes.

**Risk.** The rehearsal restores into scratch databases only — it must never touch `pecunia`, and
the script already takes a target name; keep that hard requirement in the test. Do not turn a stale
backup into a failed health check that takes the app down: the household still needs to read its
ledger on the morning the backup broke. Report the state; alert on it; never gate on it. And do not
"fix" the startup dump by disabling `BACKUP_ON_START` — dumping on boot is right; the bug is that
the record cannot tell you it happened.

### R5 — Ship a restore path for the household export
(Size M · confidence high · status partly in tree, uncommitted)

**Problem.** The dump half is written and now demonstrably running (R23 covers proving it), but the
*household export* is still one-way: `api/export.py` has exactly two routes — `GET /backup.json`
(`:17`) and `POST /backup.encrypted` (`:31`) — and `decrypt_export` (`services/export.py`) is called
only by a test that round-trips a blob, never a database, even though `EXPORT_MODELS` is ordered
parents-first "so a restore pass can insert in this order". A household that moves from a
`docker compose` install to a NAS, or that wants its data out of PostgreSQL and back, has a
documented export and an undocumented dead end.

**Proposal.** (1) Land the untracked backup subsystem as its own commit (R20 slice 11) — do not
rewrite it. (2) `POST /api/export/restore` (owner-only, CSRF) accepting the JSON or
`.pecunia-enc` blob, validating `export_format`/`version`, returning a dry-run summary first
(counts per table, refusals), then importing into an **empty** household in one transaction with
new ids and preserved `source_transaction_id`. (3) Refuse a non-empty target unless `?replace=true`,
and never merge.

**Touch points.** `backend/app/services/export.py` (`EXPORT_MODELS`, `decrypt_export`),
`backend/app/api/export.py`, `backend/app/schemas/`, `backend/app/tests/test_export.py`,
`docs/backup.md`, `README.md` § Backup & restore (`:452`).

**Acceptance.** Export → wipe → restore → per-table counts equal and a sampled transaction matches
field for field; wrong passphrase → 400 with nothing written; restore into a non-empty household
refused unless `?replace=true`; a blob with a foreign `export_format` → 422; dry-run writes nothing
and its counts match the subsequent real run.

**Risk.** FK remapping is the whole difficulty; import as a fresh household (new UUIDs, dedupe keys
recomputed) rather than attempting in-place overwrite. Keep it owner-only and dry-run-first. This is
the endpoint that can destroy a ledger — every refusal must happen before the first write.

### R19 — One trust boundary for every model path
(Size M · confidence high · status proposed · absorbs R15)

**Problem.** Two halves of the same hole. First, the "local model only" constraint is documentation,
not code: `EndpointCreate.base_url` is `Field(min_length=8, max_length=300)` and nothing else
(`schemas/llm_endpoints.py:14`); the update, probe and discover schemas repeat it; `resolve_config`
(`services/llm_endpoints.py:351`) returns the stored row and both clients do
`await client.post(f"{self.base_url}/api/chat", ...)` (`llm/client.py:99`, `:174`). A member can
point the analyst at a public API and `generate_advisor_report` posts the full profile + spending +
allocation bundle; the same door is an SSRF surface (server-side fetch of a typed URL, including
link-local metadata addresses). Second, a caller bypasses the gateway entirely:
`services/category_suggestions.py` imports `get_llm_client` (`:24`) and calls it at `:346`,
interpolating raw merchant strings (`llm/prompts.py`, `CATEGORIZER_PROMPT_TEMPLATE`) with no fence
and no length cap, and writing no `LlmToolAuditLog` row. `docs/architecture.md` still describes
categorization as deterministic rules only (`:33`). There are now three callers of the model — the
assistant, the categorizer and the tax narrator — and one of them is both unvalidated and
unaudited.

**Proposal.** (1) One validator, `assert_local_endpoint(url)`, used by create/update/probe/discover
and again inside `resolve_config` (the single place every client is built): require scheme
`http`/`https`, resolve the host, accept only loopback, RFC1918, CGNAT (100.64/10, for Tailscale),
link-local or a `.local` mDNS name; reject the rest with one message naming the rule ("Pecunia talks
to models on your own network only"). One operator escape hatch read from the environment
(`ALLOW_PUBLIC_LLM_ENDPOINT`, default off), documented in README § Security model — a constraint
that can be relaxed deliberately is still a constraint. (2) Route the categorizer's model call
through the same gateway helper as the assistant so it inherits the validator, and give it what the
gateway already has: a fenced, length-capped prompt block for merchant text, `max_tokens` and a
schema-validated parse, and one `LlmToolAuditLog` row per call. (3) Correct `docs/architecture.md`
to say categorization is model-assisted and advisory.

**Touch points.** `backend/app/schemas/llm_endpoints.py`, `backend/app/services/llm_endpoints.py`
(`normalize_base_url:75`, `probe:227`, `endpoint_config:321`, `resolve_config:351`),
`backend/app/llm/client.py:336` (`get_llm_client`), `backend/app/llm/prompts.py`,
`backend/app/services/category_suggestions.py` (`:24`, `:346`), `backend/app/config.py`,
`frontend/src/components/model-tab.tsx`, `backend/app/tests/test_llm_endpoints.py`,
`backend/app/tests/test_category_suggestions.py`, `docs/architecture.md:33`, `README.md` § Security
model (`:480`).

**Acceptance.** `POST /llm/endpoints` with `https://api.openai.com/v1` → 422 and no row; with
`http://192.168.1.10:1234/v1` and `http://localhost:11434` → 201; a row inserted directly into the
database with a public host is refused at resolve time with `LlmUnavailableError` and **no HTTP
request is made** (transport mock); a probe of a public URL returns the same refusal; the
categorizer's path is refused by the same check and, on the allowed path, writes exactly one audit
row per call; a 2,000-character merchant name is truncated or rejected, never interpolated whole;
`ALLOW_PUBLIC_LLM_ENDPOINT=true` restores the old behaviour.

**Risk.** Someone may legitimately run a model on a public VPS or a VPN address outside CGNAT; the
env var plus a stated default is the answer. Do not weaken the check to a warning — the point is
that the default install cannot exfiltrate. Keep the categorizer's *behaviour* identical (advisory
suggestions a person accepts); this PR changes plumbing, not the product.

### R6 — Refuse to run production on development defaults
(Size S · confidence high · status proposed)

**Problem.** `.env.example` ships `ENV=production` (`:9`), `ALLOW_OPEN_REGISTRATION=true` (`:37`)
and `SEED_DEMO=true` (`:63`) as one copy-pasteable block. `config.py` defaults to
`dev-only-insecure-secret-change-me` (`:19`), open registration (`:35`) and a known demo login
(`:54-56`), and nothing refuses to boot on any of them. A household that follows the quickstart
gets an internet-facing-by-LAN app whose first visitor can register and read the ledger.

**Proposal.** A startup guard that fails fast (one clear message, no traceback) when
`ENV=production` and any of: secret equals the default, `ALLOW_OPEN_REGISTRATION` is on,
`SEED_DEMO` is on. Fix `.env.example` to ship `ENV=development` with the production block commented
and explained. Generate a secret on first run into `data/secret_key` (0600) if none is provided, or
refuse and say how.

**Touch points.** `backend/app/config.py` (`:19`, `:35`, `:54`), `backend/app/main.py` (startup),
`.env.example` (`:9`, `:37`, `:63`), `README.md` quickstart, `backend/app/tests/test_auth.py`.

**Acceptance.** `ENV=production` + default secret → process exits non-zero naming the variable;
open registration in production → same; `ENV=development` boots unchanged; a generated secret
persists across restarts and is 0600; the test suite runs with the guard satisfied.

**Risk.** CI and the demo compose file both need `ENV=development`; update them in the same PR or
the guard reads as a broken build. Do not soften it to a log line — a warning in a log nobody reads
is the current state.

### R22 — Make an import batch tell the whole story
(Size S · confidence high · status proposed)

**Problem.** The import path counts its corrections and the screen never shows them.
`ImportBatch.rows_probable` (`models/imports.py:35`) and `rows_updated` (`:37`, added by migration
`a8d3e1f7c2b6`) are filled by `services/imports.py:402`, `:427` — a pending→posted promotion, a
settled amount, a corrected date — and returned by `ImportBatchOut`
(`schemas/transactions.py:110-111`). The "Recent import batches" table renders only Imported /
Duplicates / Errors (`pages/imports.tsx:549-590`), so a re-import that rewrote twelve rows reads as
"0 imported · 40 duplicates". `delete_import_batch` (`services/imports.py:606-614`) then deletes
only transactions whose `import_batch_id` is this batch, so rollback leaves those corrections in
place. A household reconciling a statement cannot tell whether "no new rows" meant "nothing
changed" or "twelve rows changed".

**Proposal.** Show both counters in the batches table (and in the batch detail, with the fields they
touched), have the rollback preview state exactly what it will not undo ("12 updated rows are not
reverted"), and add one line to the import result toast: "0 new · 40 duplicates · 12 updated". No
schema change; the data is already there.

**Touch points.** `frontend/src/pages/imports.tsx` (`:549-590`), `frontend/src/lib/types.ts`
(`ImportBatch`), `backend/app/schemas/transactions.py` (`:110-111`), `backend/app/services/imports.py`
(`:606-614`, the delete/preview response), `backend/app/tests/test_imports.py`.

**Acceptance.** A batch with `rows_updated=12` renders "12 updated" and the rollback dialog names
the 12 as not revertible; a batch with zero corrections renders no extra column noise; the API
contract test asserts both fields survive `ImportBatchOut`; existing import tests pass.

**Risk.** Adding a column to a dense table can crowd the mobile layout; put the corrections in the
existing status cell (as a suffix) rather than a sixth column. Do not invent an auto-revert — see
Open Question 3.

### R17 — One file-permission story for every household artifact
(Size S · confidence high · status half in tree)

**Problem.** Two families of file now carry the ledger at 0644, and only one of them has been
looked at. Uploads: `create_session` writes with `path.write_bytes(content)`
(`services/import_sessions.py:77`) and `write_text` for the metadata (`:89`) — no `mode=`, so 0644
under the default umask; `sweep_expired` (`:138`) runs only on the next upload and globs `*.json`,
so an abandoned `.csv`/`.jsonl` is never reclaimed; `read_rows` does
`session.path.read_bytes()` (`:166`), contradicting its "bounded chunks" docstring. Backups: every
one of the nine dumps in `backups/` is `-rw-r--r--` — the whole ledger plus credential rows — and
`mkdir -p "$BACKUP_DIR"` (`docker/backup.sh:186`) creates the directory with the default mode. The
PDF half of the import guard is done and uncommitted: `api/imports.py:109-134` refuses more than
`HARD_ROW_LIMIT` before committing and returns a 500-row preview plus `truncated` and
`session_token`.

**Proposal.** One helper, `secure_write(path, data, mode=0o600)`, built on
`os.open(..., O_WRONLY | O_CREAT | O_EXCL, mode)`, used by every session write and by the dumper's
`status.json`; `_root()` created `0o700`; `sweep_expired` globbing `*` (metadata and payload) and
called at the end of `commit` as well as at upload; `read_rows` reading in bounded chunks so the
memory ceiling matches the docstring. In `docker/backup.sh`, create `BACKUP_DIR` with `install -d
-m 700` and `chmod 600` each dump and `.sha256` immediately after the atomic rename. One test per
file type asserting `stat.S_IMODE`, one asserting an orphaned payload is swept.

**Touch points.** `backend/app/services/import_sessions.py` (`:60-100`, `:138`, `:166`),
`backend/app/api/imports.py`, `docker/backup.sh` (`:90-110`, `:186`),
`backend/app/tests/test_import_sessions.py`, `docs/backup.md`.

**Acceptance.** A created session file reports `0o600` and its directory `0o700`; an expired
`.csv`/`.jsonl` with no metadata is deleted by the next sweep; `read_rows` never holds more than the
chunk size (assert with a generated 5,000-row file); a dump written by the script is `0o600` in a
`0o700` directory (shell test or a `stat` assertion in `scripts/verify-backup.sh`); the existing
import suite passes unchanged.

**Risk.** A restrictive umask can break a deployment that runs the sweeper or the dumper as another
user. Keep the directories owned by the app user and document it in `docs/backup.md`; do not relax
the mode to make a sidecar work. Local dumps stay plaintext by design (see "Explicitly not doing");
their protection is the mode plus full-disk encryption.

### R8 — Declare CSRF and CSP once, at the edge
(Size M · confidence high · status proposed)

**Problem.** CSRF is a convention, not a mechanism: `enforce_csrf(request)` is called by hand **72**
times across **16** non-test files, and the count grows with each route (the tax-break plan and
dismissal endpoints added three, `api/advisor.py:133`, `:155`, `:180`). The next route that forgets
the call is unprotected and nothing fails. There is no CSP at all:
`docker/pecunia-headers.conf:4-6` sets `X-Content-Type-Options`, `Referrer-Policy` and
`X-Frame-Options`, and `grep -rn "Content-Security-Policy" docker/ frontend/` returns nothing — the
app that stores a household's entire ledger defends against clickjacking but not injected script.

**Proposal.** One ASGI middleware that requires `X-CSRF-Token` on every unsafe method except an
explicit allowlist (login, register, the connector callback), comparing against the session-bound
token; delete the 72 call sites in the same PR. Add the CSP to `docker/pecunia-headers.conf`
alongside the three existing headers, with the directive set proven by the existing PWA smoke test,
and a test that enumerates `app.routes` and asserts every mutating path returns 403 without the
header — so the *next* route is protected by construction.

**Touch points.** `backend/app/api/__init__.py`, `backend/app/security/csrf.py`,
`backend/app/main.py` (`add_middleware` at `:63`), `docker/pecunia-headers.conf`,
`docker/nginx.conf`, `backend/app/tests/test_auth.py`, `frontend/scripts/pwa-verify.mjs`.

**Acceptance.** The route-enumeration test fails when a new unprotected `POST` is added and passes
on the branch; `POST /api/auth/logout` without the token → 403; `grep -rn "enforce_csrf(" backend/app`
returns 0 and the auth/imports/advisor/categorizer suites stay green; `npm run verify:pwa` passes
with the CSP in place.

**Risk.** ECharts and inline styles may need `'unsafe-inline'` for `style-src`; let the PWA script
prove it rather than guessing, and ship CSP report-only first if the smoke test disagrees.

### R21 — Use one clock for "today"
(Size S · confidence high · status proposed)

**Problem.** The backend has two definitions of the current date. `analytics/base.py:123` defines
`today_utc()` (`datetime.now(UTC).date()`), used **38** times in non-test code; **13** non-test,
non-seed call sites still use the host's local `date.today()` — `analytics/monthly.py:43` (which
anchors "this month"), `services/snapshots.py:140`, `:222`, `api/accounts.py:287`, `:333`,
`api/recurring.py:49`, `:173`, `services/household_profile.py:43`, `:48` (the birth-year bound),
`services/realtyapi.py:344`, `:363`, `:381`, `imports/providers.py:53`. `.env.example` ships
`TZ=America/New_York` while the app runs in a UTC container, so between 19:00 and midnight local the
month anchor says one day and the freshness report (`analytics/data_quality.py`, `today_utc()`) says
another. The tax engine already uses `today_utc()` (`analytics/tax_breaks.py:2180`, `:2201`), so it
is on the correct side and would inherit the disagreement for a December-31 run. That edge is now
seventeen days away.

**Proposal.** Pick `today_utc()` as the one business clock (the data is already stored in UTC-dated
fields), replace every non-test `date.today()` with it, and make the injectable seam explicit: those
functions take `today: date | None = None` and default to `today_utc()`, so a test can pin the
boundary. Leave `seed.py` free to use a local anchor if the demo data is meant to look local, and
say so in a comment. One test pins the clock to `23:30 America/New_York` and asserts the month
anchor, the snapshot window end and the data-quality freshness agree.

**Touch points.** `backend/app/analytics/base.py` (`today_utc`), `analytics/monthly.py`,
`services/snapshots.py`, `api/accounts.py`, `api/recurring.py`, `imports/providers.py`,
`services/household_profile.py`, `services/realtyapi.py`, `backend/app/tests/test_snapshots.py`,
`test_analytics.py`.

**Acceptance.** `grep -rn "date.today()" backend/app` returns matches only in `seed.py` and tests;
the boundary test passes with the clock frozen at 23:30 local and fails against current code (red on
base, green on branch); the analytics/snapshot/recurring suites produce identical values with the
clock pinned at midday UTC.

**Risk.** Changing the anchor can shift a demo dataset by one day in the UI; that is the bug being
fixed, but it will look like a regression in screenshots. Regenerate the reference screenshots in
the same PR (`frontend/public/screenshots/`) so the diff is explained rather than surprising.

### R10 — Show the model's toolbox and the tools it used
(Size S · confidence high · status proposed)

**Problem.** The product's claim is "every number came from a tool", and neither half is visible.
Both clients build a local `made` list inside the tool loop and then return `"tool_calls_made": []`
on every path that has tool calls (`llm/client.py:75`, `:127`, `:156`, `:273`, `:313`); `chat()`
persists `tool_calls=[{"name": n} for n in response.get("tool_calls_made", [])]`
(`llm/service.py:117`), so `llm_message.tool_calls` is always `[]` and no component renders it.
`AnalysisReport` stores `cited_data` and `model_name` but not the tools called while writing it.
From the other side, the household cannot see the toolbox at all: there is no `GET /llm/tools`
route (`api/llm_routes.py:25-103` has conversations, messages, chat, brief, reports, audit-log), and
the count has rotted to "14" in `README.md:58` and `:487` while `TOOL_REGISTRY` (`llm/tools.py:280`)
and `TOOL_DEFINITIONS` (`:330`) both hold **20** — the tax-break tool added on Dec-11 was never
announced anywhere.

**Proposal.** Return the real `made` list on all five paths; persist and render it on each assistant
message and on advisor reports; add `GET /llm/tools` reading `TOOL_DEFINITIONS` (name, description,
read-only flag) and a collapsible "What the analyst can read" panel on the model tab; replace the
README's hard-coded 14 with 20 and a pointer to the endpoint so it cannot rot again.

**Touch points.** `backend/app/llm/client.py` (`:75`, `:127`, `:156`, `:273`, `:313`),
`backend/app/llm/service.py` (`:117`), `backend/app/api/llm_routes.py`, `backend/app/schemas/advisor.py`,
`frontend/src/components/model-tab.tsx`, `frontend/src/pages/assistant.tsx`,
`frontend/src/pages/advisor.tsx`, `README.md:58`, `:487`, `backend/app/tests/`.

**Acceptance.** A chat that calls two tools persists `tool_calls` with two names and the bubble
renders them; `GET /llm/tools` returns 20 entries and matches `TOOL_REGISTRY` (a test asserts the
counts are equal, so adding a tool updates one place); the README count equals the registry length.

**Risk.** `tool_calls` is stored JSON on existing rows; render tolerantly for the historical `[]`
rather than migrating. Do not expose tool *arguments* (they can contain amounts) — names plus a
description are enough for provenance.

### R9 — Give passwords a schema and sessions an exit
(Size S · confidence high · status proposed)

**Problem.** `change_password` takes `payload: dict` and indexes `payload["new_password"]` — a
missing key is a 500, and there is no length or complexity rule (registration validates through a
request model; this path bypasses it). Success updates the hash and does nothing else:
`revoke_user_sessions` exists but is called only for member deactivation/removal, so a password
changed because it leaked leaves the old session cookies working. Sessions live
`session_ttl_hours` with no idle timeout even though `last_seen_at` is recorded on every request,
and are never rotated.

**Proposal.** A `ChangePasswordRequest` model with the same validator registration uses; on success
revoke every other session and re-issue the caller's; add `POST /auth/sessions/revoke-all` ("sign
out everywhere"); add an idle expiry driven by the already-recorded `last_seen_at`.

**Touch points.** `backend/app/api/auth.py` (`:173`), `backend/app/schemas/auth.py`,
`backend/app/security/sessions.py`, `frontend/src/pages/settings.tsx`,
`backend/app/tests/test_auth.py`.

**Acceptance.** Blank/short new password → 422 (not 500); a second device's cookie stops working
after a password change while the caller stays signed in; revoke-all kills every session but the
caller's; a session idle past the threshold returns 401 and is deleted.

**Risk.** Logging out other family devices is the point, but it must be stated in the confirmation
copy so it does not read as a bug.

### R7 — Rate-limit on an address the client cannot choose
(Size S · confidence high · status proposed)

**Problem.** The login throttle keys on
`request.headers.get("x-forwarded-for", request.client.host)` (`api/auth.py:37-38`). `X-Forwarded-For`
is client-supplied unless a trusted proxy overwrites it, and `docker/nginx.conf` does not strip it,
so the one control that protects the login page is bypassed by adding a header — a new value per
attempt, unlimited guesses against a 6-digit-password household.

**Proposal.** Resolve the client address through a `TRUSTED_PROXIES` setting (comma-separated CIDRs,
default empty): only when the immediate peer is trusted do we read the rightmost `X-Forwarded-For`
entry; otherwise use `request.client.host`. Bucket the limiter on that value plus the submitted
username, and set `proxy_set_header X-Forwarded-For $remote_addr` (not `$proxy_add_x_forwarded_for`)
in `docker/nginx.conf` so the app sees one address.

**Touch points.** `backend/app/api/auth.py` (`:37-38`), `backend/app/config.py`,
`docker/nginx.conf`, `backend/app/tests/test_auth.py`, `README.md` § Security model.

**Acceptance.** 10 failed logins with a rotating `X-Forwarded-For` from an untrusted peer → 429 on
the 11th; the same header from a configured trusted proxy is honoured; a single attacker rotating
usernames is still throttled per address; the existing auth suite passes.

**Risk.** A household behind Tailscale Serve or a reverse proxy needs the CIDR configured or it
throttles itself; document the one line in the quickstart, and default to "no proxy trusted", which
is correct for the LAN install.

### R13 — Reconcile stored balances against the ledger
(Size M · confidence medium · status proposed)

**Problem.** Net worth reads balance snapshots (falling back to `current_balance`) while cash flow
and spending read transactions, and nothing compares the two. `generate_data_quality_report`
(`analytics/data_quality.py:24`) reports transaction and snapshot freshness per account plus
`uncovered_card_payments` (`:126-154`) — exactly the right shape — but never "the balance moved $830
and the ledger explains $610". So a household that missed a month, or a card that was never linked,
gets a confident net worth and an internally inconsistent history with no page that says so.
`backfill_daily_snapshots` (`services/snapshots.py:126`) fills missing dates with
`source="derived"` rows reconstructed *from the same transactions*, so a naive reconciliation on a
backfilled account would compare the ledger with a projection of itself and report a perfect zero.

**Proposal.** `reconcile_account(db, account_id, window)`: compare the delta between two **observed**
balance points (snapshots whose `source` is not `"derived"`, or oldest observed →
`current_balance`) against the sum of **all** posted transaction amounts in that window (transfers
included — they move balances even though they are not spending). Emit `unexplained_delta` per
account into the data-quality envelope next to `uncovered_card_payments`, raise a `ledger_gap` alert
above `max($5, 0.5 % of movement)`, and add the totals to the AI brief's caveats. Accounts whose only
snapshots are derived report `not_reconcilable` rather than zero — reusing the `SOURCE_DERIVED`
constant the model already has.

**Touch points.** new `backend/app/analytics/reconcile.py`, `analytics/data_quality.py`,
`analytics/alerts.py`, `analytics/networth.py` (caveat), `backend/app/api/analytics.py`,
`frontend/src/pages/networth.tsx`, `backend/app/tests/` (new `test_reconcile.py`).

**Acceptance.** Two observed snapshots with fully imported activity → gap 0 and no alert; deleting
one transaction from the window → gap equals exactly that amount; an account with only derived
snapshots → `not_reconcilable`, no alert; one observed snapshot → `not_reconcilable`; transfers
counted in the delta and not flagged as spending; a 3-day timing skew under tolerance stays quiet.

**Risk.** Snapshot timing (mid-day capture vs posted dates) manufactures small gaps — use
`as_of_date` end-of-day semantics and a stated tolerance, and put both in `methodology`. The
derived-snapshot exclusion is the load-bearing part; without it the feature reports success on
exactly the households that need it.

### R12 — Make money exact where decisions are made
(Size M · confidence medium · status proposed)

**Problem.** `money()` returns `round(float(value), digits)` (`analytics/base.py:161-164`), and the
comparisons that produce a sentence to the household are made on those floats: budget over/under,
goal progress, and now the tax plan, which sums per-item savings into a headline `total_savings`
(`analytics/tax_breaks.py:2074`) that the UI prints with `digits={0}` (`pages/advisor.tsx:763`).
Two orders of addition can differ by a cent; a `>=` on a threshold can flip. Nothing here is
catastrophic, but "you are $0.00 over budget" and "you saved $1,240" are the two sentences a
household will check with a calculator.

**Proposal.** Convert at the boundary: store `Numeric(14, 2)` where already stored, and inside the
analytics layer compute decision values with `Decimal` from `str(row.amount)` and quantize once at
the end (`ROUND_HALF_UP`). Serialize as strings in the API for money fields; keep `money()` only
for chart display. Apply to budgets, goals, tax plan totals and the allocation plan.

**Touch points.** `backend/app/analytics/base.py` (`money`, new `dec`), `analytics/budgets.py`,
`analytics/goals.py`, `analytics/tax_breaks.py` (`:2012-2074`), `analytics/allocation_plan.py`,
`backend/app/schemas/advisor.py`, `frontend/src/pages/advisor.tsx` (`:763`),
`backend/app/tests/test_analytics.py`, `test_advisor.py`.

**Acceptance.** A budget at exactly its limit with three 33.33 expenses reports `remaining == 0`,
not `-0.01`; the tax plan's total equals the sum of its displayed rows to the cent under
`Decimal`; API money fields serialize as strings and one frontend formatter is the only parse; all
existing analytics tests pass with `Decimal`-equivalent values.

**Risk.** A wire-format change ripples into the SPA and the export file. Do it in one PR with the
frontend formatter, keep the export version bumped if the type changes, and do not attempt to
migrate historical stored floats — convert at read time.

## Sequence

1. **Now — commit (R20).** Eighth run, the tree is static and the database is not: the code serving
   a live, growing ledger exists only as an unreviewed diff. Thirteen ordered commits, one PR, no
   behaviour change. If a test fails, open it as an issue; do not rewrite the feature inside the
   packaging PR. Slice 9 must carry the README section for the tax tab, or the newest product
   surface ships undocumented; slice 13 makes this file reviewable.
2. **Now — the backup that can prove itself (R23), then the export restore (R5).** The dumps exist
   and nobody has ever loaded one; one small PR adds the trigger and the restore record so
   `status.json` becomes evidence instead of an mtime. R5 is the other direction and belongs right
   after, while `EXPORT_MODELS` is in view.
3. **Now — the one-file holes (R6, R22).** R6 because `.env.example` says production and opens
   registration; R22 because the import path counts corrections the UI hides. Both small, both
   backend-plus-one-file.
4. **Next — close the boundary (R19 → R17).** R19 carries the URL validator and the categorizer's
   audit row in one PR, because they are the same hole; then R17, the file modes (session store and
   the nine dumps) and the sweeper.
5. **Next — make the numbers provable (R21, R13, R12).** The single business clock first (the tax
   plan's December-31 edge is seventeen days away); then reconciliation, which must exclude
   `source="derived"` snapshots or it certifies exactly the households it exists to catch; then
   exact money at decision points.
6. **Then — the edges (R8, R9, R7, R10).** Independent, small, mostly backend; a second agent can
   run them in parallel with step 5. R8 first because the CSRF call count is 72 and the next route
   is one `git add` away from being unprotected.

## Explicitly not doing

- **No trading, money movement, bill pay or transfers.** Product non-goal (`README.md` opening).
- **No cloud LLM, telemetry, hosted sync or third-party analytics.** Local-first is the product;
  R19 turns this from a sentence into a check for all three model callers.
- **No tax advice, tax filing, or state tax.** The catalog is federal-only, informational, and its
  "up to $X" figures are never summed (`analytics/tax_breaks.py:2228-2238`). A filing integration or
  a marginal-rate "you will save" promise is a different product with a different liability.
- **No automatic model filing.** Categorizer suggestions stay advisory; a person accepts them. A
  write path from the model into `merchant.default_category_id` is a different product.
- **No Plaid and no OFX/QFX adapter this cycle.** The README roadmap keeps them; they get cheaper
  once the import path is whole (R17 is the last piece).
- **No Celery/Redis/multi-worker.** Single-instance is documented and deliberate; the in-process
  rate limiter and the on-disk session store both depend on it.
- **No email/push alert delivery, no native mobile app.** The local digest and the PWA plus
  `verify:pwa` are the designs.
- **No envelope budgeting, rollover or "aspirational" budgets.** `budgets.py` documents the choice.
- **No FX conversion or multi-currency consolidation.** Adding rates imports a data dependency the
  app does not have. Add a caveat instead.
- **No write-capable LLM tools or autonomous agents.** The read-only gateway is the trust story.
- **No restore that merges into a live household.** R5 restores into an empty household only.
- **No encrypting the local (on-host) dumps.** They are protected by mode 0600 and full-disk
  encryption; only the offsite copy is encrypted, and only with `BACKUP_ENCRYPT_PASSPHRASE`
  (`docker/backup.sh:118-135`). Encrypting locally would make `make backup-verify` need the
  passphrase and make a lost passphrase cost the local copy too.
- **No turning off `BACKUP_ON_START`.** A dump on every boot is correct for a household app; R23
  records the trigger instead of removing it.
- **No backup retention beyond the 14-day local window**, and no remote pruning: offsite copies are
  never deleted by Pecunia (`docs/backup.md:84`).
- **No fetching the tax catalog at runtime.** It is vendored, pinned by a test at 386 items, and
  updated by hand; a nightly scrape would be an outbound dependency and a licence question.
- **No new proposals from operational noise.** Run 8 read the backup scripts end to end and found
  nothing worth a new ID; the two facts it produced are scoped into R23 and R20 rather than spending
  numbers on a fifteenth item.

## Open questions

1. **Will the tree ever land, and if not, what is the exit?** Eight runs of "commit first" have
   produced eight runs of no commit — and now 72 hours of no work at all while the ledger grows
   daily. If R20 is not feasible as one PR, the honest alternative is to declare the tree the branch
   (`feat/local-first`), push it, and let `main` stop pretending — either way,
   `backend/app/data/tax_breaks.md` and `product-roadmap.md` must be in git this week.
2. **Is a backup "verified" if it was listed but never restored?** R23 says no. That sets a weekly
   restore cost (scratch DB, a few minutes) and a policy: is a dump older than seven days since its
   last successful restore treated as a warning on the Overview page, or only in `/health`?
3. **Should a startup dump count as "the backup ran"?** R23 says it must be recorded but not
   counted as scheduled freshness. If the household only ever restarts the box, the timer might be
   dead and nobody would know — is `stale` the right word for that state, or does it need its own
   (`restart_only`)?
4. **Should rollback restore corrections, or refuse?** R22 prefers stating what it will not undo; an
   auto-revert could contradict a value the bank later confirmed. This is a product decision about
   what "rollback" means.
5. **One household per install, or a family server with several?** `ALLOW_OPEN_REGISTRATION=true` and
   `household_id` on every table imply multi-tenant, while the README's "single instance, no
   multi-household isolation" implies single. R6's refusal is safe either way, but the answer decides
   whether registration should exist at all.
6. **Is the LAN threat model "trusted devices" or "anything on the wifi"?** If a guest phone is in
   scope, R7/R8 should grow into a TLS requirement (Tailscale Serve or a documented reverse proxy),
   and R19's loopback/RFC1918 rule becomes the second half of a network story rather than the whole
   of it.
7. **Is `SECRET_KEY` meant to sign something?** Today it signs nothing; either wire it to the CSRF
   token (R8) or delete it from `config.py`, `.env.example` and the README in the same PR.
8. **Should the tax catalog be refreshed on a schedule the app knows about?** The matcher already
   caveats a year mismatch (`:2239-2243`) and the tab shows `catalog updated 2026-12-06`
   (`pages/advisor.tsx:735`), but nothing tells a household their catalog is two Januarys old. A
   staleness badge at, say, 180 days from the catalog's own `updated` field would close it without a
   scraper.
9. **Thirteen commits, or fewer?** R20 proposes thirteen because the areas are separable today, with
   the backup subsystem, the tax catalog and the docs as their own slices. If the split costs more
   than a day, collapse 4–8 into "feat(analytics)" but keep 9, 11 and 13 separate.

## Change log

| Date | Run | Change |
|------|-----|--------|
| 2026-12-07 | 1 | initial roadmap: 14 proposals, R1–R14 |
| 2026-12-08 | 2 | R1, R2, R3, R4 and R14 implemented in the uncommitted working tree (`services/import_sessions.py`, `services/imports.py`, `services/export.py` + `tests/test_export.py`, `.github/workflows/ci.yml`) — moved out of the active table, not yet on `main`; added R15 (LAN-only model endpoints), R16 (import-session file hygiene), R17 (PDF through the session boundary), R18 (toolbox from the registry); widened R11 to the advisor bundle and R10 to advisor reports; active 14 → 13 |
| 2026-12-09 | 3 | re-verified against the same `HEAD` (`7b4d5bc`): the tree grew 103 → 117 entries, all still uncommitted and `main` still serves the unscoped `export.py:37-41`; Run 1's R1–R4/R14 remain implemented-in-tree only, so nothing moved to shipped. Added R19 (categorizer: LAN check, audit row, fenced/truncated merchant prompt) after finding a second model path in `services/category_suggestions.py` that bypasses the gateway; active 13 → 14. No proposals dropped |
| 2026-12-10 | 4 | `HEAD` still `7b4d5bc` (15 commits, 2026-08-15 → 2026-12-01); tree 117 → 126 (90 modified, 36 untracked), newest edit 2026-12-09 14:38 — work continued after Run 3 and stopped; nothing committed, so still zero shipped. Dec-9 work was snapshot provenance (`analytics/networth.py:132` history from dated snapshots, `services/snapshots.py:126` backfill, `api/accounts.py:274` route) — advances nothing, adds R21 (one clock for "today": 12 non-test `date.today()` sites vs 43 `today_utc()`, `TZ=America/New_York` in a UTC container). Added R20 (commit the tree in nine slices) as the top item after four runs without a commit; refined R13 to exclude `source="derived"` snapshots or reconciliation certifies itself; corrected R8's CSRF count to 68 (was 83) and R7/R16/R17/R19 line numbers; active 14 → 14 (R16 merged into R17, R18 merged into R10, +R20 +R21) |
| 2026-12-11 | 5 | **Fifth consecutive run with zero commits**: `HEAD` still `7b4d5bc` (15 commits, 2026-08-15 → 2026-12-01); tree 126 → 133 (92 modified, 41 untracked), with 12 entries written on 2026-12-10 (06:02–06:10 and 15:47) so work is active, not abandoned. Dec-10 morning built the backup/restore subsystem — `docker/backup.sh` (`.partial` + `pg_restore --list` + checksum + atomic rename), `docker/backup.Dockerfile`, `docker/backup-fingerprint.sql`, `backup` compose service, `scripts/{restore,verify-backup,backup-config,backup-offsite}.sh`, `docs/backup.md` — all untracked; afternoon edited `pages/overview.tsx` (44+/67−) to lift the missing-property caveat. Also found in the tree: PDF import now enforces `HARD_ROW_LIMIT` and returns `session_token` (`api/imports.py:109-134`), so R17's PDF half is done but uncommitted. Accordingly R5 → "partly in tree" and re-scoped to the JSON export restore endpoint plus a `backup_age_hours` freshness field; R17 → "half in tree", size M → S; R20 nine → ten slices (backup added); R21 counts refreshed to 13 non-seed `date.today()` vs 53 `today_utc()`. Shipped 0, dropped 0, added 0; active 14 → 14 |
| 2026-12-12 | 6 | **Sixth consecutive run with zero commits**: `HEAD` still `7b4d5bc` (2026-12-01 07:54 -0500); tree 133 → 136 (93 modified, 43 untracked; tracked diff 5,772+/830−), newest edit 2026-12-11 07:56. Dec-11 added a **second subsystem**: `analytics/tax_breaks.py` (2,290 lines) + `backend/app/data/tax_breaks.md` (386 items, CC BY 4.0, 105 KB) + `api/advisor.py:118-190` + `models/planning.py:169` + migration `b7e4c9d1a2f3` + a Tax tab in `pages/advisor.tsx` + a 20th tool (`llm/tools.py:268`); also `services/card_payments.py` (416 lines) making card payments transfers with an `uncovered_card_payments` data-quality block, and `services/fund_labels.py`. Found `backend/app/data/` — both runtime source files (`tax_breaks.md`, `market_history.json`) are untracked and unprotected, and the batch UI hides the new `rows_updated`/`rows_probable` counters (migration `a8d3e1f7c2b6`) while rollback cannot revert them. Added **R22** (import batch honesty); **R11 merged into R19** (fencing + argument bounds now one prompt-hygiene PR); R20 ten → twelve slices and now requires the tax README section and `git ls-files backend/app/data`; R10 tool count refreshed 19 → 20 (README still says 14); R6 sharpened with `.env.example:9,37,63`; R21 `today_utc()` count 53 → 46, `date.today()` still 13; R12 extended to the tax plan's float total. Shipped 0, dropped 0, added R22; active 14 → 14 |
| 2026-12-13 | 7 | **Seventh consecutive run with zero commits, but the first with a flat tree**: `HEAD` still `7b4d5bc` (15 commits, 2026-08-15 → 2026-12-01); tree **136 → 136** (93 modified, 43 untracked; 5,772+/830−) and no source file touched since `analytics/tax_breaks.py` at 2026-12-11 08:15 — ~46 h static, where runs 3–6 each added a subsystem. The only new bytes are operational: `backups/` now holds 17 files / 3.9 MB, dumps `pecunia-2026-12-10T110830Z` … `2026-12-13T031503Z` plus `.sha256` siblings, and `backups/status.json` (`last_success 2026-12-13T03:15:03Z`, 546,409 bytes, sha256) — so the nightly `backup` service and 14-day `prune()` are firing. But the dumps are `-rw-r--r--` plaintext, `scripts/verify-backup.sh` writes no record (`grep -n "status.json\|verified"` empty), `docker-compose.yml:63` only checks `status.json`'s mtime < 48 h, and `api/health.py` has no backup field: a corrupted dump reports green for two days. Added **R23** (backup status must record a restore); re-scoped **R5** to the JSON export restore endpoint (its freshness half moved to R23); extended **R17** to the dump files and `BACKUP_DIR` modes; **R15 folded into R19** so the unvalidated `base_url` and the unaudited categorizer are one boundary PR. Refreshed counts: 20 tools in registry and definitions (README still "14"), CSRF 72 calls / 16 files (unchanged), 13 `date.today()` vs **38** non-test `today_utc()` sites, `README.md` mentions "tax" once (`:291`, "pre-tax") so the tax tab is still undocumented. Shipped 0, dropped 0, added R23; active 14 → 14 |
| 2026-12-14 | 8 | **Eighth consecutive run with zero commits; tree flat for the second run running**: `HEAD` still `7b4d5bc` (15 commits, 2026-08-15 → 2026-12-01); tree **136 → 136** (93 modified, 43 untracked; 5,772+/830−), newest source edit still `analytics/tax_breaks.py` 2026-12-11 08:15 — **~72 h** with no code movement, and `product-roadmap.md` itself is untracked (`?? product-roadmap.md`). Only movement is operational and it is now evidence of use: `backups/` 17 → **19 files / 4.5 MB**, dumps `2026-12-10T110830Z` … **`2026-12-14T033715Z`** (566,236 bytes, sha256 `133b740a…c873`), `status.json` advanced to `last_success 2026-12-14T03:37:15Z`; dump sizes 478,587 → 496,352 → 524,569 → 546,409 → 566,236 = **+18 % in four days**, i.e. a live ledger. Reading the scripts end to end found the run's one new fact: `BACKUP_ON_START=true` (`docker/backup.sh:30`, `:197-200`) makes every container restart write a full dump with an identical `status.json`, and the filenames show it (three dumps inside 75 s on Dec-10 at `110830Z/110929Z/110943Z`; three on Dec-12), so freshness cannot distinguish a working timer from a restart. Extended **R23** with a `trigger` field (`scheduled|startup|manual`) and `last_scheduled_hours`, so green means a scheduled dump plus a restore, not any dump; extended **R20** to thirteen slices with `docs/` and this roadmap as slice 13, plus `git ls-files product-roadmap.md` in its acceptance; verified the tax tab *does* render its CC BY attribution (`pages/advisor.tsx:951`, `tax_breaks.py:125-126`), so no attribution proposal was added. Recounted: 20 tools in `TOOL_REGISTRY` (`:280`) and 20 in `TOOL_DEFINITIONS` (`:330`) vs README "14" (`:58`, `:487`), CSRF 72 calls / 16 files, 13 `date.today()` vs 38 `today_utc()`, `README.md` "tax" once (`:291`). Shipped 0, dropped 0, added 0; active 14 → 14 |
