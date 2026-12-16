# Pairavi

Voice-first practice platform for lawyers' chambers in district and sessions courts.
An advocate dictates a petition in Hindi (or another regional language) and gets a typed draft
in the chamber's own court format, ready to print on Legal or A4. Pairavi also runs the
chamber's daily court diary, case register, fees, records and precedent library.

- Requirements: Business Requirements Document (BRD) v2.0. IDs such as `FR-CAS-03` or
  `AI-OCR-07` in code, tests and pull requests refer to it.
- Design: Technical Architecture (Nov 2026).
- Team guide with the full plan, progress and GitHub instructions: `docs/Pairavi_Team_Guide.docx`.

---

## Key ideas in plain words

| Term | Meaning |
|---|---|
| **Tenant** | One customer of the application. For Pairavi, one **chamber** (an advocate's office with its advocates, clerk and typist). Think of an apartment building: Pairavi is the building, each chamber rents its own locked apartment. |
| **Multi-tenant** | One shared application serving many chambers, with each chamber's data kept strictly apart. Cheaper and easier to update than a separate copy per chamber. |
| **User** | A person who belongs to a tenant (advocate, clerk, typist, chamber admin). Users are not tenants. |
| **Platform user** | Tanat staff. They create tenants and manage subscriptions but cannot read a chamber's content. |
| **Row-level security (RLS)** | A PostgreSQL feature. Every chamber-owned row carries a `tenant_id`, and the database itself hides rows that do not belong to the current chamber. |
| **Entitlement** | A chamber's subscription rights: status (trial, active, grace, suspended, closed), plan, limits, languages. |
| **Entitlement claim** | A signed note, valid for 15 minutes, that proves a chamber's subscription is active. The API checks it on every chamber request; every AI model server will check it too. |
| **Canary test** | A test that plants a unique marker in one chamber's data and fails if it ever appears for another chamber. |
| **Migration** | A saved, repeatable change to the database structure (Alembic), so every computer ends up with the same tables. |

---

## Status

| # | Module | What it covers | Status |
|---|---|---|---|
| 0 | Platform foundation | Project, seven service shells, settings, logging, health checks, CI | Done |
| 1 | Tenancy, auth, subscription | Tenants, users, roles, row-level security, sign-in tokens, entitlement claims, usage metering, audit log | Done |
| 2 | Cases, diary, fees | Case records, office file numbers, eCourts paste import, diary, fee instalments | Next |
| 3 | Drafting engine | Blocks, versions, templates, Word and PDF output, sources list | Later |
| 4 | Model gateway | One door to all AI models; subscription check; metering; mock models | Later |
| 5 | Dictation and live review | Live audio, clean-up rules, command grammar, classifier, review strip | Later |
| 6 | Drafting AI turn | Prompts, block edits, checks against invented facts | Later |
| 7 | Learning service | Onboarding a chamber: ingest, redact, templates, style profile | Later |
| 8 | Records, OCR, precedents | Case folders, OCR pipeline, fact confirmation, nazir library | Later |
| 9 | Web and mobile apps | React web app and Android app | Later |
| 10 | MLOps and operations | Docker, Kubernetes, Keycloak, monitoring, backups, evaluation | Later |

Not built yet: web and mobile apps, Docker and Kubernetes, Keycloak (a development token script
stands in for it), object storage, and the AI models.

---

## Quick start (Windows PowerShell, no Docker)

Requires Python 3.12 or newer, Git, and PostgreSQL 16.

```powershell
winget install Python.Python.3.12
winget install Git.Git
winget install PostgreSQL.PostgreSQL.16
```

During the PostgreSQL install set a password for the `postgres` user and keep port 5432.
Reopen PowerShell afterwards, then:

```powershell
git clone https://github.com/OWNER/pairavi.git
cd pairavi

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

Copy-Item .env.example .env
psql -U postgres -f infra\postgres\setup_dev.sql
```

`setup_dev.sql` creates two database users (an owner for migrations and a limited app user that
row-level security applies to) and two databases (`pairavi` and `pairavi_test`). The passwords in
it are for a local laptop only.

Create the tables in both databases:

```powershell
alembic upgrade head

$env:PAIRAVI_MIGRATION_DATABASE_URL = "postgresql+asyncpg://pairavi_migrator:migrator_dev_pw@localhost:5432/pairavi_test"
alembic upgrade head
Remove-Item Env:PAIRAVI_MIGRATION_DATABASE_URL
```

Generate development signing keys and run everything:

```powershell
python scripts\generate_dev_keys.py
ruff format .
ruff check .
mypy
pytest -q
```

Expected: `74 passed`. If PowerShell blocks the activate script, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once. Activate the virtual environment
(`.\.venv\Scripts\Activate.ps1`) in every new PowerShell window.

---

## Everyday commands

| Task | Command |
|---|---|
| Run all tests | `pytest -q` |
| Format code | `ruff format .` |
| Lint | `ruff check .` |
| Type check | `mypy` |
| Apply database migrations | `alembic upgrade head` |
| Create a new migration file | `alembic revision -m "describe the change"` |
| Run the core API | `uvicorn pairavi.services.core_api.main:app --port 8000 --reload` |
| Run the entitlement service | `uvicorn pairavi.services.entitlement.main:app --port 8005 --reload` |
| Mint a development token (Tanat staff) | `python scripts\dev_token.py --platform` |
| Mint a development token (chamber user) | `python scripts\dev_token.py --tenant <tenant-id> --email <email>` |

Interactive API pages: http://localhost:8000/docs (core API), http://localhost:8005/docs (entitlement).
Health checks: `/healthz` (process is up) and `/readyz` (database reachable).

### Try it end to end

With both services running (two extra PowerShell windows with the environment activated):

```powershell
$pt = python scripts\dev_token.py --platform
$ph = @{ Authorization = "Bearer $pt" }
$body = @{ name="Verma Chamber"; state="MP"; district="Bhopal"; admin_email="admin@verma.in"; admin_name="S Verma" } | ConvertTo-Json
$t = Invoke-RestMethod -Method Post -Uri http://localhost:8000/v1/platform/tenants -Headers $ph -ContentType "application/json" -Body $body

$at = python scripts\dev_token.py --tenant $t.tenant_id --email admin@verma.in
$claim = (Invoke-RestMethod -Method Post -Uri http://localhost:8005/v1/entitlement/claim -Headers @{ Authorization = "Bearer $at" }).claim
$h = @{ Authorization = "Bearer $at"; "X-Entitlement-Claim" = $claim }

Invoke-RestMethod -Uri http://localhost:8000/v1/me -Headers $h | ConvertTo-Json -Depth 5
```

---

## How a request is checked

1. The user signs in and gets a **sign-in token** (today from `scripts/dev_token.py`, later from Keycloak).
2. The app asks the entitlement service for a 15-minute **claim**. A suspended or expired chamber is refused here.
3. The app calls an API with both the token and the claim (`Authorization` and `X-Entitlement-Claim` headers).
4. The API verifies the token (signature, expiry, issuer, audience) and the claim (signature, expiry, active, same chamber as the token).
5. The API looks up the user in the database. They must exist and be active. **The role is read from the database on every request**, so promotions and deactivations apply immediately.
6. The API checks the role is allowed to perform the action.
7. The work runs in a database transaction scoped to that chamber, so row-level security filters every query.
8. Important actions are written to the audit log with the request ID.

---

## API today

| Endpoint | Who | What it does |
|---|---|---|
| `POST /v1/platform/tenants` | Tanat staff | Create a chamber with its first administrator |
| `GET /v1/platform/tenants` | Tanat staff | List chambers with status and plan |
| `PUT /v1/platform/entitlements/{tenant}` | Tanat staff (billing) | Change status, plan and limits; suspend, reactivate or close a chamber |
| `POST /v1/entitlement/claim` | Chamber user | Get a 15-minute subscription claim |
| `GET /v1/me` | Chamber user | Who am I, my chamber, my permissions |
| `GET`, `POST /v1/users` | Chamber admin | List users; add a user (stops at the plan's user limit) |
| `PATCH /v1/users/{id}` | Chamber admin | Change role or deactivate; a chamber always keeps one active admin |
| `GET /v1/audit` | Chamber admin | Recent actions, including those done by Tanat staff for the chamber |
| `GET /v1/usage/summary` | Chamber admin | This month's usage against plan limits (month in Indian time) |

### Default roles (BRD section 4)

| Capability | Chamber admin | Advocate | Clerk | Typist |
|---|:-:|:-:|:-:|:-:|
| Manage users, AI settings, audit log, usage | Yes | | | |
| Create and edit cases | Yes | Yes | Yes | |
| View diary | Yes | Yes | Yes | Yes |
| Edit diary and next dates | Yes | Yes | Yes | |
| Write drafts | Yes | Yes | | Yes |
| Finalise drafts | Yes | Yes | | |
| Upload and view records | Yes | Yes | Yes | Yes |
| View precedents (nazir) | Yes | Yes | Yes | |
| Edit and verify precedents | Yes | Yes | | |
| Fees | Yes | Yes | only if admin allows (later) | |

Clients (litigants) get access in Release 3. Custom per-chamber roles are Release 2.

---

## Project layout

```
pairavi/
  README.md                       this file
  pyproject.toml                  dependencies and tool settings
  .env.example                    example local settings (copy to .env; never commit .env)
  alembic.ini, migrations/        database changes (0001_tenancy.py)
  infra/postgres/setup_dev.sql    creates the two DB users and the databases
  scripts/                        generate_dev_keys.py, dev_token.py
  src/pairavi/
    common/                       config, logging, request ids, db, tokens, permissions,
                                  entitlement claims, request dependencies, app factory
    tenancy/                      repo.py (SQL), schemas.py (data shapes)
    services/                     core_api, entitlement, drafting, dictation,
                                  records, learning, modelgateway
  tests/                          automatic tests (pytest)
  docs/                           team guide, architecture decisions, demo scripts
  apps/web, apps/mobile           React and React Native apps (later)
  .github/workflows/ci.yml        automatic checks on every pull request
```

Local only, never committed: `.env` and `keys/`.

---

## Database

Five tables so far: `tenant`, `app_user`, `entitlement`, `usage_event`, `audit_event`.

- Every chamber-owned table has `tenant_id` and **forced** row-level security. With no tenant
  set for the transaction, queries return no rows.
- Services connect as `pairavi_app`, which owns no tables and has no `BYPASSRLS`. Superusers and
  table owners bypass row-level security, so the app must never connect as one.
  `pairavi_migrator` owns the tables and runs migrations only.
- Always use `tenant_session()` (chamber work) or `platform_session()` (Tanat staff) from
  `pairavi.common.db`. The tenant setting lasts for one transaction, so it cannot leak through
  reused connections.
- `audit_event` is append-only for the app role: no update, delete or truncate.

When you add a table: include `tenant_id`, enable and force RLS in the migration, add its policy,
and add it to the isolation tests in `tests/test_tenant_isolation.py`.

---

## Architecture rules (Technical Architecture, section 2)

1. Everything stays in Tanat's cloud. No external AI or third-party service calls unless a tenant explicitly opts in (AI-GEN-06).
2. Subscription is enforced twice: at the API gateway and at every model endpoint, using a signed entitlement claim.
3. Tenant isolation everywhere: `tenant_id` on every row with row-level security, plus per-tenant keys, indexes and adapters.
4. The advocate approves before the model acts (FR-LRV-01 to 11).
5. Drafts are lists of typed blocks. The LLM edits blocks and never produces free layout.
6. Deterministic first: dates, numbers, case numbers, spoken punctuation, diary and fee commands use tested rules. The LLM is for language work only.
7. Graceful degradation: LLM down, dictation still types words; speech down, the keyboard works; the diary never depends on AI.
8. Licences are checked before any model is adopted, and every capability has a permissively licensed fallback.
9. Boring technology: Python, PostgreSQL, Kubernetes, vLLM, open-source tooling.

## Engineering guardrails

- Never log client content (dictation, drafts, OCR text, names). Log ids and measurements only.
- Never use real client data or production secrets in development. Use synthetic or redacted data.
- Never commit `.env` or anything in `keys/`.
- Changes to authentication, row-level security, entitlement and redaction need two reviewers.
- Never solve or bypass a CAPTCHA. eCourts data comes only from the user's own paste import.
- Never invent citations, sections, valuations or court fees in drafts. Unknown items stay as blanks.
- Database migrations must be backward-compatible (zero-downtime deploys).

---

## Working with Git and GitHub

Nobody changes `main` directly. All work goes on a branch, through a pull request, with green
checks and a review.

```powershell
git switch main
git pull
git switch -c module-2-cases

# ...work, then check:
ruff format .
ruff check .
mypy
pytest -q

git status                      # must not list .env or keys/
git add .
git commit -m "Module 2: office file numbers (FR-CAS-03)"
git push -u origin module-2-cases
```

Then open a pull request on GitHub, wait for the `ci` check to go green, get a review, merge,
and run `git switch main; git pull`.

- Branch names: `module-2-cases`, `fix-diary-sort`.
- Commit messages: area first, plain words, BRD ID when there is one.
- Keep pull requests small and focused.
- If a secret is committed by mistake, tell the project lead immediately; it must be rotated.

### Definition of done for a module

- Every Must requirement in scope has a test; all checks pass in CI.
- New tables are covered by cross-tenant canary tests.
- A short demo script exists in `docs/demos/`.
- Measurable targets from the BRD are met, or the gap is written down.
- The status table above is updated.

---

## Open decisions

- **Object store:** MinIO's community edition is no longer distributed, so an S3-compatible store must be chosen before Module 8 (needs per-tenant encryption keys and replication to the DR site).
- **Grace period:** currently 7 days after a subscription lapses; to be confirmed.
- **Keycloak, Docker, Kubernetes:** postponed to Module 10 unless a shared staging server is needed earlier.
- **Model licences:** get written confirmation from Bodhan AI for SaaS use of Indic Open Model License models.
- **Test data:** recording of the speech, classifier, drafting and OCR test sets must start early.