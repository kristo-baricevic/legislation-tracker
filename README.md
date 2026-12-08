# Legislation Tracker

The Django API ingests Congress.gov bills and builds cited, deterministic reader briefs. The Next.js client displays bills, related legislation, votes and representative research. Signed-in readers can confirm an optional AI enhancement using their configured provider. Compatible published readers can be shared.

## Table of contents

| Guide | Start here to understand |
| --- | --- |
| [Bill ingestion](legislation-tracker-backend/apps/ingestion/README.md) | Discovery cursors, metadata updates, document storage and downstream work |
| [Queues and worker management](docs/worker-management/README.md) | Dispatch, concurrency, leases, retries and backlog diagnosis |
| [NLP before enhancement](legislation-tracker-backend/apps/legislation/extraction/README.md) | How source text becomes claims, evidence spans, topics and a reader contract |
| [Bill enhancement pipeline](docs/bill-enhancement/README.md) | Claim reader, estimates, evidence audits and publication |
| [Bill look-alikes](docs/bill-matching/README.md) | Whole-bill overlap, shared provisions and official CRS relationships |
| [Dashboard recommendations](docs/recommendations/README.md) | How follows and topic overlap rank bills and representatives |
| [Representative research](legislation-tracker-backend/apps/research/README.md) | Profile sources, campaign collection, snapshots and history jobs |
| [Research normalization](legislation-tracker-backend/apps/campaign_finance/README.md) | Candidate confirmation, donor identity and financial record classification |

### Application features

| Feature | How it works |
| --- | --- |
| [Bill search and tracking](legislation-tracker-client/README.md#bill-search-and-tracking) | Filter and sort the bill list, follow a bill, and reopen a filtered view. See also [account and tracking APIs](legislation-tracker-backend/apps/accounts/README.md). |
| [Bill reader, documents and history](legislation-tracker-client/README.md#documents-versions-and-history) | Move from a cited explanation to the source, compare versions and inspect [recorded changes](legislation-tracker-backend/apps/changelog/README.md). |
| [Representatives, committees, topics and votes](legislation-tracker-client/README.md#representatives-committees-topics-and-votes) | Find a committee from a member profile, browse bills by topic, or compare two voting records. See also the [Congress data model](legislation-tracker-backend/apps/congress/README.md). |
| [Browser extension](legislation-tracker-extension/README.md) | Match the active article to bills and topics, then open or track a result. |

[Docker setup](#run-the-complete-app-in-docker) · [Local development](#run-everything-locally-no-docker) · [Operations and further reading](#more-documentation)

---

## Run the complete app in Docker

From this repository root, copy `.env.docker.example` to `.env.docker` and fill in
the required Congress API key, FEC API key, and Django secret. Then run:

```bash
./scripts/docker-up.sh
```

Open http://localhost:13000. This starts PostgreSQL, Redis, MinIO document storage,
the API, frontend, Celery workers, and Celery Beat scheduler. Configuration checks
and migrations must succeed before the app and workers start. Configuration is
shared by every backend service.
The backend-directory Compose file is **dependencies only**, not an app launcher.

Ingestion queues are grouped into three workload-aligned worker pools:
- `worker` (`LOCAL_WORK_CONCURRENCY`, default `2`): `celery`, `metadata_contract`, `topic_update`, `search_index`
- `ingestion-api-worker` (`INGESTION_API_CONCURRENCY`, default `4`): `bill`, `bill_versions`, `bill_votes`, `bill_relationships`, `representative_detail`, `roll_call_vote`, `committee_roster`, `discovery`, `vote_discovery`
- `ingestion-heavy-worker` (`INGESTION_HEAVY_CONCURRENCY`, default `2`, `--max-tasks-per-child=50`): `document_download`, `document_contract`

User-facing workloads stay isolated in dedicated pools: `similarity-worker` (`SIMILARITY_WORK_CONCURRENCY`, default `6`), `research-worker` (`RESEARCH_WORK_CONCURRENCY`, default `2`), and `enhancement-worker` (`ENHANCEMENT_WORK_CONCURRENCY`, default `2`).
Each ingestion stage admits at most two dispatched/running durable jobs by
default (`INGESTION_STAGE_IN_FLIGHT`); a backlog in one stage cannot fill
another stage's slots.

For an existing installation, set `EXISTING_VOLUMES=true` and the volume names in `.env.docker` to the
existing volumes **before starting**. Stop the old app workers, scheduler, and
database/storage containers first; never run two PostgreSQL servers against the
same volume or two schedulers against the same queue. Do not use `down -v`.
Stop this stack with `docker compose --env-file .env.docker down`;
named volumes remain intact.

Create a timestamped backup of PostgreSQL, MinIO document storage, and `.env.docker`
(with optional AES-256 encryption via `BACKUP_PASSPHRASE`) using:

```bash
./scripts/docker-backup.sh
```

For production deployments, `docker-compose.production.yml` uses S3-compatible
object storage (`USE_LOCAL_DOCUMENT_STORAGE=False`) and optionally includes MinIO
under the `self-hosted-storage` profile (`--profile self-hosted-storage`).

Enhancement workers start automatically. Explicitly set enhancement enablement
in `.env.docker`, preserving the existing app's setting. Enabling it requires the encryption
key ring and active key ID; restore the original keys when reusing a database.
The startup command rejects incomplete enhancement configuration. It does not
create replacement encryption keys or automatically launch paid enhancements.

Startup regression tests:
`python3 -m unittest discover -s scripts -p 'test_*.py'`.
Run after building the backend image. These also check installed runtime
dependencies and portrait processing without network or database access.
Set `BACKEND_TEST_IMAGE` to test a separately tagged backend image.

## Run everything locally (no Docker)

Use this path if you have **PostgreSQL** and **Redis** installed on your machine (Homebrew, apt, or postgres.org — not Docker containers).

### What to install first

| Piece            | Role                                                     |
| ---------------- | -------------------------------------------------------- |
| **Python 3.12**  | Backend and production dependency lock                   |
| **PostgreSQL**   | Main database                                            |
| **Redis**        | Celery queue (ingestion, downloads, contract generation) |
| **Node.js 22**   | Frontend                                                 |
| **pnpm 11**      | Frontend package manager (version pinned in `package.json`) |

---

### 1. PostgreSQL (local)

Create the DB user and database once (same names as `.env.example`):

```bash
psql postgres
```

In `psql`:

```sql
CREATE USER legislation WITH PASSWORD 'legislation' CREATEDB;
CREATE DATABASE legislation OWNER legislation;
\q
```

Or run the helper (from the backend folder, with `psql` on your PATH):

```bash
cd legislation-tracker-backend
bash scripts/setup-postgres-local.sh
```

**macOS (Homebrew) example:** `brew install postgresql@16` and `brew services start postgresql@16`, then add the `bin` directory to your `PATH` if the installer suggests it.

---

### 2. Redis (local)

**macOS:** `brew install redis && brew services start redis`  
**Linux:** `sudo apt install redis-server && sudo systemctl start redis` (or your distro’s equivalent)

Redis should listen on **localhost:6379** (matches `REDIS_URL` in `.env.example`).

---

### 3. Backend environment and database

```bash
cd legislation-tracker-backend
cp .env.example .env
```

Edit **`.env`** (in this folder, next to `manage.py`):

- Set **`DJANGO_SECRET_KEY`** to a long random string (required).
- Optionally set **`CONGRESS_API_KEY`** for live ingestion ([api.congress.gov](https://api.congress.gov)).

Keep **`DATABASE_URL=postgres://legislation:legislation@localhost:5432/legislation`** if you used the user/database above.  
Keep **`REDIS_URL=redis://localhost:6379/0`** if Redis is local on the default port.

**Document storage without MinIO:** add to `.env` so PDFs go to disk under `local_media/`:

```bash
USE_LOCAL_DOCUMENT_STORAGE=True
```

Then:

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements/dev.txt
python manage.py migrate
python manage.py createsuperuser   # optional — for /admin/
python manage.py runserver
```

API: **http://127.0.0.1:8000/** — admin at `/admin/`, auth under `/api/auth/`.

---

### 4. Celery (ingestion, scheduled polls, file downloads, contracts)

Background work needs **Redis**, five workers and a scheduler, each in its own terminal (same venv, same `legislation-tracker-backend` directory):

**Workers — one command per terminal**

```bash
cd legislation-tracker-backend
source .venv/bin/activate
celery -A config worker -Q celery -l info
# Separate terminal: consume ingestion stages and discovery queues.
celery -A config worker -Q bill,bill_versions,bill_votes,bill_relationships,document_download,document_contract,metadata_contract,topic_update,search_index,representative_detail,roll_call_vote,committee_roster,discovery,vote_discovery --concurrency=1 --prefetch-multiplier=1 -n ingestion@%h -l info
# Separate terminals: user-requested work must not wait behind ingestion.
celery -A config worker -Q enhancements --concurrency=1 --prefetch-multiplier=1 -n enhancements@%h -l info
celery -A config worker -Q research --concurrency=1 --prefetch-multiplier=1 -n research@%h -l info
celery -A config worker -Q similarity --concurrency=1 --prefetch-multiplier=1 -n similarity@%h -l info
```

For local development, the ingestion worker above consumes the stage queues together.
The `celery` worker coordinates jobs but does not consume those queues. Use the
Docker Compose setup for workload-isolated worker pools.

**Separate terminal — beat (scheduler)**

```bash
cd legislation-tracker-backend
source .venv/bin/activate
celery -A config beat -l info
```

The Django app alone will run without Celery; **polling Congress, downloading documents, and generating contracts** only run when the worker (and usually Beat) are up.

Compose enables the `2.1-legal-nlp` writer. For the same deterministic reader output in a native installation, set `LEGAL_NLP_V21_WRITE_ENABLED=True` in the backend environment. See the [extraction guide](legislation-tracker-backend/apps/legislation/extraction/README.md).

---

### 5. Frontend (Next.js)

```bash
cd legislation-tracker-client
corepack enable
pnpm install --frozen-lockfile
pnpm dev
```

App: **http://localhost:3000**

The client expects the API at **http://localhost:8000** by default. To change that, set **`NEXT_PUBLIC_API_URL`** in `legislation-tracker-client/.env.local`.

### Optional user-owned AI enhancements

Generating an enhancement requires a signed-in user and an eligible federal bill. Published readers are public. Enhancement is disabled by default. Users save and validate their own provider key under `/settings`, then
explicitly confirm a bounded request from an eligible bill page. Results include
server-owned cited-source text and paginated private history; they never modify
the deterministic contract or trigger automatically during ingestion.

See the [bill enhancement pipeline](docs/bill-enhancement/README.md) for request
planning, claim extraction and audit, publication, and recovery.

Enabling the feature requires a dedicated Fernet key ring, the Django API,
Celery worker and Beat processes, secure production transport, and explicit
provider configuration. See the
**[AI enhancement guide](legislation-tracker-backend/docs/LLM_ENHANCEMENTS.md)**
for behavior and APIs, and
**[production operations](legislation-tracker-backend/docs/PRODUCTION_OPERATIONS.md)**
for rollout and key-rotation instructions.

---

### Quick reference

| Service      | URL                          |
| ------------ | ---------------------------- |
| Next.js app  | http://localhost:3000        |
| Django API   | http://127.0.0.1:8000        |
| Django admin | http://127.0.0.1:8000/admin/ |

---

## More documentation

Before opening a pull request, run the complete local verification gate from
the repository root:

```bash
./scripts/check-local.sh
```

It runs backend checks/tests/lint/dependency audit, frontend tests/typecheck/
lint/audit/production build, and the extension test and syntax checks. GitHub
Actions remain intentionally deferred.

- **Backend detail:** [legislation-tracker-backend/README.md](legislation-tracker-backend/README.md) (includes Docker-based Postgres/Redis/MinIO if you prefer that later.)
- **Deterministic bill briefs and rollout:** [legislation-tracker-backend/docs/PHASE_5_CONTRACT.md](legislation-tracker-backend/docs/PHASE_5_CONTRACT.md)
- **User-owned AI enhancements:** [legislation-tracker-backend/docs/LLM_ENHANCEMENTS.md](legislation-tracker-backend/docs/LLM_ENHANCEMENTS.md)
- **Production operations:** [legislation-tracker-backend/docs/PRODUCTION_OPERATIONS.md](legislation-tracker-backend/docs/PRODUCTION_OPERATIONS.md)
- **Build phases / checklist:** [BACKEND_BUILD_STEPS.md](BACKEND_BUILD_STEPS.md)
- **Architecture:** [BACKEND_PLAN.md](BACKEND_PLAN.md), [ARCHITECTURE_ELI5.md](ARCHITECTURE_ELI5.md)
