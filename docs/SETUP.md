# Local setup, deployment and operation

Use Docker to try Graider; use a source checkout for development. [.env.example](../.env.example) documents every environment variable with consistent quoted values and comments. Keep credentials in ignored dotenv files or hosting settings.

## Run locally with Docker

Requires Docker Desktop. The published image includes the frontend, Django, Gunicorn and AI worker; Python/Node and a repository checkout are unnecessary.

```sh
mkdir graider-demo
cd graider-demo
curl -fsSL https://raw.githubusercontent.com/saumyajain1/graider/main/compose.yaml -o compose.yaml
curl -fsSL https://raw.githubusercontent.com/saumyajain1/graider/main/.env.example -o .env
```

Set a unique `DJANGO_SECRET_KEY` in `.env`. For AI, configure the [selected providers](#ai-providers). Manual workflows work without either key. Keep database/storage credentials blank for local use.

```sh
docker compose up -d
```

Open [localhost:8000](http://localhost:8000). Compose uses SQLite and persistent upload/database volumes and starts web/worker automatically. SQLite runs AI steps sequentially. `docker compose down` stops containers while retaining data; `docker compose down --volumes` deletes those volumes. Inspect output with `docker compose logs -f graider`.

Update with `docker compose pull` and `docker compose up -d`. `GRAIDER_IMAGE_TAG=latest` selects the released image; `sha-<commit>` selects an exact release. Published images support Intel/AMD and Apple Silicon and can lag an unreleased source checkout. To test this checkout locally, run `docker build -t saumyaj1/graider:local .` and set `GRAIDER_IMAGE_TAG="local"` before starting Compose.

## Develop from source

Use Python 3.11 and Node.js 24:

```sh
git clone https://github.com/saumyajain1/graider.git
cd graider
cp .env.example .env
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt -c backend/requirements.lock
npm ci --prefix frontend
```

Set a unique secret and optional AI provider keys. Keep `DATABASE_URL` and storage credentials empty for SQLite/local files. Use three terminals, activating the virtual environment in each Python terminal:

```sh
# Terminal 1: HTTP API
python backend/manage.py migrate
python backend/manage.py runserver 127.0.0.1:8000
```

```sh
# Terminal 2: AI worker, with the same root .env as Django
python backend/manage.py run_ai_worker
```

```sh
# Terminal 3: frontend
npm run dev --prefix frontend
```

Open [localhost:5173](http://localhost:5173). Vite proxies `/api` and `/accounts` to Django. Use PostgreSQL via `DATABASE_URL` to exercise concurrent jobs; SQLite intentionally executes one AI step at a time. Separate local app instances require distinct `GRAIDER_AI_WAKE_SOCKET` paths, ports and databases.

Install quality dependencies and run checks from the repository root:

```sh
python -m pip install -r backend/requirements-dev.txt
npm ci
python -m pip check
make check
npm run test --prefix frontend
npm run build --prefix frontend
```

`npm run format` applies formatting. Docker must run for Dockerfile/workflow linters. Run backend tests against local SQLite without cloud credentials:

```sh
export PYTHON_DOTENV_DISABLED=1 DJANGO_DEBUG=true DJANGO_SECRET_KEY=local-disposable-tests
export AWS_ENDPOINT_URL_S3= AWS_ACCESS_KEY_ID= AWS_SECRET_ACCESS_KEY= OPENAI_API_KEY= ANTHROPIC_API_KEY=
export RUN_DIR="$(mktemp -d)"
export GRAIDER_AI_WAKE_SOCKET="$RUN_DIR/jobs.sock"
cd backend
DATABASE_URL= python manage.py test --noinput
export DATABASE_URL="${TEST_DATABASE_URL:?Set TEST_DATABASE_URL to a disposable local PostgreSQL database}"
python manage.py test --noinput
python manage.py makemigrations --check --dry-run
python manage.py spectacular --validate --fail-on-warn --file "$RUN_DIR/openapi.yaml"
```

Run both databases. SQLite skips the row-lock and concurrency cases. Use a local PostgreSQL role that can create test databases. Never point verification at a deployment. The [historical benchmarks](BENCHMARKS.md#reproduction) retain their original measurements. To reproduce the process checks now, run `python manage.py test apps.ai_jobs.tests.test_processes --noinput` from `backend/`. Other per-app labels also use `tests.test_*`. The [route contract](../backend/config/tests/test_routes.py) checks generated methods against Django discovery.

## Deploy on Render## Deploy on Render

The supplied [render.yaml](../render.yaml) describes the service. For manual setup:

1. Prepare a Neon PostgreSQL database and private `uploads` bucket on the same branch. The supplied configuration uses AWS US East 2 (Ohio).
2. In Render choose **New → Web Service → Existing Image** and enter `docker.io/saumyaj1/graider:latest`. Choose the Free instance for the demo, Ohio region and health check `/health/`. Leave the Docker command override empty.
3. Add production environment values below. **Add from .env** can import a dotenv file, but replace local-development values first. Do not upload credentials to the repository.
4. Deploy. Startup applies migrations and checks settings, then supervises Gunicorn and the AI worker. Use the current schema or an empty database for this release. Routine startup never resets the database.
5. Check `/health/`, login and a sample AI action. A successful HTTP health check does not prove worker readiness: AI admission returns `503` if the worker is unavailable. Verify progress, complete student publication and saved-job recovery after restart.

Render's [prebuilt-image documentation](https://render.com/docs/deploying-an-image) explains service creation and deploy hooks. Updating a registry tag alone does not redeploy an image-backed service; the configured GitHub workflow calls the hook. Its [free-service limitations](https://render.com/docs/free) include sleep and an ephemeral filesystem. Database/files live in Neon; work stops during sleep and resumes after incoming traffic wakes the service.

| Setting                                                                      | Production value                                                                                          |
| ---------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `DJANGO_DEBUG`                                                               | `false`                                                                                                   |
| `DJANGO_SECRET_KEY`                                                          | Unique random secret, at least 50 characters                                                              |
| `DJANGO_ALLOWED_HOSTS`                                                       | Empty on Render if using its automatically detected hostname; list custom hostnames explicitly            |
| `DATABASE_URL`                                                               | Neon PostgreSQL URL with required TLS, including `sslmode=require`                                        |
| `AWS_ENDPOINT_URL_S3`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`          | Neon Object Storage endpoint and credentials                                                              |
| `AWS_REGION`, `NEON_STORAGE_BUCKET`                                          | `us-east-2`, `uploads`                                                                                    |
| `GRAIDER_AI_JOBS_ENABLED`                                                    | `true`                                                                                                    |
| `GRAIDER_AI_CONCURRENCY`, `GRAIDER_AI_STUDENT_CONCURRENCY`                   | `10`, `10`; tested for ten-student demo batches.                                                          |
| `GRAIDER_AI_SCAN_SECONDS`                                                    | `2`                                                                                                       |
| `GRAIDER_USER_AI_REQUESTS_PER_MINUTE`                                        | `120`; token budgets remain unchanged.                                                                    |
| `GUNICORN_WORKERS`, `GUNICORN_THREADS`                                       | `1`, `4`                                                                                                  |
| `GRAIDER_AI_METRICS`                                                         | `false`; optionally enable numeric AI timing/resource logs. Prompts, answers and credentials are omitted. |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`                                        | Supply a dedicated key for each selected provider                                                         |
| `FRONTEND_URL`, `DJANGO_CORS_ALLOWED_ORIGINS`, `DJANGO_CSRF_TRUSTED_ORIGINS` | Empty for a single-origin deployment                                                                      |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`                                   | Optional matching production Google client                                                                |
| `BREVO_API_KEY`, `GRAIDER_FROM_EMAIL`                                        | Optional verified email configuration for password recovery                                               |

Other settings retain the defaults in `.env.example`. Existing explicit environment values override code defaults. The `AWS_` names belong to the S3-compatible client; use Neon credentials rather than AWS credentials. Keep the bucket private.

## AI providers

The default is OpenAI. Set only the keys needed for the tasks you run. A mixed deployment needs both keys. Configure the web service and worker together and restart both. To use Claude for every task, set

```dotenv
GRAIDER_AI_PROFILE="claude_primary"
```

| Profile          | API model ID                                                                        | Key                 | LangChain integration                                                              |
| ---------------- | ----------------------------------------------------------------------------------- | ------------------- | ---------------------------------------------------------------------------------- |
| `openai_primary` | [`gpt-6-luna`](https://developers.openai.com/api/docs/models/gpt-6-luna)            | `OPENAI_API_KEY`    | [ChatOpenAI](https://docs.langchain.com/oss/python/integrations/chat/openai)       |
| `openai_mini`    | [`gpt-5.4-mini`](https://developers.openai.com/api/docs/models/gpt-5.4-mini)        | `OPENAI_API_KEY`    | ChatOpenAI                                                                         |
| `claude_primary` | [`claude-haiku-5-5`](https://platform.claude.com/docs/en/models/haiku-5-5/overview) | `ANTHROPIC_API_KEY` | [ChatAnthropic](https://docs.langchain.com/oss/python/integrations/chat/anthropic) |

[The task table](../backend/config/ai_config.py) sets prompt versions, effort, timeouts, output limits and optional profile overrides. The [prompt registry](../backend/ai/prompts.py) pairs each version with its schema. Extraction uses low effort. Mapping, reference answers, rubric generation and scoring use medium. Both primary models support these choices. Thinking consumes output tokens, so monitor truncation and usage on representative work before raising caps. The global `GRAIDER_MAX_OUTPUT_TOKENS` can lower any task allowance.

For a single exception, set `GRAIDER_AI_SUBMISSION_GRADING_PROFILE=openai_primary` alongside the Claude setting above. The prefix `GRAIDER_AI_<OPERATION>_` accepts `PROFILE`, `REASONING_EFFORT`, `PROMPT_VERSION`, `OUTPUT_TOKENS` and `TIMEOUT_SECONDS`. Operations are `QUESTION_GENERATION`, `REFERENCE_ANSWER`, `RUBRIC_GENERATION`, `ANSWER_MAPPING` and `SUBMISSION_GRADING`. Task environment profiles win over task source profiles, then the deployment environment profile. Without a named override, legacy OpenAI model variables still apply. For OpenAI, task effort and timeout overrides take precedence over legacy effort and timeout variables, then source defaults. Claude ignores all OpenAI variables. Graider permits low and medium for Haiku and retains the wider OpenAI effort range for compatibility.

**Upgrading**. Remove obsolete `OPENAI_*_MODEL`, `OPENAI_*_REASONING_EFFORT` and `OPENAI_TIMEOUT_SECONDS` values from each environment to inherit source defaults. In particular, older environments set extraction to medium and mapping to low. Check the actual Render service environment even after updating the Blueprint. [render.yaml](../render.yaml) configures infrastructure and production overrides. [.env.example](../.env.example) is a local template. A private `.env.render` file has no automatic deployment effect. Import reviewed production settings through the Render dashboard if needed. Keep private files out of Git.

The worker prepares configured clients with available credentials before accepting jobs. Credentials, model and timeout distinguish clients. Each call supplies its own effort, output cap, schema and input. This reuses connections without reusing answers. Startup sends no provider requests. The web process does not need to load either SDK. Run [the capacity script](../scripts/check_ai_job_capacity.py) with `--provider openai` or `--provider claude` for separate simulated runs. Use `--grading-only` to report startup separately and omit `--warm-start` to constrain startup as well as grading. The script intercepts SDK HTTP traffic locally and measures application overhead with artificial delays. It cannot compare model speed or quality.

Each step makes one structured request per attempt. [OpenAI Responses](https://developers.openai.com/api/docs/guides/your-data) uses `store=false`. [Claude Messages](https://platform.claude.com/docs/en/build-with-claude/structured-outputs) uses native JSON schema output. Both accept inline files for extraction and matching. Check [OpenAI file limits](https://developers.openai.com/api/docs/guides/file-inputs) and [Claude PDF limits](https://platform.claude.com/docs/en/build-with-claude/pdf-support) before changing local limits. Graider additionally caps AI reads at 49,000,000 bytes. These settings do not guarantee deletion or zero provider retention. Verify your agreements before sending work. The test suite simulates HTTP responses and does not verify access to live models.

For mapping, grading and regrading, Graider marks a shared prefix ending after the question list or rubric. Student text and submission PDFs follow the marker. [GPT-6 Luna](https://developers.openai.com/api/docs/guides/prompt-caching) uses explicit-only mode with the default 30-minute lifetime. [Claude](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) uses a five-minute ephemeral breakpoint. GPT-5.4 mini retains provider-managed implicit caching. Providers determine eligibility. Cache writes can cost more than ordinary input, and simultaneous requests may miss the cache. Inspect `LLMUsage.details` for `cache_read` and `cache_creation` when reported. Both are subsets of input tokens. LangChain response caching stays off. Simulated HTTP tests verify the payloads and accounting only. Check live usage before claiming savings.

A new action, including regrading an existing answer, uses the current settings. Retry or resume keeps the admitted job's provider, model and prompt. Keep old credentials available until pending work drains. Saved responses from Chat Completions can still publish without another request. Remaining supported OpenAI steps run through Responses. Unsupported jobs pause for cancellation and a fresh request. Before rolling back, drain or cancel Claude jobs and back up the database. Reversing grading migration 0003 drops the new per-request details.

### Assignment grading preferences

Back up the database and stop old writers before applying `assignments.0002_grading_preferences`. It initializes missing preferences once using the exact old description as grading instructions. Cosmetic whitespace edits retain the original text to preserve historical grade fingerprints. The description remains intact. Deploy web and worker together. New grades use scoring prompt v4. Existing v3 jobs retain their recipe and published v3 grades can show a prompt-change warning. No grades are regenerated automatically.

To roll back, stop admission, drain or cancel v4 jobs and export preferences before reversing to `assignments 0001`. Reversal drops the preference data and version. Old code reads descriptions as instructions again. Reapplying the migration cannot recover edits made to the separate preferences.

Read `GET /api/assignments/{id}` and send only changed preferences in a JSON PATCH to the same URL. For example, if the returned version is 1, send the following body.

```json
{
  "preferences_version": 1,
  "grading_preferences": { "mode": "strict", "policies": ["require_units"] }
}
```

Use the returned version for the next edit. On HTTP 409 (`stale_preferences`), reload and reconcile changes before resubmitting. Omitted settings are preserved. The policies array replaces the selection as a whole. Order is irrelevant and duplicates are rejected. Grading instructions allow 4,000 characters and feedback instructions 2,000. Longer migrated instructions survive unrelated edits. See the generated API schema for choices and [Grading](GRADING.md) for policy effects.

### Saved answer upgrade

Stop old web and worker processes and back up the database before applying `grading.0004_answer_issues` and `grading.0005_drop_mapping_confidence`. Deploy the corresponding frontend, backend and worker together. Refresh open tabs. Existing mixed reasons move to `extraction_issue` and `mapping_issue` starts empty. A legacy number cannot establish a placement problem. Existing answers start at revision 1. Where old corrections left a status inconsistent with the saved text, the migration reconciles it while retaining the concern.

New mapping uses prompt v4 and `mapping.v2`. The worker also understands prompt v3 and `mapping.v1` for admitted work. Grading checkpoint v5 stores the expanded saved answer contract. Earlier v4 jobs can finish using their original input checks. New jobs use the configured prompts.

For rollback, stop admission, drain or cancel new jobs and export both issues and revisions first. Reversing to `grading 0003` removes the new mapping issue and revision fields. Restore from backup for exact recovery. Migration 0005 drops the obsolete numerical mapping confidence column. Reversing 0005 recreates an empty column and cannot restore the discarded values.

## Google sign-in and account administration

Google login is optional; password accounts work without it. In [Google Auth Platform](https://console.cloud.google.com/auth/overview), configure branding, an External audience and a Web application client. Request only `openid`, email and profile identity scopes. Separate development/production clients or projects keep callbacks and secrets distinct. Google's [OIDC documentation](https://developers.google.com/identity/openid-connect/openid-connect) describes the identity protocol.

Register the exact callback for each browser origin you use:

| Environment                | Authorized redirect URI                                             |
| -------------------------- | ------------------------------------------------------------------- |
| Docker                     | `http://localhost:8000/accounts/google/login/callback/`             |
| Source frontend            | `http://localhost:5173/accounts/google/login/callback/`             |
| Source Django/admin origin | `http://127.0.0.1:8000/accounts/google/login/callback/`             |
| Current hosted demo        | `https://graider-xt2w.onrender.com/accounts/google/login/callback/` |

For a different host, replace the origin and retain `/accounts/google/login/callback/`. `localhost` and `127.0.0.1` have different cookies and require separate registrations. Use a consistent hostname throughout a login flow.

Set both `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in the environment and restart. In production branding, use the service's `/about/` homepage and `/privacy/` policy; complete required branding fields and publish the external audience for general sign-in. Missing credentials disable Google login.

New users can register/sign in with Google. Existing password users sign in first, then choose **Profile → Manage account → Connect Google**. Matching emails alone never merge accounts. Disconnecting requires a confirmed password; Google-only users need mailbox recovery to establish one first. Name/password edits preserve assignments and grades.

Admin is at `/admin/` on the Django/service origin (port 8000 for source development). Create an initial staff administrator inside the backend/container:

```sh
python backend/manage.py createsuperuser
# Docker alternative:
docker compose exec graider python manage.py createsuperuser
```

Admin Google sign-in requires an active, existing staff account with Google already connected and a callback registered for that admin origin. It cannot register accounts, link by matching email or grant staff permissions.

## Password recovery

Render's free service blocks SMTP ports, so Graider uses [Brevo's HTTPS transactional API](https://developers.brevo.com/reference/send-transac-email). Activate a Brevo account, verify a sender and create an API key rather than an SMTP key. Provider account/delivery limits apply; no fixed free allowance is assumed here.

Set `BREVO_API_KEY` and `GRAIDER_FROM_EMAIL="Graider <your-verified-sender@example.com>"`, then restart/redeploy. Request a reset from **Forgot your password?** and check delivery/spam and Brevo's transactional logs. Production without email credentials reports recovery unavailable. With `DJANGO_DEBUG=true` and no key, reset emails print to the terminal or `docker compose logs graider`; printed links are credentials.

Links expire after one hour and become invalid after password change. Tokens use the URL fragment rather than the portion sent to web-server logs. A generic request response avoids revealing registered emails and does not confirm delivery. Recovery invalidates sessions; an authenticated password change preserves the current session while invalidating others. Keep `FRONTEND_URL` empty for normal same-origin production reset links.

## CI/CD and API documentation

Configure repository-level GitHub **Settings → Secrets and variables → Actions**:

| Type     | Name                 | Value                                          |
| -------- | -------------------- | ---------------------------------------------- |
| Variable | `DOCKERHUB_USERNAME` | `saumyaj1`                                     |
| Secret   | `DOCKERHUB_TOKEN`    | Docker Hub Read/Write personal access token    |
| Secret   | `RENDER_DEPLOY_HOOK` | Deploy Hook URL from Render's service Settings |

Keep the image repository public for credential-free local/Render pulls. Docker Desktop login does not authenticate GitHub Actions. PR/feature checks verify lint/format, backend/frontend tests, builds, generated schema, supervised jobs and container persistence/recovery. Passing main merges publish `sha-<commit>` images for both architectures; the newest passing main merge also updates `latest`. The hook receives the exact passing commit image. Without the hook, publication succeeds but automatic deployment is skipped. Retain old commit images needed for compatible rollback.

Open `/api/docs/` on the running service for Swagger UI and `/api/schema/` for generated OpenAPI. The pages are public; authenticated operations require login, CSRF and ownership. **Try it out** uses the current browser session. Custom API actions declare serializers in their code; no separate OpenAPI document is manually maintained. CI regenerates and validates it.

## Upload limits and AI costs

A successful upload stores a private original. You can download the original from the teacher workspace. Graider checks type, byte size and PDF page count locally. Reject encrypted or invalid PDFs before submitting them to AI. For longer exams, reduce the scan size or enter the question text manually. Verify the upload path using [the synthetic workflow](GRADING.md#example-from-the-synthetic-workflow-check).

Set these values in the root `.env` and restart both web and worker. An unset per-file override inherits `GRAIDER_MAX_UPLOAD_BYTES` (10 MiB). For example, allow a larger assignment booklet while keeping student work small:

```dotenv
GRAIDER_MAX_ASSIGNMENT_UPLOAD_BYTES=15728640
GRAIDER_MAX_SUBMISSION_UPLOAD_BYTES=5242880
GRAIDER_MAX_PDF_PAGES=30
```

| Input                                   | Default                                    | Controls                                                     |
| --------------------------------------- | ------------------------------------------ | ------------------------------------------------------------ |
| Assignment TXT or PDF                   | 10 MiB per file                            | `GRAIDER_MAX_ASSIGNMENT_UPLOAD_BYTES`                        |
| Student TXT or PDF                      | 10 MiB per file                            | `GRAIDER_MAX_SUBMISSION_UPLOAD_BYTES`                        |
| Either PDF                              | 30 pages per file                          | `GRAIDER_MAX_PDF_PAGES`                                      |
| Assignment text and individual response | 100,000 and 50,000 characters respectively | `GRAIDER_MAX_ASSIGNMENT_CHARS`, `GRAIDER_MAX_RESPONSE_CHARS` |
| UTF-8 CSV                               | 2 MiB and 100 data rows                    | `GRAIDER_MAX_CSV_BYTES`, `GRAIDER_MAX_CSV_ROWS`              |
| Stored students                         | 100 per assignment                         | `GRAIDER_MAX_SUBMISSIONS_PER_ASSIGNMENT`                     |

Use TXT, pasted text or CSV for typed answers and PDF for scans. Standalone photos and diagrams requiring interpretation are outside the supported workflow. A valid upload can still exceed an AI quota. Check proxy request limits, private storage and available tokens before increasing file sizes.

**What gets sent.** When the teacher selects assignment PDF extraction or maps an original student PDF, the selected provider receives all pages and their images, including identifying information. Saved assignment text can be used instead of PDF extraction. Regrading uses saved answer text. See the [teacher workflow](GRADING.md) for approval and review.

**What counts toward cost.** The worker estimates PDF text plus 4,096 tokens per page image and reserves capacity for prompts, the output schema and up to 8,192 output tokens. This estimate is for admission and can differ from billed usage. A 30-page PDF alone adds 122,880 estimated image tokens. One mapping request plus one scoring request per readable answer is typical. Regrading, regeneration and retries may incur new charges. An uncertain charge requires explicit confirmation to retry.

Default allowances are 250,000 tokens per teacher per UTC day, 500,000 per teacher per UTC month and 2,000,000 across the deployment per UTC month. Configure `GRAIDER_USER_DAILY_TOKENS`, `GRAIDER_USER_MONTHLY_TOKENS` and `GRAIDER_GLOBAL_MONTHLY_TOKENS` respectively. The default rate is 40 provider request starts per teacher per minute. See [.env.example](../.env.example) for model and output settings. Actual charges depend on provider prices and usage. A token cap is not a fixed price.

## Background-job settings

Web and worker must share the database, feature flag and socket path. All fifteen controls have comments in `.env.example`:

| Setting                            | Default                       | Purpose                                                               |
| ---------------------------------- | ----------------------------- | --------------------------------------------------------------------- |
| `GRAIDER_AI_JOBS_ENABLED`          | `true`                        | Accept and execute jobs; false pauses AI with no synchronous fallback |
| `GRAIDER_AI_CONCURRENCY`           | `3`                           | Global simultaneous AI calls across workers                           |
| `GRAIDER_AI_STUDENT_CONCURRENCY`   | `3`                           | Rolling active-student limit, still bounded by the call cap           |
| `GRAIDER_AI_LEASE_SECONDS`         | `90`                          | Recovery deadline for abandoned claims                                |
| `GRAIDER_AI_HEARTBEAT_SECONDS`     | `10`                          | Live claim renewal interval; lease must exceed three intervals        |
| `GRAIDER_AI_SCAN_SECONDS`          | `2`                           | Queue-scan wait while runnable work exists; no periodic idle DB scans |
| `GRAIDER_AI_FAIRNESS_SECONDS`      | `30`                          | Waiting threshold for priority promotion                              |
| `GRAIDER_AI_SAFE_RETRIES`          | `2`                           | Automatic retries of safe rejections; zero disables them              |
| `GRAIDER_AI_RETRY_SECONDS`         | `10`                          | Initial retry delay; later waits increase exponentially               |
| `GRAIDER_AI_DRAIN_SECONDS`         | `20`                          | Shutdown grace for in-flight work                                     |
| `GRAIDER_AI_WAKE_SOCKET`           | `/tmp/graider-ai-worker.sock` | Private local web-to-worker channel                                   |
| `GRAIDER_AI_USER_QUEUE_LIMIT`      | `20`                          | Unfinished jobs per teacher, including paused jobs                    |
| `GRAIDER_AI_GLOBAL_QUEUE_LIMIT`    | `50`                          | Unfinished jobs across teachers; batch parents excluded               |
| `GRAIDER_AI_MAX_BATCH_SUBMISSIONS` | `10`                          | Students accepted in one batch                                        |
| `GRAIDER_AI_MAX_GRADING_QUESTIONS` | `10`                          | Scored questions per graded submission                                |

## Maintenance and recovery

Set `GRAIDER_AI_JOBS_ENABLED=false` and restart both processes together to pause AI. The container runs only Gunicorn; new AI actions/Resume return `503`, while login, manual edits, results, exports and job history remain available. Restore true and restart to recover compatible saved work.

| Job state or symptom                | Action                                                                       |
| ----------------------------------- | ---------------------------------------------------------------------------- |
| `queued`, `running`, `retry_wait`   | Allow the worker to proceed and poll visible progress                        |
| `paused_quota`                      | Restore allowance or wait for reset, then Resume                             |
| `needs_attention` / possible charge | Review before explicitly accepting a potentially charged retry               |
| Unsupported version                 | Run a compatible worker or cancel/start new work; do not edit saved versions |
| `failed`                            | Correct the cause and Resume if inputs remain compatible                     |
| `superseded`                        | Start new work against current inputs                                        |
| `cancelled`                         | No further publication; published student results remain                     |
| Admission `503`                     | Check maintenance flag, worker logs and shared socket/database               |

Prefer pausing the current image when diagnosing a fault. Rollback images must support the stored snapshot/prompt/output versions and asynchronous API. Older synchronous images are not compatible rollback targets. Do not force replay by editing snapshots/checkpoints. Closing the browser does not cancel a job, but execution cannot continue while Render itself is stopped.

### Coordinated API release and rollback

1. Ask teachers to save or copy drafts before switching images. Record the current image digest and back up the database and files. Allow running work to finish or enter maintenance and verify that progress remains visible.
2. Deploy the web server, worker and fingerprinted frontend from one image. Check `/health/`, `/api/schema/`, Swagger, login and a private download. Follow the [breaking route map](API.md). Refresh old tabs before submitting more changes.
3. Restore AI processing, verify active and paused jobs, then confirm a saved response can publish without a new dispatch. An unknown charge still needs a deliberate retry decision.
4. For rollback to `4b02f2e`, pause admission, drain newly submitted jobs and switch the complete image back against the same database and uploads. Refresh browser assets again. Verify ownership, progress and file reads before resuming. No reverse migration is needed for this change.

### Assignment deletion and AI job retention

The resource API upgrade from `4b02f2e` uses the same schema, storage paths and supported job versions. Keep the existing database and upload volumes. Databases created with older, incompatible initial migrations require separate planning. Use disposable databases for deletion and recovery tests.

Deleting an assignment removes its submissions, published results and entire AI job tree in one database transaction, even when a worker is waiting for a response. The app schedules deletion of the assignment file, student uploads and original CSV files after commit. A rollback keeps the records and files. A late provider response can settle usage charges but cannot recreate the job. Quota and billing records survive.

On successful publication, the app clears saved job inputs (including previous answers used for regrading), intermediate results and provider response bodies. Job status, result IDs and the options needed for display remain. A failed or interrupted job keeps recovery data while it can resume. If the teacher changes the inputs, the worker or retry check marks the old job as superseded and clears its saved work.

This describes the active application database and upload storage. Deleting an assignment cannot recall a request already sent to the AI provider. AI provider copies, database backups and storage backups follow their own retention policies. The worker does not purge those backups.

Preview old job-record cleanup:

```sh
python backend/manage.py prune_ai_jobs
```

Only apply after checking the selected database and preview:

```sh
python backend/manage.py prune_ai_jobs --days 30 --batch-size 100 --apply
```

Cleanup considers finished succeeded/failed/cancelled/superseded trees older than 30 days. Active, paused, attention-required, recent, unknown or unfinished child records remain; active targets, running steps and pending usage also protect a tree. Transactions delete at most 100 root trees per batch. Cleanup removes job snapshots/checkpoints/attempts but preserves published data, uploads and all usage accounting, including uncertain reservations. Old Resume/idempotency history disappears with a removed tree. No automatic cleanup schedule or recurring hosting renewal is configured.
