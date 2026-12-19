# Pecunia architecture

Component boundaries, data-flow rules, and future connector integration points.

## Layer model

```
Ingestion ──► Canonical data ──► Deterministic analytics ──► LLM explanation
  (imports)      (PostgreSQL)        (read-only API)          (tool gateway)
```

The hard rule that keeps the system trustworthy: **the LLM never computes a financial number.**
It reads precomputed, deterministic results through a restricted tool API and produces a cited
narrative. Deterministic results always travel with their inputs, date range, account coverage,
caveats, and methodology.

## 1. Ingestion / import layer

**Files:** `app/imports/` (parsers + provider interfaces), `app/services/imports.py`
(canonical write path), `app/api/imports.py` (wizard endpoints).

- CSV is fully implemented: charset-tolerant decode, delimiter sniffing, heuristic column
  mapping, signed-amount or debit/credit parsing, date-format selection, preview with
  validation, idempotent commit.
- **Deduplication** (`services.imports.find_existing_transaction`):
  1. `source_transaction_id` (provider transaction ID) scoped to the account, else
  2. stable `dedupe_hash` = SHA-256(account | date | amount(2dp) | normalized payee | normalized description).
- **Auditability:** every import creates an `import_batch` + one `import_record` per raw row
  (status: imported/duplicate/error/skipped, plus the raw JSON). Batches can be rolled back,
  which deletes only the transactions they created.
- **Idempotency:** re-importing the same file yields 100% duplicates and inserts nothing.
- **Reusable mappings** (`import_mapping`) are saved per institution/account.
- Auto-categorization: merchant default category → `categorization_rule` pattern matches
  (priority-ordered). Provenance is recorded on each transaction (`category_source`:
  none/import/system/user).
- **One matcher, three callers.** `services.rules.resolve_category` is the single
  implementation used by CSV commit, connector sync, and the bulk re-apply endpoint, so an
  import and a manual "apply rules now" can never disagree. Rules match on the normalized
  payee *and* `original_description` (bank CSVs often carry only the latter); an empty
  pattern is rejected, duplicates return 409.
- **Merchants come from imports.** When a row has no payee, the description is used to
  resolve/create the merchant, so merchant defaults are reachable for CSV households. Rules
  and merchants are managed at `/api/rules` and `/api/merchants/manage`; `POST /api/rules/apply`
  recategorizes existing rows (`dry_run` reports what would change, `overwrite` also replaces
  import guesses, `category_source='user'` is never touched).
- **Splits:** `transaction_split` rows divide one transaction across categories
  (`PUT /api/transactions/{id}/splits`, amounts must sum to the parent amount and keep its
  sign). Analytics use the split categories via `services/analytics`'s `_effective_splits`;
  `TransactionOut.split_count` lets the ledger flag split rows. A new household is created
  with a starter category set (`services.categories.ensure_default_categories`) so spending,
  imports and rules have somewhere to land.

### Future connectors

Providers implement `ProviderProtocol` (`app/imports/providers.py`) and return provider-neutral
`RawTransaction` / `RawBalance` dataclasses:

```python
class ProviderProtocol(Protocol):
    name: str
    def fetch_transactions(self, institution, since: date) -> list[RawTransaction]: ...
    def fetch_balances(self, institution) -> list[RawBalance]: ...
```

| Connector | Status | Where it lives | Notes |
|---|---|---|---|
| CSV | ✅ implemented | `app/imports/csv_import.py` | UI-driven wizard |
| Statement PDF | ✅ implemented | `app/imports/pdf_import.py` | Text-layer PDF statements (e.g. Chase cards); the statement's printed section totals verify the parsed rows |
| SimpleFIN | ✅ implemented | `app/imports/simplefin_provider.py` | Read-only bridge; setup token claimed once, access URL encrypted at rest; HTTP Basic auth; hourly sync job |
| Plaid | planned | `app/imports/plaid_provider.py` | Item tokens encrypted at rest; sync via `jobs` |
| OFX/QFX | planned | `app/imports/ofx_provider.py` | `ofxparse`-style parser producing RawTransaction |
| Broker CSV | planned | reuse `csv_import` with institution-specific saved mappings | Schwab/Fidelity/… presets |

Connector credentials live in `institution.connector_config_encrypted` (Fernet). Because the
key is what makes them readable, `ENCRYPTION_KEY` must stay **the same** across restarts,
upgrades and host moves: rotate it and every stored credential becomes undecryptable, which
surfaces as "Stored secret could not be decrypted" on the next sync. Two guards exist for that.
`app/security/encryption.decrypt_json` raises `SecretUnreadable` with the fix spelled out
("paste the credential again in Settings → Connectors"), the connector status reports
`credential: "unreadable"` so the UI can show it in amber, and startup calls
`audit_stored_secrets`, which logs `encryption_key_mismatch` naming the affected institutions —
so a bad key shows up in `docker compose logs`, before anyone clicks Sync. Connectors are
**disabled by default**; `connector_type` is `csv` until credentials are configured. A mock
provider (`MockProvider`) exists for tests.

**Sync flow** (`app/services/sync.py`): provider source accounts are routed to internal
accounts via `financial_account.source_account_id`. Unknown source accounts are
**auto-created** — account types are inferred from the source account name by an ordered,
deterministic keyword heuristic (`infer_account_type`), so no manual account entry is needed.
Transactions go through the same canonical idempotent commit as CSV imports (external-ID +
hash dedupe, import-batch audit). Balance snapshots are upserted per (account, date) and
sign-normalized to Pecunia's convention (liabilities negative). Re-syncs never duplicate
accounts; accounts that cannot be created (missing source id) are reported in the summary.

**Where sync jobs live:** `app/jobs/tasks.sync_connectors_job` runs hourly and syncs every
active institution whose connector type is registered. The job interface (`JobRunner`) is
isolated — swap APScheduler for Celery/Redis by implementing the same interface and changing
`build_job_runner()`.

**Scheduled jobs** (`app/jobs/scheduler.py`, all disabled with `JOBS_ENABLED=false`):

| Job | Cadence | Effect |
| --- | --- | --- |
| `sync_connectors_job` | hourly | Pulls provider data for registered connectors |
| `refresh_recurring_rules_job` | daily | Recomputes recurring-expense candidates and rule next-due dates |
| `data_freshness_check_job` | daily | Records per-account freshness for the data-quality report |
| `daily_balance_snapshot_job` | 23:50 daily | Writes one `account_balance_snapshot` per active account (`source='job'`) |

**Balance history.** Net-worth history reads `account_balance_snapshot` only, so a household
fed by CSV imports has no history until snapshots exist. `app/services/snapshots.py` derives a
per-account end-of-day series by anchoring on the newest recorded snapshot (else the account's
`current_balance`, else its transaction ledger) and walking backwards through posted
transactions. `POST /api/accounts/snapshots/backfill` (owner/member, CSRF) writes the missing
rows as `source='derived'` over a window (`days`, default 365, max 3650); existing rows always
win, so the operation is idempotent and never overwrites manual or connector snapshots. The
response reports how many rows were created vs skipped, which anchor basis each account used,
and a warning for any account whose history is ledger-derived because its balance was never
set. The Net worth page offers this as "Build history from transactions" when the series has
no coverage.

### SimpleFIN: claim once, then use the access URL

A SimpleFIN **setup token** is a single-use claim handle, not a credential: a base64 blob that
decodes to `https://<bridge>/simplefin/claim/<id>`. `PUT
/api/institutions/{id}/connector-config` claims it immediately
(`simplefin_provider.decode_setup_token` → `claim_setup_token`: POST to the decoded URL with the
base64 token as the basic-auth username and an empty password) and stores only the returned
**access URL**, encrypted. Reads then go to `<access_url>/accounts` — not to the access URL
itself, which 404s. That access URL
embeds the account name and password used for later reads, so `SimpleFinProvider._http` splits
it into `(base_url, auth, path)` with `split_access_url`. A pasted access URL skips the claim —
that is how an existing bridge connection is reused. Legacy rows holding a bare `setup_token`
still sync, and `connector-status.credential` reports which of the two the server holds.

The claim runs before anything is written, and the endpoint refuses outright when
`ENCRYPTION_KEY` is unset: a claim burns the token, so it must never be spent on a config that
could not be stored.

## 2. Canonical data layer

**Files:** `app/models/`, `alembic/versions/`.

- PostgreSQL 16 is the source of truth. Alembic migrations are autogenerated against the models.
- **Sign conventions (uniform):** assets and positive balances are positive; credit-card, loan,
  and mortgage balances are negative; expenses are negative cash-flow amounts; income positive.
  Liability-ness is derived from account type (`LIABILITY_ACCOUNT_TYPES`).
- **Transfers** between internal accounts carry `is_transfer=true` and are excluded from all
  income/expense/savings-rate analytics (but visible in the ledger).
- Raw import data (`import_record.raw_data`) is retained separately from normalized rows.
- Data provenance is tracked: `source`, `import_batch_id`, `category_source`,
  `source_transaction_id`, timestamps, and per-entity `exclude_from_reports` flags so users can
  exclude accounts/categories/merchants from reports.

## 3. Analytics layer

**Files:** `app/analytics/` — one module per domain (`networth`, `cashflow`, `spending`,
`recurring`, `reserves`, `investments`, `data_quality`, `monthly`).

Every function returns the `AnalyticResult` envelope:

```
name, inputs, date_range, included_accounts, excluded_accounts,
metrics, caveats, methodology
```

Comparison-period rules are enforced centrally:
- Month-over-month compares the equivalent previous period (same length, shifted one month, day-clamped).
- Year-over-year compares the same calendar period one year prior.
- Partial months are flagged (`is_complete_period` / `is_partial`) and never compared as complete months.

Exposed read-only at `/api/analytics/*` and aggregated per page at `/api/dashboard/*`
(overview, spending, net-worth, cash-planning, investments). The frontend and the LLM tools
consume **the same endpoints**. The Spending page renders deterministic Sankey flows
(Income → Categories, Categories → Merchants) built client-side from
`spending_category_merchant_flows` and `calculate_cash_flow` (Apache ECharts; see
`frontend/src/lib/sankey.ts` for the aggregation rules).

### Homes: value from RealtyAPI, equity from the linked loan

**Files:** `app/models/properties.py`, `app/services/properties.py`,
`app/services/realtyapi.py`, `app/analytics/assets.py`, `app/api/properties.py`.

A home is not a `financial_account`. It is a `property` row with a
`mortgage_account_id` pointing at the loan that pays for it, plus a
`property_valuation` history (one row per day, unique on property + date) so value
history survives a refresh. Equity = latest market value − |linked loan balance|;
when no loan is linked the whole value counts and the analytics envelope says so.

Market values come from [RealtyAPI](https://www.realtyapi.io): one key
(`x-realtyapi-key`, encrypted at rest in `household.realty_config_encrypted`)
covers per-portal subdomains. The client calls Zillow `/pro/byaddress` first and
falls back to Redfin `/detailsbyaddress` → `/avm`. Response schemas are
undocumented, so extraction only accepts explicit estimate keys (`zestimate`,
`avm`, `redfinEstimate`, …) and never a bare sibling number; rent estimates are
excluded. No key is required to use the feature — manual values work, and a
provider failure is recorded in `last_sync_error` instead of blocking the save.
RealtyAPI answers 402 for both an unknown key and an exhausted balance, so that
message offers both explanations.

`calculate_asset_summary` defines the Overview headline: cash + investments +
retirement + other assets + property equity. Linked mortgages are subtracted
through equity, not a second time as liabilities; unlinked liabilities are
reported as `other_liabilities`, and `net_worth = total_assets − other_liabilities`.

### Budgets: a month, a ceiling, the actual number

`calculate_budget_status` (`app/analytics/budgets.py`) compares each active `budget` row with
spending in the same calendar month, reusing `spending_by_category` so budgets and the Spending
page can never disagree. A budget with `category_id = NULL` is an overall ceiling measured
against total spending; a category budget is measured against that category only (splits
counted at their split amounts, transfers excluded).

Three deliberate choices:

- **No rollover.** Unspent money does not carry forward and overspending is not netted
  against a good month; a budget is a monthly line, not an envelope.
- **To-date, not projected, is the reported number.** For the open month `spent` covers the
  days that have happened and `projected_spend` is the current run rate — they are reported
  side by side instead of being blended into one figure.
- **Pace is derived, not stored.** `pace = amount * days_elapsed / days_in_month`, and a budget
  more than 15% ahead of pace is flagged `watch` while the month is still open; `over` only
  means `spent > amount`.

API: `GET/POST /api/budgets`, `PATCH/DELETE /api/budgets/{id}`, `GET /api/budgets/status?month=`.
The Spending page renders the status panel; the LLM has a `get_budget_status` tool.

### Goals: progress is a balance, not an estimate

A goal's progress is the recorded balance of the account linked to it — the newest balance
snapshot on or before today, or `current_balance` when there is no snapshot. Nothing is
inferred from "goal-like" transactions, and a goal with no linked account reports
`not_linked` instead of guessing which account was meant to fund it.

From that one number the module derives: `required_monthly` (remaining ÷ months until the
target date), `average_monthly_saving` (net flow into that account over the last six months
÷ 6, so withdrawals count against it), and a projected completion date at that saving rate.
States are `reached`, `on_track`, `behind`, `overdue` (target date passed, money still
missing), `no_deadline`, `no_target` and `not_linked` — a goal is never "on track" because
it lacks the data to be anything else.

### Recurring detection vs. confirmed rules

Detection and confirmation are deliberately separate, because a projection built on a
guess is worse than no projection:

- `detect_recurring_expenses` (`app/analytics/recurring.py`) is **read-only**. It groups
  expenses by account + merchant (or payee) and reports a grouping only when it appears in
  ≥ 3 distinct months with a coefficient of variation ≤ 10%. It also suggests a cadence
  from the median gap between charges (`app/services/recurring.infer_frequency`).
- A candidate becomes a `recurring_transaction_rule` only through
  `POST /api/recurring/rules` (`app/services/recurring.confirm_candidate`), which records
  `source="user"`, `confidence=1.0` and links the matching historical transactions via
  `Transaction.recurring_rule_id` so the daily refresh job can maintain `last_matched_date`
  and `next_expected_date`.
- `POST /api/recurring/dismiss` stores the "not recurring" decision as an inactive rule with
  `source="dismissed"`. A rule therefore answers a candidate in one of three states —
  active (tracked), inactive+user (paused), or inactive+dismissed (ignored) — and detection
  offers a grouping again only when no rule matches it at all.
- `project_month_end_cash_balance` only projects **active** rules with an
  `expected_amount`, so nothing enters the forecast without a human decision. Confirming a
  rule due before month end therefore moves the projection; ignoring it does not.

`GET /api/recurring` returns visible candidates, every stored rule, and counts, which the
Cash planning page renders as "Detected but not tracked" / "Tracked rules" / "Paused and
ignored".

### Investment performance: contributions are not growth

`app/analytics/performance.py` answers "did the portfolio make money, or did I just move
money in?" — the question a raw balance chart cannot answer.

- **Sign convention.** A contribution is money out of the investor's pocket, so the IRR flow
  is `(date, -amount)`; the series is `(first snapshot, -start value)`, each flow, then
  `(last snapshot, +end value)`. Anything else produces a nonsense rate.
- **TWR** chains sub-period returns between balance snapshots:
  `growth *= (v1 - flows inside the sub-period) / v0`. It measures the portfolio, not the
  timing of deposits.
- **Money-weighted return** is the XIRR of the dated flows (bisection over a bracketed
  range). It includes contribution timing, so a mid-year deposit legitimately makes it
  differ from TWR; both are shown rather than picking one.
- **Annualization uses the snapshot span**, not the requested window, so the headline rate
  does not change when the date picker changes.
- **Cost basis is state, not a period figure.** Positions are replayed from the first
  recorded transaction up to the window end (average cost: buys add cash paid, sells release
  average cost, so realized gain = proceeds − released cost), while realized gains, income
  and fees are limited to the window. A holding with no purchase on record —
  a legacy position, or a money-market sweep — is reported with no basis and no unrealized
  figure instead of treating its whole value as profit.
- **Asset allocation never double counts.** Holdings contribute their market value by asset
  class, and an account's balance contributes only the cash the holdings do not already
  explain (`balance − holdings`), so a brokerage account whose balance includes its
  securities is counted once.

Exposed at `GET /api/analytics/investment-performance` and folded into
`/api/dashboard/investments` as `performance`; the LLM reaches it through the
`get_investment_performance` tool. The Investments page renders four headline cards
(portfolio change, net contributions, TWR, money-weighted), a per-account table, and a
position table with cost basis, unrealized/realized gain and income.

### Alerts: thresholds, not judgments

`app/analytics/alerts.py` is a pure aggregation over the other analytics — it invents no
numbers, and each alert states the figure that triggered it so it can be checked.

| Kind | Severity | Rule |
| --- | --- | --- |
| `budget_over` | high | A budget's spend exceeds its ceiling in the month. |
| `budget_pace` | medium | Open month, spend more than 1.15 × the elapsed-day pace. |
| `cash_shortfall` | high | Projected month-end cash is below zero. |
| `bill_due` | medium / low | A confirmed rule's next date falls ≤3 (medium) or ≤7 (low) days out. |
| `goal_overdue` | medium | A goal with a date already in the past is not reached. |
| `goal_behind` | low | Required monthly saving exceeds what is actually going in. |
| `no_transactions` | medium | The household has no transactions at all. |
| `stale_data` | low | The newest posted transaction is more than 14 days old. |
| `unusual_transaction` | medium | A charge beyond the merchant's own recent baseline. |
| `duplicate_charge` | medium | Same amount, same merchant, same account within 3 days. |

Ordering is severity first, then size, so the page opens on the thing that matters. Delivered
by `GET /api/alerts`, printed on the Overview as "Needs attention", and logged by
`daily_alerts_job` at 06:30 for every household. There is no email or push delivery: the
digest is computed on demand, which keeps the app self-contained and avoids a mail
dependency.

## 4. LLM analysis layer

**Files:** `app/llm/` (`client`, `tools`, `prompts`, `service`), models `llm_*`, API
`app/api/llm_routes.py`.

- **Client:** two providers behind one interface — `OllamaClient` (`/api/chat`) and
  `OpenAICompatibleClient` (`/chat/completions`, which also covers LM Studio, llama.cpp, vLLM,
  LocalAI and Unsloth-served GGUFs) — both with the same bounded tool loop (max 6 iterations). A
  `MockOllamaClient` (env `LLM_MOCK_MODE`) makes tests and headless demos deterministic.
- **Which model (`app/services/llm_endpoints.py`, `app/api/llm_endpoints.py`, table `llm_endpoint`):**
  a saved endpoint row pins provider + base URL + model (+ optional encrypted API key,
  temperature, timeout) and exactly one row is `is_active`. `resolve_config(db)` returns that row,
  otherwise the env defaults (`OLLAMA_URL`/`OLLAMA_MODEL`, source `environment`), so upgrades never
  break an install that never opened the settings page. URLs are normalized on save — one `/v1` for
  OpenAI-compatible, none for native Ollama — and `POST /api/llm/discover-models` asks the server
  what it actually has (`data[].id` or `models[].name`) so nobody types a model name from memory.
  `POST /api/llm/test` sends one tiny prompt and returns `{ok, latency_ms, reply, error}`; a 404
  becomes "Is the model 'X' loaded on that server?".
- **Scope:** the model server is per *installation*, not per household (it is a process on the
  host), so the endpoints are global while writes are owner-only and reads are open to any member —
  the assistant page shows which model is answering.
- **Tool gateway:** 19 read-only tools (`get_household_overview`, `get_cash_flow_summary`,
  `get_spending_by_category`, `get_spending_by_merchant`, `get_category_changes`,
  `get_top_transactions`, `get_recurring_expenses`, `get_cash_reserve_status`,
  `get_cash_allocation_summary`, `get_net_worth_history`, `get_asset_allocation`,
  `get_allocation_drift`, `get_budget_status`, `get_investment_performance`,
  `get_financial_goals`, `get_data_quality_status`, `get_household_profile`,
  `get_savings_opportunities`, `get_allocation_plan`). Each wraps an
  analytics function and returns the compact envelope (calculation name, period, metrics,
  caveats, methodology, account names).
- **Hard restrictions:** no DB credentials, no shell, no arbitrary SQL, no arbitrary HTTP.
  The model must call tools before asserting account-specific facts (enforced by the system
  prompt and by only ever feeding it tool results).
- **Audit:** every tool call writes `llm_tool_audit_log` (sanitized input, summarized output,
  duration, errors) — visible in Settings/API.
- **Prompts:** `SYSTEM_PROMPT` forbids fabrication, prescribes period citation, conditional
  recommendation phrasing, uncertainty statements, and "no action-taking". The financial brief
  (`generate_financial_brief`) bundles the deterministic overview and asks the model only to
  narrate it; the bundle is persisted with the report (`analysis_report.cited_data`) so the
  numbers remain verifiable after the fact.
- **Advisor reports:** `generate_advisor_report` (API `POST /api/advisor/report`) bundles
  `identify_savings_opportunities` and/or `build_allocation_plan` and asks the model to
  narrate them under fixed headings ("what the ledger shows", "what the data supports",
  "what this does not tell us", "options, not instructions", "questions to confirm"). The
  model never computes a number and never sees a write tool. Thinking-model servers get
  `chat_template_kwargs.enable_thinking=false` (env `LLM_ENABLE_THINKING`) because a Qwen3
  model otherwise burns the whole `max_tokens` budget on hidden reasoning and returns an
  empty answer.
- **Failure behavior:** Ollama unreachable → chat replies with setup instructions; dashboards
  are unaffected; the brief falls back to a placeholder with the deterministic bundle intact.

## 5. Security

**Files:** `app/security/` — Argon2id password hashing, hashed opaque session tokens in
HTTP-only cookies, double-submit CSRF tokens, in-memory login rate limiting, Fernet field
encryption. Roles (owner/member/viewer) enforced by FastAPI dependencies. Registration
follows the `ALLOW_OPEN_REGISTRATION` setting: when enabled (default), anonymous users may
create their own household (owner role); when disabled, membership is invite-only.
Structured JSON logs (structlog) redact sensitive keys. LAN/VPN-only deployment; no cloud
calls anywhere in the stack.

## 6. Delivery: installable PWA, offline reads

**Files:** `frontend/public/sw.js`, `frontend/public/manifest.webmanifest`,
`frontend/src/lib/pwa.ts`, `frontend/src/components/{pwa-status,install-prompt,pwa-tab}.tsx`,
`frontend/scripts/pwa-verify.mjs`, `docker/nginx.conf`.

The client is a standalone-installable PWA with a hand-written service worker — no Workbox, so
the caching rules are readable in one file and none of them can silently change on a dependency
bump. Build-time precache list comes from a Vite `closeBundle` plugin
(`frontend/vite.config.ts`) that stamps a build id into `public/sw.js`.

| Layer | Cache | Strategy |
|---|---|---|
| Navigation | `pecunia-shell-<build>` | network first (4 s), fall back to cached `/index.html`, then `offline.html` |
| `/assets/*`, icons, fonts | `pecunia-static-v1` | cache first; hashed names are served directly |
| `GET /api/*` | `pecunia-api-v1` | network first (9 s); last 80 responses replayed with `X-Pecunia-Offline: 1` |
| exports, imports, connectors, LLM, auth | — | never cached |

Two consequences worth stating explicitly:

- **Writes are never queued.** Offline mutations fail fast; the UI shows the offline banner, so a
  figure on screen is either fresh or explicitly marked as stored-on-device. There is no
  background-sync illusion of a saved transaction.
- **The frontend runs queries with TanStack `networkMode: "always"`** (`frontend/src/main.tsx`).
  The default `"online"` mode pauses fetches whenever `navigator.onLine` is false, which would
  leave the replayed cache untouched and the pages stuck on skeletons. Mutations use `"always"`
  for the same reason — they must reject immediately, not park until reconnect.

Freshness boundaries: cache purges on sign-out and on the Settings → App "Clear offline data"
button (shared devices carry cached API JSON otherwise); connector credentials and exports never
enter a cache. A new build renames the shell cache, and the open tab gets a "new version" toast
rather than running a mix of old and new chunks. Browser installability (manifest + icons +
screenshots + `start_url` in `scope`) is asserted by `npm run verify:pwa` through Chrome's own
`Page.getInstallabilityErrors`, not by inspecting the manifest by eye.

## Data model (canonical tables)

`household`, `user`, `session`, `institution`, `financial_account`,
`account_balance_snapshot`, `transaction`, `transaction_split`, `category`, `merchant`,
`recurring_transaction_rule`, `categorization_rule`, `investment_security`,
`investment_holding_snapshot`, `investment_transaction`, `import_batch`, `import_record`,
`import_mapping`, `financial_goal`, `cash_reserve_policy`, `asset_allocation_target`,
`analysis_report`, `llm_conversation`, `llm_message`, `llm_tool_audit_log`.

## Repository map

```
backend/app/
  api/          FastAPI routes (auth, CRUD, imports, analytics, dashboards, planning, LLM, export)
  analytics/    deterministic calculations (the only source of numbers)
  imports/      CSV parsing, dedupe hashing, provider interfaces
  services/     canonical import service, export/backup
  llm/          Ollama client, tool gateway, prompts, brief/chat services
  jobs/         JobRunner interface + APScheduler implementation
  models/       SQLAlchemy 2.x models
  schemas/      Pydantic request/response models
  security/     auth, sessions, CSRF, rate limiting, encryption
  tests/        pytest suite (auth, imports, analytics, seed, LLM tools, advisor)
  market/       committed 1928-2025 return history + frontier/bootstrap math
  data/         market_history.json (Damodaran snapshot, refreshed by script)
frontend/src/
  pages/        Overview, Spending, Net worth, Cash planning, Investments,
                AI advisor, Transactions, Import wizard, AI Assistant, Settings, Login
  components/   app shell, date-range picker, charts, shadcn-style UI kit,
                offline banner, update toast, install prompt, Settings -> App tab
  lib/          typed API client (CSRF-aware), date presets, formatting, Zod
                validation, PWA runtime (registration, install, offline stats)
frontend/public/  manifest.webmanifest, sw.js, offline.html, icons/, screenshots/
frontend/scripts/ pwa-verify.mjs - headless-Chrome installability + offline proof
docker/         backend.Dockerfile, frontend.Dockerfile, nginx.conf,
                pecunia-headers.conf
docs/           this document
```

---

## KEY MISMATCH: the one thing that breaks stored connector secrets

`institution.connector_config_encrypted` is Fernet ciphertext under `ENCRYPTION_KEY`. Three
things can produce the same symptom ("Stored secret could not be decrypted"):

| Cause | Evidence | Fix |
|---|---|---|
| The key was rotated/regenerated | startup log `encryption_key_mismatch` naming the institution; status `credential: "unreadable"` | put the original key back, or re-paste the credential |
| Two app processes share one database with different keys (e.g. `docker compose` plus a host `uvicorn`) | a secret saved by one is unreadable by the other; `docker inspect` shows a different key than `.env` | one key for every process: `env_file: .env` for compose, `backend/.env` for a host run, both holding the same value |
| `ENCRYPTION_KEY` is empty or not 44-char urlsafe base64 (trailing `=` stripped) | log `encryption_key_invalid`; sync says "ENCRYPTION_KEY is not configured" | regenerate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` and paste it verbatim, padding included |
