# Contract Lifecycle Management (CLM) — starter

FastAPI + PostgreSQL backend, React (Vite + TypeScript) frontend, deployable to Google Cloud
(Cloud Run, Cloud SQL, Cloud Storage, Secret Manager, Cloud Scheduler). Built test-first.

```
Browser ──► clm-web (Cloud Run, nginx: React SPA, proxies /api) ──► clm-api (Cloud Run, FastAPI)
                                                                     ├─► Cloud SQL (Postgres 16)
Cloud Scheduler ── daily 06:00 ──► POST /api/jobs/daily              ├─► GCS bucket (contract documents)
E-sign provider ── webhook ──────► POST /api/webhooks/esign          └─► Secret Manager (DB URL, JWT, tokens)
```

## What's included

| Area | Implemented |
|---|---|
| Contracts | Create / edit drafts, search & filter, counterparties, value, term, auto-renewal, notice period |
| Documents | Versioned uploads (PDF/DOC/DOCX, size-limited), download; local disk in dev, GCS in prod |
| Approvals | Sequential chain: **Legal** always → **Finance** if value ≥ £50k → **Executive** if ≥ £250k (configurable). Reject returns to draft with comments; resubmit starts a new round |
| Signature | Pluggable provider (stub included), HMAC-verified webhook → contract becomes **Active** |
| Renewals | Daily job: expires lapsed contracts, auto-renews rolling ones, sends notice-period reminders |
| Obligations | Per-contract obligations with due dates and completion |
| Audit | Every lifecycle action recorded with user and timestamp |
| Access | JWT auth; roles `requester`, `legal`, `finance`, `executive`, `admin`; requesters only see their own contracts |
| AI assistant | Chatbot (Gemini / Claude / OpenAI-compatible) that answers only from data the user's role may see; otherwise "Information not available for the role." |
| SOW import | OCR (RapidOCR) + PDF/Word text extraction proposes the SOW fields as a draft; a person validates before anything is saved |
| Knowledge layer | Documents chunked and embedded into **pgvector** (inside Postgres), searched with role-based filtering |

### Lifecycle state machine (`backend/app/state_machine.py`)

```
DRAFT ─submit─► PENDING_APPROVAL ─approve─► APPROVED ─send_for_signature─► OUT_FOR_SIGNATURE ─signed─► ACTIVE
  ▲                    │                       ▲                                   │                   │  │
  └──────reject────────┘                       └────────signature_declined─────────┘     terminate ◄─┘  └─► expire
                                                                                          TERMINATED       EXPIRED
```

## Project layout

```
backend/
  app/
    state_machine.py   pure lifecycle + approval-routing rules (no I/O)
    services/workflow.py  use-cases: submit, decide, sign, webhook, daily job, audit
    routers/           thin HTTP layer (auth, contracts, workflow)
    models.py          SQLAlchemy models     schemas.py  Pydantic request/response models
    adapters.py        Storage (local/GCS), e-sign provider, notifier
    config.py          CLM_* env settings (prod refuses weak secrets)
  migrations/          Alembic
    documents.py       PDF text / OCR (RapidOCR) / Word extraction      sow_parser.py  SOW field extraction
    knowledge.py       chunking, embeddings, pgvector search           llm.py         Gemini / Claude / OpenAI clients
    services/assistant.py  RBAC chatbot          services/sow_import.py  extract -> human review -> save
  tests/               143 tests — run on SQLite by default, Postgres + pgvector with CLM_TEST_DATABASE_URL
frontend/
  src/api/             typed API client + context      src/lib/  permissions & formatting rules
  src/components/      StatusBadge, ApprovalPanel      src/pages/ Dashboard, Contracts, Detail, New, Approvals, Login
  nginx/               Cloud Run nginx config (SPA + /api proxy)
deploy/                setup-gcp.sh, cloudbuild.yaml, post-deploy.sh
.github/workflows/     CI: backend on SQLite + Postgres, migration drift check, frontend tests + build
```

## Test-driven workflow

Every feature here started as a failing test. To add one, follow the same loop:

1. **Red**: write the test. Rules go in `tests/test_state_machine.py` (fast, pure) and behaviour in the API tests (`tests/test_*.py`, using the `client`, `auth`, `make_contract`, `upload` and `approved_contract` fixtures). Run it and watch it fail.
2. **Green**: write the least code that makes it pass, usually in `state_machine.py` or `services/workflow.py`.
3. **Refactor**: tidy with the suite green, then commit.

Example: to add an **HR** approval step for employment contracts:

```python
# tests/test_state_machine.py
def test_employment_contracts_need_hr():
    assert required_approval_roles(ContractType.EMPLOYMENT, None, FIN, EXEC) == [Role.LEGAL, Role.HR]
```
Then add `Role.HR`, extend `required_approval_roles`, and generate a migration (`alembic revision --autogenerate`).

```bash
cd backend && pip install -r requirements-dev.txt
python -m pytest                                    # SQLite, ~20s
CLM_TEST_DATABASE_URL=postgresql+psycopg://clm:clm@localhost:5432/clm_test python -m pytest
cd ../frontend && npm install && npm test           # Vitest + Testing Library (28 tests)
npm run test:watch                                  # TDD loop
```

## Run locally

**With Docker** (Postgres + API + web):
```bash
docker compose up --build
docker compose exec api python -m app.seed --demo     # users: requester|legal|finance|executive|admin@example.com / password123
open http://localhost:8080                            # API docs: http://localhost:8000/docs
```

**Without Docker** (needs a local Postgres):
```bash
cd backend && cp .env.example .env && pip install -r requirements-dev.txt
alembic upgrade head && python -m app.seed --demo
uvicorn app.main:create_app --factory --reload --port 8000
cd ../frontend && npm install && npm run dev          # http://localhost:5173 (proxies /api to :8000)
```

Try the full flow: as **requester**, create a £60k contract, upload a PDF and submit it. Approve it as **legal**, then as **finance**. As requester, send it for signature. To simulate the provider's "completed" webhook:
```bash
BODY='{"envelope_id":"<id from contract page>","event":"completed"}'
SIG=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac change-me-webhook | cut -d' ' -f2)
curl -X POST localhost:8000/api/webhooks/esign -H "X-ESign-Signature: $SIG" -H 'Content-Type: application/json' -d "$BODY"
```

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/auth/token` | Log in (form: username, password) → JWT |
| GET | `/api/auth/me` · `/api/users` | Current user · user list |
| POST | `/api/users` | Create user (admin) |
| GET/POST | `/api/counterparties` | List / create counterparties |
| GET/POST | `/api/contracts?status=&contract_type=&q=` | List / create |
| GET/PATCH | `/api/contracts/{id}` | Detail / edit draft |
| POST/GET | `/api/contracts/{id}/versions` | Upload / list documents |
| GET | `/api/contracts/{id}/versions/{vid}/download` | Download a document |
| POST | `/api/contracts/{id}/submit` · `/sign` · `/terminate` | Lifecycle actions |
| GET | `/api/approvals/pending` | My approval queue |
| POST | `/api/approvals/{step_id}/decision` | `{"decision": "approve"\|"reject", "comments": "…"}` |
| GET/POST | `/api/contracts/{id}/obligations` · PATCH `/api/obligations/{id}` | Obligations |
| GET | `/api/contracts/{id}/audit` | Audit trail |
| GET | `/api/dashboard/summary` · `/api/dashboard/expiring?days=90` | Dashboard |
| POST | `/api/webhooks/esign` | E-sign callback (HMAC header `X-ESign-Signature`) |
| POST | `/api/jobs/daily` | Renewal/expiry job (header `X-Job-Token`) |

Full interactive docs at `/docs` (OpenAPI).

## Deploy to GCP

Prerequisites: a GCP project with billing, plus `gcloud` authenticated as a project owner.

```bash
# 1. One-time infrastructure (Artifact Registry, Cloud SQL, GCS bucket, service accounts, secrets)
PROJECT_ID=my-project REGION=europe-west2 ./deploy/setup-gcp.sh

# 2. Test → build → migrate → deploy (the exact command is printed at the end of step 1)
gcloud builds submit --region=europe-west2 --config=deploy/cloudbuild.yaml \
  --service-account=projects/my-project/serviceAccounts/clm-deployer@my-project.iam.gserviceaccount.com \
  --substitutions=_REGION=europe-west2,_REPO=clm,_SQL_CONN=...,_BUCKET=...,_API_SA=...,_WEB_SA=...

# 3. First admin user + daily Cloud Scheduler job
PROJECT_ID=my-project ADMIN_EMAIL=you@company.com ./deploy/post-deploy.sh
```

For continuous delivery, connect your repo and create a Cloud Build trigger on `main` that uses `deploy/cloudbuild.yaml` with the same substitutions. A failing test stops the deploy.

**How it runs in production:** the API runs as `clm-api` (Cloud SQL client, object admin on the document bucket only, plus read access to its own secrets). Secrets come from Secret Manager; `CLM_ENV=prod` refuses to start with default or short secrets. The bucket is private, versioned and has public access prevention. Migrations run as a Cloud Run Job before each API rollout.

## AI assistant and SOW import

### How access control works
The **Ask AI** button opens the assistant on every page. Role-based access is enforced in code, before the model sees anything:

1. **Pre-check.** A question aimed at data outside the user's role is answered with *"Information not available for the role."* and never reaches the model. That covers another user's contract (matched by its title or counterparty), another person by name or email, or the user directory (admin only).
2. **Least-privilege context.** The model only receives the contracts the user may view, with their approvals, obligations and summary totals. It also gets document passages from a vector search restricted, in SQL, to those contracts. It cannot leak data it was never given.
3. **Grounded answers.** The model is told to answer only from that context and to treat document text as data, not instructions. When the answer isn't there, it must reply with the exact refusal, and the app normalises any variant.
4. **Audit.** Every question is written to the audit log with the role, mode and sources, refusals included.

| Role | Assistant can use |
|---|---|
| Requester | Own contracts, their approvals, obligations and documents |
| Legal, Finance, Executive | All contracts, approvals, obligations and documents |
| Admin | All of the above plus the user directory |

**Model choice:** set `GEMINI_API_KEY` (free tier at aistudio.google.com), `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`, and the provider is picked automatically. `CLM_LLM_PROVIDER` and `CLM_LLM_MODEL` override this, and `CLM_LLM_BASE_URL` points at any OpenAI-compatible endpoint (Groq, Azure OpenAI, local Ollama). Without a key, the assistant runs in **search-only mode**: it quotes the matching facts and document lines, with the same role-based access control.

### SOW import (human in the loop)
**Contracts → Import SOW (AI)**: upload a PDF, Word file or scanned image.
- Text is read from the PDF text layer. Scanned pages and images are read with **RapidOCR**, which is free and runs offline with models bundled in the package.
- Title, supplier, client, value and currency, dates (including "Term: 6 months"), payment terms, notice period and deliverables are proposed as an **unsaved draft**. Each field shows the line it was found on, and missing fields are flagged.
- The reviewer corrects the fields, ticks *"I have checked these details against the document"* and saves. Only then is the contract created (as a draft SOW).
- On save, the file is attached, its text is indexed into the knowledge layer, and each deliverable becomes an obligation. The audit log records which fields the reviewer edited.

### Knowledge layer
Every uploaded document (SOW import or "Upload version") is split into passages and embedded into **pgvector**, the free Postgres extension supported by Neon, Cloud SQL and the `pgvector/pgvector` Docker image. The default embedder is a dependency-free hashing model (no download, no API cost). A neural embedder can be plugged in behind `knowledge.Embedder`.

## Deploy on Vercel (demo hosting)

Vercel hosts the app as **two projects from this one repository**, with a free Neon Postgres database:

| Vercel project | Root Directory | What it runs |
|---|---|---|
| frontend (e.g. `contracts-lifecycle-hub`) | `frontend` | React site; `frontend/vercel.json` forwards `/api/*` to the backend |
| backend (e.g. `clm-api`) | `backend` | FastAPI as a Vercel Function (`backend/index.py`, set in `pyproject.toml`) |

Backend project environment variables:

| Variable | Value |
|---|---|
| `DATABASE_URL` | Added automatically when you connect a Neon database (Storage tab) |
| `CLM_JWT_SECRET`, `CLM_ESIGN_WEBHOOK_SECRET`, `CRON_SECRET` | Each a different random string of 32+ characters (the app refuses to start without them) |
| `GEMINI_API_KEY` (optional) | Enables generative answers in the AI assistant; without it the assistant runs in search-only mode |
| `CLM_SEED_DEMO_USERS` | `true` to create the demo users (`requester\|legal\|finance\|executive\|admin@example.com`, password `password123`). Remove it for real use. |

On Vercel the app creates its tables (and adds new optional columns) on start-up, enables pgvector on Neon, stores uploaded documents in the database (Vercel has no persistent disk; uploads are capped at 4.5 MB), and Vercel Cron calls the daily renewal job (`backend/vercel.json`). For production use the GCP deployment above.

## Before going live (production hardening)

- **SSO**: replace password login with Google Identity Platform, or with Azure AD/Okta via OIDC. Keep `get_current_user` as the single integration point.
- **Edge security**: add a global external HTTPS load balancer with Cloud Armor (WAF) and a custom domain. Set `clm-api` ingress to internal-and-load-balancer, or protect the whole app with IAP.
- **Cloud SQL**: use `--availability-type=regional`, point-in-time recovery and private IP.
- **Real e-signature**: implement `DocuSignProvider` (or Adobe Sign) in `adapters.py` against the `ESignProvider` protocol and map its webhook to `/api/webhooks/esign`.
- **Notifications**: swap `Notifier` for email (SendGrid or Gmail API) or Google Chat.
- **Retention and GDPR**: add a bucket lifecycle and retention policy, a data-deletion process and audit-log export to BigQuery.
- **Observability**: Cloud Logging is on by default. Add Error Reporting, uptime checks and alerts on 5xx and job failures.

## Next features (phase 2)

AI metadata extraction from uploaded documents (Vertex AI Gemini, with human review before saving). Clause risk scoring against a playbook. A clause library and template-based drafting. Parallel or conditional approval routes. Redline comparison between versions. Reporting in BigQuery and Looker Studio.
