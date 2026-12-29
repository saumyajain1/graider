# Graider grading workflow improvements (historical)

This document records the original proposal. See [Grading](GRADING.md) for current behavior and [API migration](API.md) for the supported endpoints.

This plan covers how teachers prepare assignments, grade submissions, and review results. Graider will process typed and legibly handwritten PDFs in one extraction pass per document, with separate upload limits for assignments and submissions. Teachers will be able to edit extracted text and preview math formatted with LaTeX.

Teachers must approve flagged assignment questions before moving on. Uncertain student answers still proceed to grading. Teacher edits and AI regrades update one shared set of marks and feedback. A single Submissions page will let teachers sort and filter by extraction issues, grading flags, and grades affected by changes to grading inputs.

Diagrams, standalone photo uploads, and embedded document viewers are out of scope.

## One current version for every AI workflow

Every editable output has one current value. AI supplies the initial draft. Each successful teacher save replaces the edited value, including zero, blank text, or cleared feedback. Ordinary saves never call AI. Explicit regeneration or regrading replaces the selected output only after successful publication. Never display, restore, export, or send an older AI value when the current field is blank. Keep source documents, uncertainty reasons, teacher approval, grading flags, and provenance separate. Temporary recovery records must never become a second editable version. Discard redundant provider outputs and extraction checkpoints once publication succeeds.

**Audit and verification.** Assignment questions and context, reference answers and rubric criteria already edit a single saved value. In step 3, remove the parallel correction field for mapped student answers. In step 4, consolidate the existing AI and final question and criterion marks and feedback. Check every workflow through save, reload, downstream prompts, replacement, retry and export where applicable. In step 8, render the same saved string the teacher edits. Preserve only the current source for each editable value. Step 9 covers remaining job records, including failed or interrupted work.

## Execution rules

- Use plain language in every response, including reviews, progress updates and questions. Describe a concrete example from the teacher’s perspective first. Explain technical terms in everyday words when needed. Start with what the teacher will see or what could happen to a student's marks. Give a short example with real numbers when it helps. Explain any unfamiliar term before using it. State the choice, what each option changes, and your recommendation. Use "grade the class" for grading multiple students at once.
- Only support the latest database schema and API. There are no real users yet. Production records are disposable test data. Migrations may change or discard those records when needed. Skip compatibility code for older schemas and avoid asking how to preserve test records. Continue using disposable databases for verification.

- Each numbered step is one commit-sized change. After every step, leave your changes unstaged and uncommitted for review. Stop and wait for approval before continuing. Never commit automatically. Preserve unrelated edits.
- Before each step, look for ambiguous requirements and missing details. Check the existing code and docs first. If the choice could materially affect grades, privacy, cost, or irreversible changes, ask the user a focused question before proceeding with that decision. For small, reversible choices, state your assumption and why it makes sense, then proceed.
- Write readable code with descriptive names, short functions, and straightforward control flow. Look for existing validators, job helpers, editors, and draft handling before adding new ones. Reuse or extend them where they fit. Avoid duplicate logic, speculative abstractions, and unrelated refactoring.
- Identify edge cases before coding and define the expected outcome for each. Check boundaries, incomplete inputs, retries, and concurrent edits where relevant. Add a few focused regression tests for the highest-impact cases existing tests miss, such as a zero mark being treated as blank. Reuse fixtures and mock provider calls. Use synthetic data only.
- After every step, automatically run `python manage.py test --noinput` from `backend/` against disposable PostgreSQL and `npm run test`, `npm run lint`, and `npm run build` from `frontend/`. Follow CI setup for static assets. Validate OpenAPI when applicable. Fix failures and rerun until green. Report blocked or skipped checks explicitly. Never use production data or paid AI calls without explicit authorization.
- After each step, give a short, conversational chat summary. Lead with what changed for the teacher. Highlight **important decisions** and explain why you made each one, what alternatives you considered, and what tradeoffs the choice brings. Label **assumptions** explicitly and call out any open questions.
- Report which completion criteria were met, which edge cases you tested, the results, and any remaining limitations. Explain technical terms in everyday language when they matter. End with a suggested commit message and wait for review.

## Commit sequence

### 1. Validate uploads and send original PDFs to background AI jobs

Add `GRAIDER_MAX_ASSIGNMENT_UPLOAD_BYTES` and `GRAIDER_MAX_SUBMISSION_UPLOAD_BYTES`. Default both to the existing `GRAIDER_MAX_UPLOAD_BYTES` (10 MiB). Pass the applicable limit into shared validation and expose the effective limits to the upload forms. Keep CSV, PDF page, and text limits independent.

Extend the shared AI client to accept a private PDF alongside the prompt and structured response schema. Keep local checks for file type, size, page count, and PDF validity. Allow scans with no text layer. Reference the exact stored file in job snapshots and include page images in token reservations. Keep each new workflow disabled until its checks pass.

**Completion criteria**

- Assignment creation, preview, replacement, and submission upload display and enforce the applicable size limit. Shared request settings allow either configured size.
- Tests with unequal limits accept files at the boundary and reject files one byte over with HTTP 413 before storage or job creation, even when browser checks are bypassed.
- A mock provider receives the correct PDF. Corrupt or inaccessible files fail with actionable messages.
- Changed or deleted inputs prevent publication. A retry can reuse a saved provider response without calling the provider again.
- Logs and public job receipts omit file contents and private storage credentials.

### 2. Extract and organize the assignment in one pass

Extend the question schema, saved records, API, and frontend types to store AI uncertainty reasons and explicit teacher approval for flagged questions and shared context.

Replace local PDF text extraction, question splitting, and repair calls with one AI request for ordered questions, shared context, marks, and extraction flags. Replace the raw PDF text preview with editable question drafts. Preserve manual entry, TXT decoding, and teacher-edited text. Remove numeric-line stripping from all ingestion and generation paths. Show a reason beside each flagged item and let the teacher edit it or approve it as written.

**Completion criteria**

- A scanned assignment produces editable questions in one successful call. Standalone numbers, question order, shared context, and explicit marks survive extraction.
- Both the UI and API block progression beyond question setup until the teacher explicitly approves every flagged item. Saving an edit alone leaves approval pending.
- Approved edits feed references, rubrics, mapping, and grading. Ordinary saves never regenerate questions. Replacing saved questions requires confirmation.

### 3. Map submissions in one pass and grade available work

Extend the mapping schema, saved answers, API, and frontend types to distinguish blank and unreadable work. Save one editable answer per question. Keep extraction status and the specific reason independent of grading confidence and grading flags (`needs_review`). Teacher edits replace the mapped answer directly, including intentional blanks. Keep the original student submission available for download.

Send the original submission PDF with the saved assignment questions in one mapping call. Ask the AI to preserve the student's mistakes, calculations, and working across pages. Return the best available transcription for each question. Flag unclear handwriting, uncertain matches, and unsupported diagrams during mapping. Keep pasted text, TXT, and CSV intake working.

Grade each mapped answer separately using whatever work is available, including partial transcriptions. Apply the existing empty-answer policy when there is no usable text. Keep mapping uncertainty visible even on that path. Show amber **Extraction** and purple **Grading** badges with distinct icons, labels, and reasons beside each affected answer.

**Completion criteria**

- One mapping request handles a scanned submission with multi-page answers and standalone numbers. The original file remains downloadable.
- Every question key appears exactly once. Reject malformed, duplicate, missing, or unknown keys before scoring.
- A partially legible answer retains its readable work and a specific flag reason. The grader receives that work.
- A submission extraction flag alone never pauses grading, changes scoring rules, blocks finalization, or restricts export. No teacher acknowledgement is required.
- Both badges can appear together. Clearing a grading flag leaves the extraction badge intact. Only unresolved grading flags retain the existing review requirement for finalization.
- Teachers edit only the answer mapped to a specific question. Saving replaces its text and never calls AI. Regrading that question scores only its saved answer. All regrades, including whole-class and individual student actions, use saved answers without mapping again or sending the PDF. If the saved mapping is incomplete, explain the missing items before dispatch. A PDF goes to OpenAI only for initial extraction and mapping. Disclose this at the grading controls.

### 4. Use one shared set of marks and feedback

The current grading model, publisher, review page and CSV still maintain AI and final versions. Remove the dual fields at both question and criterion level, the separate AI totals and feedback shown in review, override comparisons in publication, and every export or editor fallback to old AI values. Treat generated reasoning, confidence and review flags as metadata. Verify a cleared field, a zero and an explicitly requested replacement through the API, UI and CSV. Include reference answers, rubric criteria, assignment drafts and shared context in regression checks for the one-current-version rule.

Give each criterion one score and one feedback field, and each question one calculated total and one overall feedback field. Update storage, publication, serializers, frontend types, review editors, and CSV export together. Remove AI-versus-final comparisons, override preservation, and fallback to older AI values. Keep grading metadata separate from the editable grade.

Use last write wins. Teacher saves replace the fields they edit. A successful AI regrade replaces all scores and feedback in its scope when the complete result is published. Track who last saved each question's marks or feedback without storing a second grade. Count a question once even when the teacher edited several criteria.

Before a single-question regrade, identify the question and explain that its marks and feedback, including teacher edits, will be replaced. Before a whole-submission or class regrade, show the number of teacher-edited question grades in scope. Recheck the preview at dispatch. If the affected grades changed, refresh the count and require fresh confirmation.

Allow teachers to save during a running regrade. Check the saved grade versions under lock before publishing. When a teacher saves a newer edit, keep it and flag the affected regrade for review with a clear explanation. Keep that student's previous results intact and allow other students in a batch to finish. A retry must respect the newer edit.

**Completion criteria**

- Review and CSV show the same current marks and feedback. Clearing feedback keeps it empty. Keep zero marks and blank feedback at every level. Leave missing marks blank. Never fill them from an earlier AI response. Editing feedback alone leaves marks unchanged.
- A focused test starts with an AI grade of 5/5, saves a teacher change to 4/5 and edited feedback, then regrades to 3/5 with new feedback. Both review and export show 3/5 and the new feedback. A later teacher save replaces those values.
- Single-question regrades replace only that question. Full regrades replace all questions for each successfully graded student. Failed, cancelled, or superseded work preserves the previously published results.
- Verify the confirmation scope and teacher-edited count for one question, a whole submission and a class. Cancel before dispatch, change a grade before confirmation, and save during grading. Verify the newer edit survives, the teacher sees which regrade needs review, and other students can finish.

### 5. Flag grades based on outdated inputs

When publishing each AI grade, save a fingerprint of the rubric criteria, reference answer, grading instructions, and grading model actually used. Reuse the job snapshot and fingerprint helpers. Compare against current inputs, including the configured grading model and grading prompt version, so deployment changes are detected without a teacher edit. Show a blue **Stale** badge with a short reason on affected results, including finalized ones.

**Completion criteria**

- Changing a rubric or reference answer marks only affected question grades stale. Changing shared grading instructions or the grading model marks all affected AI grades stale. Unrelated edits stay clear. Manual-only grades are exempt from AI model and prompt changes.
- Staleness is informational. Preserve remaining scores, teacher edits, finalization status, and export access. Never trigger automatic regrading or require acknowledgement.
- Successful regrading against current inputs clears staleness for that question. Failed or cancelled regrades leave the published grade and its flag intact.

### 6. Protect saved work when questions or rubrics change

Use one server-side check for changes that would remove or invalidate saved work. Only warn when work is at risk. Reuse the existing confirmation dialog, default to **Cancel**, and label the confirmation button with the action. Recheck dependencies on save and require fresh confirmation if the impact changes. Apply each confirmed change in one transaction.

**Question deletion**

Check for saved reference answers, rubrics, mapped answers, and grades. Offer **Delete question**.

> **Are you sure you want to delete this question?**
>
> This permanently removes its reference answer, rubric, mapped answers, grades, and feedback. Graider will recalculate totals and mark affected submissions as stale.

On confirmation, delete the question, reorder remaining questions, recompute totals from remaining scores, and record the deletion reason on each affected submission in one transaction. Store the reason independently of the deleted question so it survives cascading deletion. Reuse the total calculation helper and keep totals blank for incomplete work or an assignment with no scored questions.

**Completion criteria**

- An unused question deletes without a warning. A rubric alone is enough to trigger confirmation. Apply the same protection to bulk replacement and conversion to unscored context where they remove scored work.
- For all three actions, cancellation, missing required confirmation, or a failed transaction leaves all saved work intact.
- A finalized 10/10 submission loses a 5/5 question and shows 5/5 in review and 5 in CSV, with the deleted column gone. A submission missing a remaining score exports a blank total.
- Every affected submission, including manually graded and finalized work, shows **Stale** with the deleted question label until the teacher dismisses that notice or successfully regrades the full submission. Other stale reasons remain independent.

**Changes to a question’s maximum marks**

Save a new maximum directly when no saved work is affected. Otherwise offer **Change marks**.

> **Are you sure you want to change the marks for this question?**
>
> Graider will proportionally adjust the rubric and existing scores for this question, recalculate totals, and mark affected grades as stale.

After confirmation, multiply criterion maxima and awarded criterion scores by the new question maximum divided by the old maximum. Update the saved criterion breakdowns as well as the live rubric. Use decimal arithmetic, distribute rounding differences deterministically, and recalculate question and submission totals in one transaction. Preserve feedback, teacher edits, and finalization status.

**Completion criteria**

- Changing a question from 10 to 5 marks scales rubric maxima of 6 and 4 to 3 and 2. A student awarded 4 and 3 receives 2 and 1.5. Review and CSV agree and other questions retain their scores.
- Test fractional allocations, full credit, zero, and incomplete scores. Valid rubrics still sum exactly to the new maximum. No score exceeds its adjusted maximum. Blank marks remain blank.
- If the original rubric is incomplete, preserve its proportions without filling gaps. If positive criterion allocations cannot fit at two-decimal precision, explain the issue and leave all data intact.
- Mark every affected manual or AI grade **Stale**, including finalized grades. An unchanged maximum never warns or rescales. Cancel leaves everything intact.

**Rubric edits**

Check whether adding, editing, deleting, or regenerating criteria would affect saved grades or replace existing rubric work. Reuse the confirmation dialog and API checks. Show one warning for a bulk action.

> **Are you sure you want to change this rubric?**
>
> Existing grades may no longer match the rubric. Graider will mark affected grades as stale and keep their saved scores and feedback.

**Completion criteria**

- Initial rubric creation, harmless reordering, and unchanged saves proceed without warnings. A change affecting graded work or replacing saved criteria requires confirmation.
- Editing criterion points never rescales other criteria, question maxima, awarded scores, or submission totals. Keep the rubric used for each published grade available for review, even if a criterion is deleted.
- Preserve existing rubric-total checks for new grading. Stale grades remain reviewable and exportable. Only an explicit regrade or teacher edit replaces saved marks or feedback.

### 7. Merge the submission queue and student review list into one Submissions page

Make **Submissions** the single assignment submission list. Move review progress and CSV export onto the existing submissions page. Put **Add submissions**, **Grade all**, and **Export CSV** above the table. Collapse manual entry, file uploads, CSV imports, and import history under **Add**. Reuse `SubmissionTable`, live job progress, error messages, grading eligibility checks, and regrade confirmations. Return per-student flag counts using aggregate queries in the submissions API.

Keep the individual student review page for inspecting answers, editing mapped answers, editing marks and feedback, and finalizing. Replace the two back links with **Back to submissions**. Update dashboard links, workflow navigation, and page titles to point to the combined student list.

Give the submissions GET endpoint a dedicated summary serializer and frontend type. Select only the fields needed for identification, scores, status, source, dates, actions, and flag counts. Keep full answers and original file links on the teacher-scoped detail and review endpoints. Update the OpenAPI response schema.

**Completion criteria**

- One responsive table supports intake, progress tracking, Grade, Regrade, Review, and assignment-wide CSV export. Clearly label export scope when the student list is filtered.
- A submissions API test with a distinctive student response verifies that the list omits `raw_response_text`, answer excerpts, and file links. The owning teacher can still read the response in individual review. Another teacher cannot access either view.
- Redirect the old assignment-level `/review` route to `/submissions`. Existing `/review/:submissionId` links still open individual student review.
- Returning from student review via the back link or browser Back restores that assignment’s search, filters, sort order, and scroll position. Verify this with a filtered, sorted student list after a review save.
- Sort both ways by student name, student number, numeric grade, displayed status, upload source, submission date, and each of the **Extraction**, **Grading**, and **Stale** counts. Show highest counts first on initial flag sort. Keep missing grades last, distinguish zero from ungraded, and break ties by name and ID.
- Combine name or number search with status, upload source, grade range or ungraded, submission date range, and flag filters. Support any flag, no flags, or selected flag types. Show the matching count and a Reset button.
- One question can count toward all three flag types independently. Include deletion notices in the stale count even after the question is gone. Refresh counts and statuses after review saves, job updates, and relevant assignment changes while preserving active filters and sorting.
- Keyboard users can sort and filter. Screen readers announce the active sort direction and result count.

### 8. Store, validate, render, and edit mixed text and LaTeX

Store each question, context block, reference answer, rubric description, mapped answer, or feedback field as one editable string in its existing text field. Use `\(...\)` for inline math and `\[...\]` for display math. Pass the saved string directly to the grader. Keep formula order and line breaks intact. Generate formatted output in the browser only.

- **Student input.** Preserve the original upload or pasted text. During mapping, transcribe notation faithfully, retain mistakes, and flag ambiguous symbols. Keep readable work available for grading even if the notation is malformed.
- **AI output.** Use Pydantic to check response structure and balanced delimiters. Share the delimiter check with teacher API validation. Surface malformed spans for correction and preserve their source. Delimiter checks cannot establish mathematical correctness or KaTeX compatibility.
- **Teacher edits.** Show formatted content by default. Click or tab into the bordered field to edit the source with live preview and math shortcuts. Leaving the field shows formatted content and keeps the draft until Save. Highlight errors while typing and protect unsaved drafts.
- **Rendering.** Use one shared KaTeX component with trust disabled. Render only explicitly delimited math. Catch errors per expression, show the affected source as escaped text with a brief warning, and keep the surrounding content readable. Grading can run before anyone opens the UI.

**Completion criteria**

- AI output uses plain text for ordinary arithmetic and LaTeX where layout matters, such as stacked fractions, roots, and multi-line derivations.
- Mixed prose, currency, and math survive save and reload. Cancel restores the saved source, and navigation protects dirty edits.
- Tests cover pasted student notation, malformed AI output, and teacher edits. Unsupported commands or unmatched delimiters leave the rest of the answer readable and editable. All applicable flags stay visible during preview.

### 9. Remove AI job data when deleting an assignment

Delete the assignment’s AI job trees in the same transaction as the assignment. Replace the current behavior that leaves detached jobs containing student responses. Cover batch parents, individual jobs, saved inputs, mapping checkpoints, and provider outputs. Reuse the worker’s coordination lock so a late response cannot recreate deleted work. Retain usage accounting for quotas and billing. After publication, remove superseded text from job input snapshots, step checkpoints and provider attempts across all workflows. Include earlier saved answers captured by regrades. Test interrupted and failed jobs so retries cannot restore content a teacher has since replaced.

**Completion criteria**

- A test deletes an assignment with a synthetic student response and verifies that its jobs, steps, attempts, and targets are gone. Another assignment’s jobs and all usage records survive.
- A late worker response cannot restore deleted content. A rolled-back deletion preserves the assignment, jobs, and uploads.
- Confirm deletion still removes assignment files, submission uploads, and original CSVs only after commit. Document the distinction between clearing active application data and provider backup retention.

### 10. Verify the complete workflow and update documentation

Exercise a synthetic assignment and submissions through review, finalization, CSV, retry, and deletion. Verify assignment deletion removes its original file, submission uploads, and CSVs after commit. Update README, architecture, grading, setup, roadmap, and privacy disclosures for PDF sharing, retention, limits, costs, and teacher review. Distinguish simulated checks from measured handwriting accuracy.

**Completion criteria**

- A synthetic workflow proves that a flagged assignment question blocks progression until approval and a flagged submission answer proceeds through grading, finalization, and export.
- Verify the generic warnings, proportional changes to question marks, independent rubric edits, and consistent review and CSV totals after deletion. Document when teachers will see each warning and which grades change.
- Verify through the API that the student list omits student response content and assignment deletion removes associated uploads and AI job data while preserving usage accounting.
- Documentation explains how teacher saves and regrades replace marks and feedback, the three flag types, sorting, teacher approval, math editing, supported inputs, both upload settings, file retention, and any unmeasured accuracy or performance limits.
