# Architecture

Graider is a teacher-owned grading workspace. React handles editing and navigation; Django owns authentication, validation and persistence; a separate Python process performs AI work. Production packages the frontend, HTTP server and worker in one Docker image, with data stored outside the application container.

## High-level system

```mermaid
flowchart LR
    Browser["Browser: React workspace"]
    subgraph Render["Render Docker service"]
        Supervisor["Process supervisor"]
        Web["Gunicorn + Django API"]
        Static["WhiteNoise: built HTML, CSS and JavaScript"]
        Worker["Python AI worker"]
        Supervisor --> Web
        Supervisor --> Worker
        Web --> Static
        Web -->|Local wake socket| Worker
    end
    DB[("Neon PostgreSQL")]
    Files[("Private Neon uploads bucket")]
    AI["OpenAI Responses or Claude Messages"]
    Google["Google identity"]
    Email["Brevo email API"]
    Browser -->|HTTPS through Render ingress| Web
    Static -->|Frontend assets| Browser
    Web <-->|Owned application data and jobs| DB
    Worker <-->|Claims, checkpoints and results| DB
    Web <-->|Uploads and private downloads| Files
    Worker <-->|Structured AI requests| AI
    Browser <-->|Sign-in and consent| Google
    Web <-->|OIDC callback and token validation| Google
    Web -->|Password reset email| Email
```

Render's ingress terminates HTTPS and forwards requests to Gunicorn. Django returns the SPA entry page for frontend routes, JSON for API routes and server-rendered pages for admin, public information and privacy. WhiteNoise serves versioned build assets. React renders in the browser and fetches data as needed; production does not run a Vite/Node frontend server or a separate Apache service.

Local Docker replaces Neon with persistent SQLite and upload volumes. Source development runs Vite, Django and the AI worker separately. Vite proxies `/api` and `/accounts` to Django while preserving the browser hostname for session cookies and OAuth callbacks.

## Components and boundaries

| Component                | Responsibility                                                                                | Code                                                                                                                                                       |
| ------------------------ | --------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| React workspace          | Assignment editors, submission tables, review, draft protection and owned job progress        | [pages](../frontend/src/pages), [job provider](../frontend/src/components/AIJobsProvider.tsx)                                                              |
| Accounts                 | Password/session authentication, Google linking, recovery and staff login                     | [accounts](../backend/apps/accounts)                                                                                                                       |
| Assignments              | Source ingestion, questions/shared context, marks and readiness                               | [assignments](../backend/apps/assignments)                                                                                                                 |
| Grading domain           | References, rubrics, submissions, criterion validation, manual review and CSV                 | [grading](../backend/apps/grading)                                                                                                                         |
| Job admission            | Validate targets, enforce capacity, record intent and capture immutable inputs                | [job_management.py](../backend/apps/ai_jobs/job_management.py), [job_inputs.py](../backend/apps/ai_jobs/job_inputs.py)                                     |
| Scheduling and execution | Lease steps, maintain heartbeats, recover work and dispatch operations                        | [scheduler.py](../backend/apps/ai_jobs/scheduler.py), [worker.py](../backend/apps/ai_jobs/worker.py), [execution.py](../backend/apps/ai_jobs/execution.py) |
| AI operations            | Build messages from typed inputs, validate structured outputs and translate provider requests | [ai](../backend/ai), [configuration](../backend/config/ai_config.py)                                                                                       |
| Accounting and cleanup   | Record physical dispatches, reserve quota, retain resumable jobs and remove expired work      | [usage.py](../backend/apps/ai_jobs/usage.py), [cleanup.py](../backend/apps/ai_jobs/cleanup.py)                                                             |
| Publication              | Compare current inputs, protect teacher edits and commit complete results                     | [publish_results.py](../backend/apps/ai_jobs/publish_results.py)                                                                                           |
| Container lifecycle      | Apply migrations, check settings, supervise web and worker                                    | [start.sh](../backend/start.sh), [supervisor.py](../backend/supervisor.py)                                                                                 |

Manual edits, imports, TXT decoding and exports are ordinary HTTP operations. AI action handlers only admit work; they never run the provider request inline. Generated OpenAPI uses runtime serializers plus declarations on custom views. Swagger UI is public, but its API actions retain normal session, CSRF, ownership and quota checks.

### Who owns a grade?

```mermaid
flowchart LR
    UI[Review editor] --> HTTP[Grading API]
    HTTP -->|Manual save| Review[Review and totals]
    HTTP -->|Grade command| Jobs[Admission and input snapshot]
    Jobs --> Ready[Assignment readiness]
    Jobs --> Queue[(Durable steps)]
    Queue --> Execution[Worker execution]
    Execution --> Operations[Typed AI operations]
    Operations --> Transport[Provider with attempt accounting]
    Execution --> Publish[Guarded publication]
    Publish --> Review
    Review --> Score[Criterion validation]
    Publish --> Score
```

A manual PATCH reaches [review.py](../backend/apps/grading/api/review.py). The handler locks the owned assignment, student and question before comparing the displayed grade version. [Scoring](../backend/apps/grading/services/scoring.py) validates the saved criterion allocations and computes the question score. [Review](../backend/apps/grading/services/review.py) writes the teacher edit and refreshes the student total in the same transaction.

Job admission takes the coordinator lock first, then the assignment and ordered students. Batch children share the locked marking guide and receive independent snapshots. Execution reconstructs typed inputs from the snapshot and calls the provider outside the publication transaction. Publication verifies claims and versions before writing a complete student result. [Freshness](../backend/apps/grading/services/freshness.py) supplies the same fingerprints to publication, student summaries and Review.

Assignment and grading API handlers coordinate job conflicts and destructive changes. The grading services use assignment models and [readiness](../backend/apps/assignments/readiness.py) directly. They have no scheduler or worker dependency. Jobs access the existing grading quota tables through usage accounting so their migration history stays intact. [Shared helpers](../backend/common) handle files, math and confirmation versions. The plain Python AI package has no ORM dependencies.

### Document processing

The assignment editor keeps the source separate from the editable question set. Explicit PDF extraction sends the full file to the selected provider in one request for scored questions and shared context. The teacher approves uncertain items individually. The API checks this again before grading. Uncertain student work proceeds to scoring with its extraction reason stored separately. A single mapping request handles the student PDF or text. Each scored question then gets its own grading input with mapped text, shared context, reference and rubric. Regrades reuse saved mappings. No original PDF is included in a scoring request.

## Frontend state and API contracts

The [API migration guide](API.md) describes the client contract. [Resource clients](../frontend/src/api) share one session transport, query keys and saved-work confirmation flow. The dashboard uses summaries. Submissions reads assignment readiness and the class roster, then requests import history when intake opens. Review loads one student detail and the assignment.

React Router selects the workspace page; TanStack Query caches server records by account/assignment/submission and refreshes affected queries after mutations. Editors keep local drafts separately from fetched data. A shared draft registry validates and saves changes before navigation; job completion refreshes roster/dashboard metadata immediately but defers editor refresh while drafts are dirty.

`AIJobsProvider` discovers owned active/recent jobs after sign-in, refresh and navigation. It expands batch children, drives scoped controls and polls only visible runnable work, with error backoff. A valid receipt enters the query cache immediately. The API client includes session cookies and the CSRF header; lost/malformed admission responses retain an owner-scoped key in session storage for idempotent retry. This is request identity persistence, not storage of unsaved answer drafts.

DRF serializers validate public payloads and describe the API contract; Pydantic schemas validate AI outputs. Job APIs expose safe progress/errors and result references rather than private input snapshots, response checkpoints or provider identifiers. Review data is validated before rendering and unexpected page errors have a safe fallback.

## Data model

```mermaid
erDiagram
    User ||--o{ Assignment : owns
    Assignment ||--o{ QuestionPart : contains
    QuestionPart ||--o| ReferenceAnswer : has
    QuestionPart ||--o{ RubricCriterion : defines
    Assignment ||--o{ StudentSubmission : receives
    Assignment ||--o{ SubmissionImport : imports
    StudentSubmission ||--o{ SubmissionAnswerPart : maps
    QuestionPart ||--o{ SubmissionAnswerPart : identifies
    StudentSubmission ||--o{ GradingResult : receives
    QuestionPart ||--o{ GradingResult : scores
    User ||--o{ AIJob : requests
    AIJob ||--o{ AIJob : groups
    AIJob ||--o{ AIJobTarget : claims
    AIJob ||--o{ AIJobStep : sequences
    AIJobStep ||--o{ AIJobAttempt : records
    AIJobAttempt |o--o| LLMUsage : accounts
    User ||--o{ LLMUsage : consumes
```

`QuestionPart` separates scored questions from unscored shared context. Internal keys are unique per assignment; displayed question numbers are separate labels. A question has one reference answer and multiple rubric criteria. Each submission has mapped answers and a result per scored question.

`SubmissionAnswerPart` holds the current answer for each question, plus separate extraction status and reason. The original file stays private. The list endpoint aggregates counts and scores without loading response bodies or file links. The teacher-scoped detail endpoint provides the actual work. The three table counts are independent. Extraction looks for a transcription reason, grading counts unresolved review flags, and stale combines changed grade inputs with removed-question notices. The browser remembers the table view in the signed-in session.

`GradingResult` has one current score and feedback per criterion, one calculated question score and one overall feedback field. Decimal arithmetic preserves zeros and incomplete totals. Its rubric snapshot preserves the marking scheme used at publication. Input fingerprints let review compare that grade with the current marking guide. Deleted-question notices live on the submission so they survive removal. An explicit regrade checks grade versions and cannot overwrite a newer teacher save.

Each editable math field is one string, including line breaks and LaTeX delimiters. The teacher API checks delimiters. AI mapping keeps readable fragments with a reason when notation is damaged. Only the React renderer invokes KaTeX, with trust disabled and a fallback per expression. Grading reads the original string directly.

Job records have distinct roles:

| Record             | Stored information and constraint                                                                                                                      |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `AIJob`            | Owner, operation, frozen inputs during execution, fingerprint, versions, progress, safe error and result reference. A batch groups child student jobs. |
| `AIJobTarget`      | One active job per affected target, preventing overlap between single and bulk actions.                                                                |
| `AIJobStep`        | Ordered unit of work, checkpoint, current claim token and expiring lease.                                                                              |
| `AIJobAttempt`     | Dispatch outcome, recoverable provider output and linked usage record for each attempt.                                                                |
| `LLMUsage`         | Token reservation/actual usage and outcome, retained independently of job cleanup.                                                                     |
| `AIJobCoordinator` | Singleton row locked during short scheduling/admission/accounting transitions to coordinate concurrent processes.                                      |

Original files remain in a private bucket under separate assignment, submission and import prefixes. One bucket is sufficient: access checks depend on the owning teacher, not a public bucket or predictable filename. The S3/AWS environment names come from the compatible storage client. They do not require an AWS account. File download endpoints authenticate the teacher before returning content.

### How long job content lasts

For each operation, publication and cleanup run in the same transaction. If a write fails, rollback preserves the previously published work and the checkpoint needed to retry. On success or supersession, the worker clears job inputs, including previous mapped answers used for regrading, step checkpoints and attempt outputs. Safe display options and progress remain. Retryable work retains checkpoints so a restart can reuse a response. Retry compares the saved inputs with current work before resuming.

Assignment deletion takes the same coordinator lock as admission and publication. It cascades through batch and individual jobs, targets, steps and attempts. A late provider response may settle usage but cannot recreate the assignment. Usage is independent of the assignment. Original upload deletion is scheduled after commit. See [storage and backup boundaries](SETUP.md#assignment-deletion-and-ai-job-retention).

## Background execution at a lower level

```mermaid
sequenceDiagram
    participant B as Browser
    participant W as Django HTTP process
    participant D as Database
    participant J as AI worker
    participant A as AI provider
    B->>W: POST AI action + CSRF + idempotency key
    W->>D: Validate and atomically save job, targets and steps
    W-->>J: Wake after commit
    W-->>B: 202 Accepted + owned job receipt
    J->>D: Claim next step and reserve usage
    J->>A: Provider call outside database transaction
    A-->>J: Structured response
    J->>D: Save attempt response and validated checkpoint
    J->>D: Check claim and inputs, publish when complete
    B->>W: Poll owned progress, fetch published results
    W->>D: Read progress and complete results
    W-->>B: Safe job metadata and editable results
```

Claims expire unless renewed by heartbeats. A unique claim token fences an old worker: losing a lease prevents it from overwriting a successor's work. Completed responses and checkpoints are reusable after restart. A dispatched request with no recoverable response becomes `needs_attention`, because the provider may have charged for it. It is never silently repeated as if it were free.

Snapshots freeze assignment/question/reference/rubric/submission inputs, task model/reasoning and snapshot/prompt/output versions. The worker checks supported versions and compares inputs before execution/publication. Changed or deleted inputs supersede unfinished work. Independent reference/rubric jobs guard their own targets without invalidating unrelated artifact work.

The coordinator lock and constraints protect global concurrency and quota reservations across overlapping worker processes. Locks are held only for database transitions; provider waits occur outside transactions. SQLite uses one execution thread and short immediate transactions; PostgreSQL supports configured concurrency. The coordinator is deliberately simple for a small demo and could become a bottleneck at much larger scale.

## Main design decisions

| Decision                                          | Reason and consequence                                                                                                                                                                       |
| ------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| One origin and one Docker service                 | Simplifies cookies, CSRF, deployment and frontend delivery. Web and AI processes share the service's CPU/RAM and sleep lifecycle.                                                            |
| Separate worker process from Gunicorn             | HTTP worker restarts/timeouts do not own AI execution. The supervisor exits if either child dies so the container can recover.                                                               |
| PostgreSQL-backed queue, without Redis/Celery     | Durable work and application data use the same transaction system without another hosted service. Requires explicit scheduling/recovery logic and suits the bounded demo workload.           |
| Local wake socket, active scans only              | Accepted jobs remain in the DB; notifications wake a colocated worker. Startup/progress wakeups recover missed notifications. Idle workers close DB connections and avoid periodic DB scans. |
| Rolling student concurrency, sequential questions | Limits cost/load while publishing one complete student at a time. Interactive generation can run between grading steps; fairness promotes waiting jobs.                                      |
| Atomic publication                                | Private checkpoints never expose half of a student's replacement grade. Previous results remain visible during regrading.                                                                    |
| Explicit linking and teacher review               | Matching emails never merge accounts automatically. AI proposes marks/feedback; teachers can edit and must satisfy completeness checks before finalization.                                  |
| Versioned checkpoints and conservative retries    | Recover known saved work; require acknowledgement when another request may incur a duplicate charge. This is not an exactly-once guarantee for an external provider.                         |
| Private uploads and fresh database setup          | The initial migrations create the complete schema for this release. Use a new database when replacing the previous demo schema. Subsequent restarts keep data.                               |
| Build-once image delivery                         | CI validates code, packages static assets and publishes immutable commit tags. Render's hook deploys the passing commit image.                                                               |

## Authentication and security

Password and Google sign-in establish Django sessions. Mutating requests require CSRF protection; endpoints scope objects and jobs to their teacher. Auth requests are rate limited. Production enables secure cookies, HTTPS/proxy handling and security headers; credentials stay in environment settings, never frontend bundles.

Google OIDC uses django-allauth's OAuth flow with state/PKCE and explicit signed ID-token validation, including issuer/audience, nonce, expiry and verified identity. Only basic identity is requested; provider tokens are not retained. Account linking requires an authenticated explicit action. Google admin sign-in requires an existing active staff account with Google already linked and never grants staff permission.

Uploads, PDF pages, text lengths, CSV rows, queue size, simultaneous calls and token budgets are bounded. AI output is schema-validated and checked against domain constraints. These controls do not prove resistance to prompt injection or grading quality; see [AI quality improvements](ROADMAP.md#ai-quality). Operational settings are in [setup](SETUP.md); execution details are in [grading](GRADING.md).
