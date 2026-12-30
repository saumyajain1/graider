# Graider

Graider helps teachers turn assignments into structured questions, prepare reference answers and rubrics, grade student submissions, and review the results before exporting them.

[Live demo](https://graider-xt2w.onrender.com/login) · [Docker image](https://hub.docker.com/r/saumyaj1/graider) · [Documentation](#documentation)

The demo runs on a sleeping free service; the first visit can be slow. Use sample student data.

## Features

- Paste text, upload TXT or PDF, or write questions manually. Check extracted marks and approve flagged questions and context.
- Generate or edit reference answers and rubrics. Preview LaTeX alongside ordinary text.
- Add student work individually or by CSV. Filter and sort the class by grade, extraction issues, grading flags or stale results.
- Review mapped answers, save criterion marks and feedback, finalize and export the whole class. Confirmed AI regrades replace teacher edits in their scope when they succeed.
- Run AI actions in persistent background jobs, with progress, cancellation, controlled retries and recovery after restart.
- Publish each student's complete result independently while other students continue grading.
- Sign in with passwords or Google, explicitly connect accounts, and manage profile and credentials.
- Keep uploads private and enforce teacher access, upload limits and AI usage quotas.
- Explore Swagger UI at `/api/docs/`. When upgrading, save drafts and refresh open tabs. The [API migration guide](docs/API.md) covers the breaking route and request changes.

## Before grading

Use synthetic work on the demo. **Extract from PDF** sends the entire assignment PDF to the provider shown for extraction. Graider can use OpenAI, Claude by Anthropic or a mix. First-time answer mapping sends the entire student PDF, including names and notes. Check unclear symbols against the original before awarding marks. Regrading uses saved answers.

Page images can cost more to process than short text. See [upload limits and AI costs](docs/SETUP.md#upload-limits-and-ai-costs), [teacher review](docs/GRADING.md) and [what deletion removes](docs/SETUP.md#assignment-deletion-and-ai-job-retention).

## Engineering results

- A **production 10-student × 10-question grading run finished in 1 minute 54 seconds**, including answer mapping and **110 real OpenAI calls**, on Render's **0.1-CPU / 512-MB Free service**; sampled peak memory was **313.8 MiB**.
- Container restart preserved **100 question results, 200 criterion breakdowns and 110 successful usage records**, without repeating provider calls.
- Process-death and connection-loss checks cover checkpoint recovery, atomic publication, concurrent workers and uncertain billing.
- GitHub Actions verifies the repository, publishes Docker images for Intel/AMD and Apple Silicon, and triggers Render with the passing commit image.

These timings do not measure handwriting accuracy or predict the duration or cost of scanned exams. The production benchmark uses short synthetic arithmetic answers, real GPT-6 Luna and Neon PostgreSQL; setup and startup are outside its timer. Local concurrency and process-failure experiments use simulated calls. See [benchmarks and their limits](docs/BENCHMARKS.md).

## Tech stack

| Layer                 | Technology                                                                                   |
| --------------------- | -------------------------------------------------------------------------------------------- |
| Frontend              | React, TypeScript, Vite, Tailwind CSS                                                        |
| Backend               | Django, Django REST Framework, Gunicorn, WhiteNoise                                          |
| Identity and API docs | django-allauth, Google OIDC, drf-spectacular                                                 |
| Persistence           | Neon PostgreSQL and private S3-compatible Object Storage; SQLite/local files for development |
| AI                    | LangChain with OpenAI Responses and Claude Messages, configured per task                     |
| Delivery              | Docker, Docker Hub, GitHub Actions, Render                                                   |

## Documentation

| Page                                                         | Contents                                                                                            |
| ------------------------------------------------------------ | --------------------------------------------------------------------------------------------------- |
| [API migration guide](docs/API.md)                           | Resource paths, saved versions, regrade confirmation and client upgrades                            |
| [Architecture](docs/ARCHITECTURE.md)                         | System and data diagrams, component boundaries, security and design decisions                       |
| [Grading workflow](docs/GRADING.md)                          | Assignment preparation, answer mapping, criterion scoring, concurrency, recovery and teacher review |
| [Benchmarks](docs/BENCHMARKS.md)                             | Current and historical grading timings, test conditions, recovery evidence and reproduction         |
| [Setup and deployment](docs/SETUP.md)                        | Docker quickstart, source development, environment settings, accounts, Render and maintenance       |
| [Issues and roadmap](docs/ROADMAP.md)                        | Unresolved limitations, upcoming features and proposed improvements                                 |
| [Production grading report](docs/ai-grading-production.json) | Real-provider timings, resource samples, usage and restart evidence                                 |
| [Raw grading benchmarks](docs/ai-grading-concurrency.json)   | Concurrency experiments, isolated grading measurements and runtime image ID                         |
| [Earlier capacity report](docs/ai-job-capacity.json)         | Historical full-workflow, startup and restart measurements                                          |

These pages describe this checkout; the deployed demo and published `latest` image may lag it.

Start with the [Docker quickstart](docs/SETUP.md#run-locally-with-docker) to use the app, or [source development](docs/SETUP.md#develop-from-source) to change it.
