# Pairavi

Voice-first practice platform for lawyers' chambers in district and sessions courts.
Requirements: Business Requirements Document v2.0 (IDs such as FR-DRF-07, AI-OCR-04).
Design: Technical Architecture (Nov 2026). Every ticket and pull request cites BRD IDs.

## Setup (Windows PowerShell)

    python -m venv .venv
    .\.venv\Scripts\Activate.ps1
    pip install -e ".[dev]"

## Commands

| Task | Command |
|---|---|
| Run tests | `pytest -q` |
| Format | `ruff format .` |
| Lint | `ruff check .` |
| Type check | `mypy` |
| Run a service | `uvicorn pairavi.services.core_api.main:app --reload` |

Health check: http://localhost:8000/healthz  API docs: http://localhost:8000/docs

## Layout

- `src/pairavi/common/` - shared config, logging, request ids, database helpers, `create_app()`
- `src/pairavi/services/<name>/` - core_api, drafting, dictation, records, learning,
  entitlement, modelgateway. Each service has one owner.
- `tests/` - pytest suites
- `apps/web`, `apps/mobile` - React and React Native apps (added alongside backend modules)

## Architecture rules (Technical Architecture, section 2)

1. Everything stays in Tanat's cloud. No external AI or third-party service calls unless a
   tenant explicitly opts in (AI-GEN-06).
2. Subscription is enforced twice: at the API gateway and at every model endpoint, using a
   signed entitlement claim.
3. Tenant isolation everywhere: tenant_id on every row with Postgres row-level security,
   plus per-tenant keys, indexes and adapters. The application database role must be a
   non-owner without BYPASSRLS, otherwise row-level security does nothing.
4. The advocate approves before the model acts (FR-LRV-01 to 11).
5. Drafts are lists of typed blocks. The LLM edits blocks and never produces free layout.
6. Deterministic first: dates, numbers, case numbers, spoken punctuation, diary and fee
   commands are handled by tested rules. The LLM is used only for language work.
7. Graceful degradation: if the LLM is down, dictation still types words; if speech is down,
   the keyboard works; the diary never depends on AI.
8. Licences are checked before any model is adopted, and every capability has a
   permissively licensed fallback.
9. Boring technology: Python, Postgres, Kubernetes, vLLM, open-source tooling.

## Engineering guardrails

- Never log client content (dictation, drafts, OCR text, names). Log ids and metrics only.
- Never use real client data or production secrets in development. Use synthetic or
  redacted data only.
- Changes to authentication, row-level security, entitlement and redaction need two
  reviewers.
- Never solve or bypass a CAPTCHA. eCourts data comes only from the user's own paste import.
- Database migrations must be backward-compatible (zero-downtime deploys).
- Secrets live in environment variables or a vault, never in the repository. `.env` is
  git-ignored; only `.env.example` is committed.

## Workflow

Work on a branch per module, open a pull request, merge when CI is green.

    git switch -c module-1-tenancy
    git add .
    git commit -m "Module 1: tenants and RLS"
    git push -u origin module-1-tenancy