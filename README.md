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
  implemented; Plaid/SimpleFIN/OFX/QFX have provider interfaces and mock fixtures ready.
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

## Connecting a local Ollama instance

Two options:

**Option A — run Ollama in the compose network (recommended):**

```bash
docker compose --profile ollama up -d
docker exec -it pecunia-ollama-1 ollama pull llama3.1   # or qwen2.5, mistral, …
```

**Option B — Ollama on the host machine:** set `OLLAMA_URL=http://host.docker.internal:11434` in `.env`.

Then set `OLLAMA_MODEL` in `.env` to the model you pulled. The assistant appears on the
**AI Assistant** page; the Overview page can generate an AI "financial brief". If Ollama is
unreachable, the app degrades gracefully: deterministic dashboards keep working and the chat
explains what to fix.

No financial data is ever sent to a cloud LLM — the Ollama endpoint is your local instance.

## CSV import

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

## SimpleFIN connector (optional, read-only)

[SimpleFIN](https://www.simplefin.org) is a read-only bridge to banks and credit cards.

1. Create a **setup token** at the SimpleFIN bridge.
2. In Pecunia: **Settings → Connectors** → add the institution → paste the setup token → Save.
   The token is encrypted at rest with `ENCRYPTION_KEY` and never returned by the API.
3. Click **Sync now**. The sync is read-only: it pulls transactions and balances only.
4. If a source account is not yet linked, the sync result lists it — choose the matching
   internal account and click **Link** (this sets the account's `source_account_id`).
5. Configured institutions sync automatically every hour (background job).

Balance signs are normalized to Pecunia's convention (liabilities negative).
Duplicate transactions are detected via the provider transaction ID and skipped — re-syncing
is always safe. Syncs are recorded as import batches and can be rolled back like any import.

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

Tests:

```bash
make test-backend      # pytest — needs a Postgres (DATABASE_URL or the compose db)
make test-frontend     # vitest
make lint              # ruff + eslint
```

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
- Structured JSON logs are written to stdout (`docker compose logs backend`). Account numbers,
  tokens, transaction descriptions, and prompts are redacted by the logging layer.
- Keep `SEED_DEMO=true` only for first boot; it is a no-op once any household exists.

## Backup & restore

**Application export (UI):** Settings → Backup downloads the normalized data as JSON, or as a
passphrase-encrypted `.pecunia-enc` blob (PBKDF2 + Fernet). Connector secrets are exported as
opaque encrypted blobs, never in plaintext.

**Database dump:**

```bash
make backup            # → backups/pecunia-<date>.sql.gz
# restore:
gunzip -c backups/pecunia-<file>.sql.gz | docker exec -i pecunia-db-1 psql -U pecunia pecunia
```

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
