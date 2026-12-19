# Pecunia — self-hosted household financial intelligence

Pecunia is a private, local-first application for understanding household finances:

1. **Visual dashboards** — expenses (with Sankey flow diagrams), net worth, cash, investments,
   savings rate, allocation drift.
2. **Intelligent analysis** — a local LLM (Ollama) that *explains* precomputed data through a
   restricted, read-only tool gateway. The LLM never computes financial numbers itself.

It is an **educational planning tool**. There is no trading, money movement, bill pay,
transfers, or automatic investment recommendations, and no personalized security-level advice.
Every number is deterministic, transparent, and displayed alongside its methodology.

> **LAN/VPN only.** Do not expose this service to the public internet. Use it on your home
> network or behind a private VPN such as Tailscale.

---

## Architecture at a glance

```
┌──────────────┐   HTTP    ┌───────────────────────────────────────────────┐
│  React SPA    │ ────────► │ FastAPI backend                              │
│  (nginx)      │           │  ┌────────────┐  ┌────────────────────────┐  │
└──────────────┘           │  │ Analytics  │◄─┤ LLM tool gateway       │  │
                           │  │ (SQL/      │  │ (read-only, audited)   │  │
                           │  │  Python,   │  └───────────┬────────────┘  │
                           │  │  deterministic)          │                │
                           │  └─────┬──────┘             │                │
                           │        │                    ▼                │
                           │  ┌─────▼────────────────────────────┐        │
                           │  │ PostgreSQL 16 (canonical data)   │        │
                           │  └─────▲────────────────────────────┘        │
                           │        │                                     │
                           │  ┌─────┴──────┐   ┌─────────────┐            │
                           │  │ CSV import │   │ Future      │            │
                           │  │ (idempotent│   │ connectors  │            │
                           │  │ dedupe)    │   │ (Plaid, …)  │            │
                           │  └────────────┘   └─────────────┘            │
                           └───────────────────────┬──────────────────────┘
                                                   │ /api/chat (tool calls)
                                          ┌────────▼────────┐
                                          │ Ollama (local)  │
                                          └─────────────────┘
```

- **Ingestion layer** (`backend/app/imports`, `backend/app/services/imports.py`) — CSV is fully
  implemented (SimpleFIN verified against the real bridge); Plaid/OFX/QFX have provider interfaces
  and mock fixtures ready.
  Raw import rows are retained for audit. Duplicates are detected by external transaction ID,
  then by a stable SHA-256 hash of (account, date, amount, payee, description). Imports are idempotent.
- **Canonical data layer** (`backend/app/models`) — PostgreSQL is the source of truth. The LLM never
  writes to it, and never calculates balances, performance, or time series.
- **Analytics layer** (`backend/app/analytics`) — all deterministic calculations. Every result
  returns `inputs`, `date_range`, `included_accounts`, `excluded_accounts`, `metrics`, `caveats`,
  and `methodology`.
- **LLM analysis layer** (`backend/app/llm`) — Ollama-compatible client with a bounded tool-calling
  loop. 14 read-only tools wrap the analytics layer. Every tool call is audit-logged in
  `llm_tool_audit_log`. No database credentials, shell, arbitrary HTTP, or arbitrary SQL is exposed.

Full details: [`docs/architecture.md`](docs/architecture.md).

## Prerequisites

- A machine running Docker + Docker Compose (tested on Ubuntu 24.04; also runs on macOS for dev)
- Optional but recommended: an Ollama instance with at least one model pulled
- 2 GB+ RAM for the stack; more if you run a larger local model

## Quick start

```bash
git clone <your-repo-url> pecunia
cd pecunia
cp .env.example .env

# 1. Set SECRET_KEY and ENCRYPTION_KEY
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# paste both into .env (pip install cryptography first, or use `docker run --rm python:3.12-slim sh -c "pip install -q cryptography && python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""`)

# 2. Change POSTGRES_PASSWORD and DEMO_USER_PASSWORD

# 3. Start the stack (database + backend + frontend)
docker compose up -d
```

**Ports already in use?** Every published port is a variable, so you never edit a
file to move one — set it in `.env` and restart:

| Variable | Default | Typical conflict |
| --- | --- | --- |
| `POSTGRES_PORT` | `5432` | a local Postgres, or another project's database |
| `BACKEND_PORT` | `8000` | another dev server |
| `FRONTEND_PORT` | `8080` | dashboards/containers that default to 8080 |
| `OLLAMA_PORT` | `11434` | a local Ollama install |

```bash
printf 'POSTGRES_PORT=5433\nBACKEND_PORT=8010\nFRONTEND_PORT=8090\n' >> .env
docker compose up -d
```

The containers always talk to each other on their internal ports (db 5432, api 8000,
web 80); these variables only move the host-side binding. A copy with the common
overrides lives in `.env.dev`, and `docker compose ps` shows what actually got bound.

The stack runs migrations and seeds a **demo household** automatically on first start.
Open **http://<server-ip>:8080** and sign in with the demo user from `.env`
(default: `demo@pecunia.home` / `pecunia-demo-password`).

The demo dataset includes: checking, savings, a credit card, and a brokerage account; 14+ months of
categorized expenses, biweekly income, internal transfers, recurring subscriptions, investment
holdings with monthly snapshots, goals, and allocation targets. It is deterministic and clearly
labeled as demo data. Reset it anytime with `make seed` (drops the database contents).

### Creating your own household

**First-time setup** on the login page lets anyone on your network register and create their own
household (you become its owner). This is enabled by default because Pecunia is LAN/VPN-only;
set `ALLOW_OPEN_REGISTRATION=false` in `.env` to restrict registration to invited members only.

## Choosing the model that answers (Settings → AI model)

The analyst runs on **your** model server. Start it, then point Pecunia at it — no rebuild, no
`.env` edit:

| Server | What to start | Base URL to paste |
| --- | --- | --- |
| **Ollama** | `ollama serve`, then `ollama pull qwen2.5:7b` | `http://localhost:11434` |
| **LM Studio** | Developer → Start Server | `http://localhost:1234/v1` |
| **llama.cpp** | `llama-server -m model.gguf --port 8080` | `http://localhost:8080/v1` |
| **vLLM / LocalAI / Jan** | their normal serve command | `http://localhost:8000/v1` |
| **Unsloth** | export a GGUF (or serve the fine-tune) and load it in any of the above | as above |

Settings → **AI model** → pick the provider, paste the base URL, press **Find models** and choose
from the list the server actually reports, then **Test before saving** to see a real reply and its
latency in milliseconds. **Save and use this model** makes it the active one immediately.

- **Two providers.** *OpenAI-compatible* covers LM Studio, llama.cpp, vLLM, LocalAI, Jan and
  anything else speaking `/v1/chat/completions`; *Ollama (native API)* uses Ollama's own `/api/chat`,
  which supports tool calling for more models than its OpenAI shim. URLs are normalized for you
  (`/v1` is added once, or stripped for native Ollama), because every server prints a different
  base URL.
- **One active model per installation.** The model server is a process on your host, so it is
  shared by every household member; only an owner can switch it, and the assistant page always shows
  which model is answering.
- **Nothing leaves your network.** No cloud LLM is ever called, and the base URL is whatever you
  type — a `localhost` port, a spare Mac on the LAN, or a box under the desk.
- **Fallback.** With no saved endpoint the env defaults (`OLLAMA_URL`, `OLLAMA_MODEL`) still apply,
  so an existing install keeps working unchanged. `LLM_MOCK_MODE=true` replaces the model with
  canned answers for demos and tests, and the settings page says so instead of pretending.

### Running Ollama inside the compose network

```bash
docker compose --profile ollama up -d
docker exec -it pecunia-ollama-1 ollama pull qwen2.5:7b
```

Then point the settings page (or `OLLAMA_URL=http://host.docker.internal:11434` for a host install)
at it. If the server is unreachable the app degrades gracefully: deterministic dashboards keep
working, and the chat says what to fix.

## CSV and statement-PDF import

**Import → Import** in the UI walks through: upload → column mapping → preview → commit.

- Supports one **signed amount** column or separate **debit/credit** columns
- Date-format selection, amount-sign inversion, debit-negative toggle
- Maps date, authorized date, description, merchant/payee, amount/debit/credit, category,
  external transaction ID, and currency columns
- Preview flags **new / duplicate / error** rows before anything is written
- Imports are **idempotent** — re-importing the same file creates zero duplicates
- Column mappings can be **saved per institution/account** and reused
- Download the example CSV from the import page or `/api/imports/example.csv`
- Every import batch is retained for audit and can be **rolled back** (removes its transactions)

Some issuers (Chase credit cards among them) only offer monthly **statement PDFs**. Upload one
and the same wizard applies:

- The activity table is read from the PDF's text layer (scanned statements are rejected with an
  explanation rather than importing nothing)
- Section headings decide meaning: *Payments and Other Credits* becomes money onto the card,
  *Purchases* / *Balance Transfers* / *Cash Advances* / *Fees* / *Interest* become charges
- `MM/DD` rows get their year from the statement period, so a merged multi-month PDF works
- Each section's printed total (`Total purchases`, `Total payments and credits`, …) is compared
  with the parsed rows and any mismatch is flagged before you commit
- The result is a three-column table, so preview, dedupe, idempotency and rollback behave exactly
  as they do for CSVs

## Budgets: ceilings, not aspirations

Set a monthly ceiling per category, or one for all spending. The Spending page shows what you
have actually spent against each budget, the pace the elapsed days imply, and (while the month
is open) the run-rate projection. Budgets do not roll over, and the number shown for an open
month is spending to date — the projection is always labeled as a projection.

## Goals: progress measured, not assumed

Link a goal to the account that holds its money and Pecunia reports real progress: the
account's recorded balance, what is still needed per month to hit the target date, what you
have actually been saving into that account lately, and a projected completion date. A goal
without a linked account says so rather than inventing a number.

## Categorization: rules, merchants, splits

**Settings → Rules** manages how payees become categories, and **Transactions** is where the
result is reviewed.

- **Rules** match the payee and the imported description (case- and punctuation-insensitive).
  Lower priority numbers win; a new rule previews how many uncategorized rows it would catch
  before you save it.
- **Merchants** carry a default category that always beats a text rule. Merchant rows are
  created by imports (falling back to the description when a file has no payee column), and
  the merchant table shows each merchant's transaction count so the noisy ones are obvious.
- **Applying rules** is explicit: *Preview changes* runs a dry run, *Apply to uncategorized*
  only touches rows with no category, and *Re-apply, overwriting imported guesses* also
  replaces import guesses and earlier rule output. A category you set by hand
  (`category_source='user'`) is never overwritten, and every run reports
  matched/evaluated counts plus a per-rule breakdown.
- **Bulk categorize** in the ledger: tick rows, choose a category, apply. *Uncategorized only*
  is a one-click filter.
- **Splits** divide one transaction across several categories (e.g. a supermarket run that is
  part groceries, part household). Splits must sum to the transaction amount; spending
  analytics use the split categories, and the ledger flags split rows with a `Split` badge.
- A new household starts with a starter category set, so imports and rules have somewhere to
  land from the first login.

## Investments: contributions vs. growth

A balance going up tells you nothing about whether you made money. The Investments page
separates the two:

- **Net contributions** — money that moved in from outside the portfolio, read from recorded
  `contribution`/`withdrawal` rows or, when those do not exist, from transactions categorized
  as transfers (never both, so it cannot double count).
- **Time-weighted return** — chained between balance snapshots, so deposit timing does not
  change it. This is the number to compare against an index.
- **Money-weighted return** — the XIRR of the dated flows, which does reflect when you added
  money.
- **Cost basis and realized gains** — average cost replayed from the first recorded
  transaction, so a long-held position keeps its basis when you narrow the date range.
  Holdings with no recorded purchase show no basis and no unrealized figure rather than a
  fake profit.

Asset allocation counts holdings once: an account balance contributes only the cash its
holdings do not already explain.

## Recurring expenses: confirm before they count

**Cash planning → Recurring expenses** turns detected patterns into rules.

- Detection needs three charges in different months that agree within 10%, then suggests a
  cadence from the median gap between them. Detection only *proposes*: nothing is written and
  nothing enters the projection.
- **Track** opens a prefilled form (amount, cadence, day of month) and creates the rule on
  confirm. The rule links the historical charges, so the daily job keeps *next due* current.
- **Ignore** records "not recurring" and the grouping stops coming back; you can restore it
  later under *Paused and ignored*. Pausing a tracked rule hides it from the projection
  without forgetting it.
- Only confirmed, active rules with an expected amount reach the month-end projection, so the
  forecast never invents a subscription you did not accept.

## AI advisor: spending to free up, and how to split the rest

**Plan → AI advisor** answers two questions with the same pipeline: deterministic analytics
compute every number, and the local model only writes the prose.

1. **Spending review.** Over the last 12 complete months it finds recurring charges that are
   discretionary, subscriptions that overlap in one category, categories growing year over
   year, fee-like transactions, and high purchase frequency. Each row states the evidence
   (period totals, charge count, last date) and a scenario, never an instruction. The
   **conservative** total counts one action per category; the **upper bound** counts every
   row separately, so the two numbers cannot silently double count.
2. **Allocation plan.** A short profile (year of birth, retirement age, risk tolerance,
   dependents, optional income/essential-spend overrides) sets a volatility budget. The plan
   then (a) sizes checking to one month of essential bills and savings to your emergency
   months, (b) picks the highest real return at or below that volatility from a 1928–2025
   annual series, (c) funds the emergency gap, then dated goals by deadline, then investing,
   and (d) projects the result in today's dollars with a 5-year block bootstrap next to an
   all-cash comparison.

- **Where the history comes from.** `backend/app/data/market_history.json` is a committed
  snapshot of Aswath Damodaran's annual S&P 500, small-cap, T-bill, 10-year Treasury and Baa
  corporate returns plus CPI (1928–2025). `backend/scripts/refresh_market_history.py`
  regenerates it from the published workbook; nothing is downloaded at runtime. Real estate
  and gold are shown in the history but **excluded from the optimizer** because those source
  series are price-only (no rent or cash flow), which would manufacture a low-risk "free
  lunch".
- **What it will not do.** It does not name funds, tickers, or brokers, does not place trades,
  and does not predict returns. The target is by account type (checking, high-yield savings,
  a taxable S&P 500 index, retirement), not a stock/bond mix. The historical US-only, pre-tax
  stock/bond model still feeds the projection range, and the output says so. Every report is
  stored (`analysis_report.report_type = "advisor"`) with the exact bundle that produced it.

## Alerts: what crossed a threshold

**Overview → Needs attention** answers "what should I look at?" without opening five pages.
Every entry is a rule over numbers the app already computes, and every entry prints the number
that tripped it:

- **Budgets** — a category over its ceiling (high), or spending ahead of the elapsed-day pace
  while the month is still open (medium).
- **Cash** — projected month-end cash below zero, and confirmed recurring bills due within
  three or seven days.
- **Goals** — a goal past its target date without being reached, or one whose required monthly
  saving is above what is actually going in.
- **Data and quality** — a household with no transactions at all, an import that has not run in
  two weeks, an unusually large charge against that merchant's own baseline, and two identical
  charges within three days.

Alerts are ranked by severity, link to the page that explains them, and are recomputed on
demand by `GET /api/alerts` (also logged daily by the scheduler). There is no email or push
delivery — the digest is local, like the rest of the app.

## SimpleFIN connector (optional, read-only)

[SimpleFIN](https://www.simplefin.org) is a read-only bridge to banks and credit cards.

1. Create a **setup token** at the SimpleFIN bridge. It is a long **base64** string and it is
   single-use.
2. In Pecunia: **Settings → Connectors** → add an institution (any name, e.g. "Example
   Community Bank") → paste the setup token → **Save & connect**. The server claims it right
   away: the base64 blob decodes to a one-time claim URL, and POSTing to that URL (with the
   base64 token as the basic-auth username) returns an **access URL** carrying its own
   credentials. That access URL — not the token — is encrypted at rest with `ENCRYPTION_KEY` and
   never returned by the API. A spent token comes back as a 400 carrying the bridge's own reason
   ("Forbidden (was it already claimed?)").
   Already claimed it in another app? Paste that **access URL** instead (it contains
   `user:pass@`) and it is stored as-is.
3. Click **Sync now**. The sync is read-only: it pulls transactions and balances only, and it
   **creates accounts automatically** from the connector — no manual account entry. Account
   types are inferred from the account names (e.g. "Rewards Credit Card" → credit card); you
   can correct a wrong guess via `PATCH /api/accounts/<id>`.
   If the bridge has no bank connected to that token yet, the sync says exactly that instead of
   failing with a bare HTTP error: connect an account at the bridge, then sync again.
4. Configured institutions sync automatically every hour (background job).
5. Removing credentials keeps the imported accounts and transactions; it only stops future syncs.

Balance signs are normalized to Pecunia's convention (liabilities negative).
Duplicate transactions are detected via the provider transaction ID and skipped — re-syncing
is always safe, and it never creates duplicate accounts. Syncs are recorded as import batches
and can be rolled back like any import.

## Development (no Docker)

Backend:

```bash
cd backend
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
# point at a Postgres (the compose db works):
export DATABASE_URL=postgresql+psycopg2://pecunia:change_me_dev_only@localhost:5432/pecunia
.venv/bin/alembic upgrade head && .venv/bin/python -m app.seed
.venv/bin/uvicorn app.main:app --reload --port 8000
```

Frontend:

```bash
cd frontend
npm install
npm run dev   # http://localhost:5173, proxies /api to :8000
```

If 5173 or 8000 is taken, both are environment variables rather than edits:

```bash
VITE_PORT=5174 VITE_API_TARGET=http://localhost:8010 npm run dev   # http://localhost:5174
```

Running the backend on another port is the same one-flag change:
`.venv/bin/uvicorn app.main:app --reload --port 8010`.

Tests:

```bash
make test-backend      # pytest — needs a Postgres (DATABASE_URL or the compose db)
make test-frontend     # vitest
make lint              # ruff + eslint
```

## Install it, then use it offline

Pecunia ships as a real PWA: install it from the browser and it opens standalone (no URL bar),
keeps the shell and your last-read figures on the device, and survives a dropped connection.

**Install:** open Pecunia over HTTPS (or `localhost`) → Chrome/Edge: install button in the
address bar, or Settings → **App** → *Install*; iOS Safari: Share → *Add to Home Screen*;
Android: "Add to Home screen" from the ⋮ menu. Pecunia also shows its own install card after
~20 seconds of use, and remembers a dismissal for 30 days.

**Offline policy** (`frontend/public/sw.js`, no Workbox):

| Request | Behaviour offline |
|---|---|
| App shell, `index.html`, JS/CSS, icons | Precache from the build, cache-first |
| Any in-app route (`/transactions`, `/investments`, …) | Cached shell; the route boots and rehydrates |
| `GET /api/...` (dashboard, budgets, analytics, alerts, …) | Last successful response is replayed, marked `X-Pecunia-Offline: 1` |
| Writes (`POST`/`PATCH`/`DELETE`) | Fail fast — nothing is queued, so figures never claim to be saved |
| Export/import/LLM/auth endpoints | Never cached |
| Anything never visited while online | The offline page, not a blank screen |

A banner and the App tab tell you when you are reading stored figures; coming back online
refreshes every query. Pulling down from the top of any page on a phone does the same on demand —
it invalidates the mounted queries and asks the worker for a new build, without reloading the app
(so scroll position, filters and an open drawer survive). It never arms while the page is scrolled,
inside a chart you are dragging, or on a desktop pointer. Only non-sensitive, already-rendered JSON is stored client-side, and both
the Auth sign-out and the "Clear offline data" button in Settings → App purge it (useful on a
shared laptop).

**Verify the whole thing for real** (headless Chrome over CDP, ~15 s, no extra dependencies):

```bash
cd frontend && npm run verify:pwa
```

It builds, serves the built app, then asserts: service worker activates and controls the page,
the shell is precached, Chrome reports the app installable with a valid manifest, a route you
never opened still boots offline, cached figures survive a hard network cut, an uncached API call
fails instead of inventing data, the banner clears on reconnect, a touch drag arms pull-to-refresh
and a release refetches (and a scrolled page or a desktop pointer does not), and the layout has no
horizontal overflow at 360/390/430/720 px on the dashboard or at 390 px on every other page. It also regenerates `public/screenshots/*.png` for the manifest's
install dialog — re-run it after UI changes so the store-style screenshots stay current.

Notes: service workers need a secure context — `localhost` counts, a LAN IP over plain HTTP does
not. `docker/nginx.conf` serves `/sw.js` with `Cache-Control: no-cache` and
`Service-Worker-Allowed: /`, and `.webmanifest` with `application/manifest+json`, which the
installability check depends on. New builds rename the shell cache, so an open tab is prompted to
reload instead of running half-old code.

## Production-oriented deployment notes

- The only port you need on the LAN/VPN is **8080** (nginx). The backend (8000) and Postgres
  (5432) are bound to `127.0.0.1` on the host by default.
- Set `ENV=production` and generate real `SECRET_KEY` / `ENCRYPTION_KEY` values.
- Cookies are `HttpOnly` + `SameSite=Lax`; `Secure` is set when `COOKIE_SECURE=true`. If you
  terminate TLS yourself (e.g., Tailscale Serve or a reverse proxy), set `COOKIE_SECURE=true`.
- **CSRF**: state-changing requests must echo the `pecunia_csrf` cookie in the
  `X-CSRF-Token` header. The bundled frontend does this automatically.
- Login attempts are rate-limited (5 failures / 15 min per username+IP).
- Connector tokens (SimpleFIN today; Plaid later) are encrypted at rest with `ENCRYPTION_KEY` (Fernet).
- **Keep `ENCRYPTION_KEY` stable.** It is the only thing that can open those credentials, so
  changing it (even regenerating it on `docker compose up`) makes every saved token unreadable —
  the app then reports "could not be decrypted" and the fix is to paste each credential again.
  Back the key up somewhere safe, the same way you back up the database. Startup now checks this:
  if a stored credential cannot be opened, the log says `encryption_key_mismatch` and names the
  institution, and Settings → Connectors marks it "cannot be read — needs re-entering".
- Structured JSON logs are written to stdout (`docker compose logs backend`). Account numbers,
  tokens, transaction descriptions, and prompts are redacted by the logging layer.
- Keep `SEED_DEMO=true` only for first boot; it is a no-op once any household exists.

## Backup & restore

**Application export (UI):** Settings → Backup downloads the normalized data as JSON, or as a
passphrase-encrypted `.pecunia-enc` blob (PBKDF2 + Fernet). Connector secrets are exported as
opaque encrypted blobs, never in plaintext.

**Automated database backups.** A dedicated `backup` container takes a verified `pg_dump` every
night at `BACKUP_AT` (UTC, default 03:15) and writes it to `./backups/` on the host, so dumps
survive `docker compose down -v` and a wiped volume. Each dump is verified with
`pg_restore --list`, checksummed, and kept for `BACKUP_KEEP_DAYS` days (default 14).

```bash
make backup           # dump now
make backup-status    # last successful dump
make backup-verify    # restore the newest dump 3 ways (fresh / wiped / over existing)
make restore FILE=backups/pecunia-<date>.dump
```

`make backup-verify` never touches the live database: it restores into a scratch database,
destroys it, restores again, and compares a canonical fingerprint of every table. Run it after
any upgrade and whenever you want proof that the dumps are not decorative.

The database alone is not a complete backup: `ENCRYPTION_KEY` (connector credentials) and
`SECRET_KEY` (sessions) live in `.env`, not in Postgres. Back them up encrypted with
`make backup-config` and keep the passphrase in a password manager.

Full design, offsite copies, and the disaster-recovery runbook: **[docs/backup.md](docs/backup.md)**.

## Security model & limitations

- Local-first: no cloud services, no telemetry, no third-party analytics.
- Argon2id password hashing; sessions stored as SHA-256 hashes of opaque tokens.
- Roles: **owner** (full access), **member** (edit), **viewer** (read-only).
- Registration: open by default (`ALLOW_OPEN_REGISTRATION`) so household members can create their
  own accounts on your LAN/VPN; disable it to keep membership invite-only.
- The LLM is restricted to 14 read-only tools and cannot touch the database, shell, or network.
- Account numbers are masked in the UI ("Checking •••1234"); full numbers are never stored
  (only the last 4 digits).
- Limitations: single instance (in-memory rate limiter and APScheduler); no multi-household
  isolation beyond the data model; no TLS termination included — put it behind your VPN or a
  reverse proxy with TLS.

## Roadmap (where provider integrations go)

Provider adapters implement `ProviderProtocol` in `backend/app/imports/` and register in
`PROVIDER_REGISTRY`. Implemented: CSV and **SimpleFIN** (read-only, token encrypted at rest,
hourly sync). Planned: Plaid → OFX/QFX → broker CSV presets. Real connectors stay
**disabled by default** until credentials are explicitly configured; a sync job interface
(`backend/app/jobs/`) is already isolated so APScheduler can be replaced with Celery/Redis
without touching job logic. See [`docs/architecture.md`](docs/architecture.md) for the exact
extension points.

## API docs

FastAPI OpenAPI docs are served at **http://<server-ip>:8080/docs** (proxied to the backend).
