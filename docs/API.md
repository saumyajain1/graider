# API migration guide

This release changes the application API from 46 paths and 58 method/path pairs at `4b02f2e` to **43 paths and 52 pairs**. Save or copy open drafts, update the frontend and backend together, and refresh every open tab. A retired URL returns a JSON error. A removed method on a surviving resource can return `405`. Before retrying an interrupted action, check **AI jobs** for accepted work.

The running service publishes Swagger UI at `/api/docs/` and OpenAPI at `/api/schema/`. [Setup](SETUP.md#develop-from-source) gives the generation and verification commands. The [resolver test](../backend/config/tests/test_routes.py) lists every method and exact path parameter. Use the generated schema for field types, nullable values, multipart forms and status codes.

## Breaking changes

Paths below start after `/api`. Letters stand for resource IDs. Job IDs are UUIDs. Application paths have no trailing slash. Infrastructure paths, including docs, schema and the Google callback, keep theirs.

| Previous request                                                                 | Current request                                                                                                                                                   |
| -------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| PATCH `/auth/profile`                                                            | PATCH `/auth/me`. GET still bootstraps the session and CSRF cookie.                                                                                               |
| GET `/assignments/upload-limits`                                                 | GET `/upload-limits`                                                                                                                                              |
| GET or POST `/assignments/`                                                      | GET or POST `/assignments`. Fetch `/assignments/{a}` for source metadata, instructions and structured readiness.                                                  |
| GET `/assignments/{a}/source-file`                                               | GET `/assignments/{a}/file`                                                                                                                                       |
| PATCH or DELETE `/assignments/questions/{q}`                                     | PATCH or DELETE `/questions/{q}`                                                                                                                                  |
| POST `/assignments/questions/{q}/approve`                                        | PATCH `/questions/{q}` with `approve_version` equal to the displayed `updated_at`. Omit it for a normal save.                                                     |
| POST `/assignments/{a}/reference-answers` or PATCH `/reference-answers/{id}`     | PUT `/questions/{q}/reference-answer` with the complete `answer_text`. The assignment collection remains readable.                                                |
| POST `/assignments/{a}/rubric`                                                   | POST `/questions/{q}/rubric-criteria` with `description`, positive `max_points` and optional `title`. Use `/rubric-criteria/{c}` for edits and deletion.          |
| GET `/submissions/{s}/grading`                                                   | GET `/submissions/{s}` returns work, mappings, question data, references and saved grading snapshots together.                                                    |
| GET `/submissions/{s}/response-file`                                             | GET `/submissions/{s}/file`                                                                                                                                       |
| GET `/assignments/{a}/imports` or POST `/assignments/{a}/submissions/import-csv` | GET or POST `/assignments/{a}/submission-imports`. POST multipart `file` and retain the receipt ID, original filename, row count, creation time and download URL. |
| GET `/assignments/{a}/imports/{i}/file`                                          | GET `/submission-imports/{i}/file`                                                                                                                                |
| PATCH `/submissions/{s}/grading` or `/grading-results/{id}`                      | PATCH `/submissions/{s}/grades/{q}` with the grade version. Both IDs come from the URL.                                                                           |
| POST `/assignments/{a}/grade-all`                                                | POST `/assignments/{a}/submissions/grade`. The class and student preview GETs are retired.                                                                        |
| POST `/submissions/{s}/grade` with implicit intent or `grade_version`            | POST to the same path with explicit `regrade` and optional saved-answer target.                                                                                   |
| `/ai/jobs/` and trailing slashes on detail, cancel and retry                     | GET `/ai/jobs` or `/ai/jobs/{j}`, POST `/ai/jobs/{j}/cancel` or `/ai/jobs/{j}/retry`                                                                              |

The roster contains summaries. Use the private download URLs returned in resource details and receipts. The server derives ownership from the session. For Swagger writes, sign in at `/login` on the same host, choose **Try it out**, and enter the current `csrftoken` cookie as `X-CSRFToken`. Login rotates the token. Keep credentials out of logs.

## Editing a grade

PATCH `/api/submissions/12/grades/3`. Use explicit null for create-only manual entry. Include every saved criterion ID once when sending a breakdown. In this example the question has one criterion.

```json
{
  "grade_updated_at": null,
  "criterion_results": [{ "criterion_id": 2, "score": "0.00", "feedback": "" }]
}
```

For an existing grade, copy the result's `updated_at` from student detail. A feedback-only edit preserves the score.

```json
{ "grade_updated_at": "2026-01-01T00:00:00Z", "feedback": "Correct." }
```

Omit unchanged fields. Null clears a supported score, zero counts toward the total and an empty feedback string clears feedback. The server calculates totals using the saved rubric. Historical grades without criterion snapshots accept an aggregate score. For answer corrections, PATCH `/api/submissions/12/answers/3` with `answer_text` and the answer's `updated_at`. A stale save returns `409`. Retain the draft while deciding whether to reload.

## Confirming a regrade

Send JSON `{"regrade": false}` for first grading or `{"regrade": true}` to replace work. For one question, POST `/api/submissions/12/grade` using the saved **answer** timestamp.

```json
{ "regrade": true, "question_part_id": 3, "answer_updated_at": "2026-01-01T00:00:00Z" }
```

1. Choose one `Idempotency-Key` per action. A regrade first returns `409` with `code` set to `confirmation_required`, an action, a version, a target label and counts of students, grades and teacher-edited grades. No work has been admitted yet.
2. Let the teacher cancel or confirm. On approval repeat the same payload and key with the returned version in `X-Confirm-Impact`. A new impact version requires another decision. Other conflicts do not authorize replacement.
3. Track the `202` receipt through `/api/ai/jobs/{job_id}`. A lost receipt can be recovered by repeating the same accepted intent and key. After a reload, check recent work and all pages of `active_only=true`.
4. For an uncertain provider outcome, explain the cost risk before sending `confirm_possible_charge` to the retry endpoint. Impact confirmation never authorizes an additional charge.

See [teacher workflow](GRADING.md#save-regrade-and-export) and [coordinated rollout](SETUP.md#coordinated-api-release-and-rollback).
