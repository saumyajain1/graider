# Grading workflow and processing

The teacher prepares the grading inputs, AI proposes criterion scores, and the teacher reviews the published result. All AI actions are background jobs; manual editing and finalization remain normal requests.

## Teacher workflow

```mermaid
flowchart LR
    Source["Assignment text or TXT/PDF"] --> Questions["Questions and marks"]
    Questions --> References["Reference answers"]
    References --> Rubric["Rubric criteria and points"]
    Rubric --> Intake["Student submissions or CSV"]
    Intake --> Grade["Background grading"]
    Grade --> Review["Editable criterion review"]
    Review --> Finalize["Finalize"]
    Finalize --> Export["CSV results"]
```

### Prepare the marking guide

1. Paste assignment text, upload TXT or PDF, or add questions by hand. Saved text takes priority. **Extract from PDF** sends the entire private document to the displayed provider (OpenAI or Claude by Anthropic), including page images and handwritten notes. Replacing a file or editing the source does not regenerate questions automatically.
2. Compare the extraction with the downloaded original. Check the extracted order, shared context, labels and marks. Context is unscored. Check the reason beside each uncertain item against the original. Save corrections, supply missing positive marks and **approve each flagged item** even if it looks right. Pending approval blocks later steps, including grading and student review. If the version changed, reload and check it again. When a flagged item has all required marks, **Approve** confirms your changes in one action. Use the approval button for an unchanged draft.
3. Write or generate reference answers and criteria. By default, reference generation fills gaps. Confirm before replacing saved answers. For AI grading, each scored question needs a reference and a rubric with positive allocations adding up to its maximum.

**Editing math.** Click inside a field or tab to it. Hover over ∑, focus it with the keyboard or tap it for examples. Escape closes the help. Select text and try Inline, Display, Fraction or Root. Type `\(x^2\)` within a sentence or `\[\frac{1}{2}\]` for a separate line. An opening math delimiter starts a live preview. Plain prose and dollar amounts stay plain. Check highlighted source if a formula fails. Fix unmatched delimiters before saving. A rendered formula can still be mathematically wrong. Click outside to see formatted math. Your edits stay in the draft until you choose Save.

Save and continue saves valid drafts before navigation. Follow the unsaved-work prompt to save, discard or stay. Drafts held in memory cannot survive a browser restart.

### Rubric shortcuts

A criterion needs a description and a positive point value. Leave its name empty when the description is sufficient. Names and descriptions can be edited in place. Click into a description or feedback box to access formula shortcuts. The class table labels unclear student answers **Extraction issues** and scores needing attention **Grading issues**.

### Find student work

Open **Submissions** to add individual responses, upload TXT/PDF or import a UTF-8 CSV. Include `student_name` and `response_text` (or `raw_response_text`). Student numbers are optional. For example:

```csv
student_name,student_identifier,response_text
Alex,S01,"Q1: 2 + 2 = 5"
```

Search by name or student number. Combine status, source, grade range or ungraded, submission date and flag filters. Sort either way by name, number, grade, status, source, date or any flag count. Flag columns start with the highest counts. A missing score stays last and zero sorts as a number. Open Review for student work and the original upload. Back to submissions and browser Back restore your filters, sort and position during the session.

**Grade** under Class covers eligible ungraded submissions across the assignment. **Regrade** and **Export** under Class also use assignment-wide scope, even when filters hide students.

### Which flags need action?

| Flag       | What to check                                                                                                   | Effect                                                                                                                                    |
| ---------- | --------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| Extraction | Compare unclear handwriting, symbols or question placement with the upload. Edit the answer under its question. | Readable fragments still go to grading. Correcting the text clears the transcription concern. A separate question match concern survives. |
| Grading    | Check the proposed scores and feedback. Clear the review flag after checking.                                   | An unresolved grading flag blocks finalization.                                                                                           |
| Stale      | Check the listed change, such as a revised reference, rubric, mapped answer or deleted question.                | Published marks stay available for review and export. No automatic regrade or required acknowledgement.                                   |

A question can count in all three columns. Shared grading instructions or a model or prompt change can affect many AI grades at once. Teacher-only grades are independent of AI model changes. Successful regrading against current inputs clears the corresponding stale warning. Dismiss a removed-question notice separately or regrade the full submission successfully.

If you correct a mapped answer after marking, the existing grade shows **Stale · Answer changed**. The class list counts that question once as stale. Saving the correction keeps the marks and feedback, adds no grading flag and makes no AI call. You can still finalize and export.

### Navigate the review

Use the question buttons to jump without hiding any work. The highlighted button follows scrolling. Amber indicates extraction issues, purple a grading flag, grey incomplete marks and green a complete score with no open extraction or grading flags. A question can have several dots. They follow draft marks and flags. A complete score can still be stale or unsaved.

On desktop, drag the divider between the answer and details or focus it and use the arrow keys. Double-click to restore the default 70/30 split. The browser remembers the width for other questions. **Hide details** expands the editor and keeps warning counts beside the answer heading. Amber counts reading and question matching issues. Purple shows the question’s grading flag. **Show details** restores the explanations. The rubric and feedback always use the full width. Hover over or focus **Finalize** for help.

### Save, regrade and export

On a finalized submission choose **Review**, then **Reopen**. This keeps scores and feedback, clears the completion date and lets you edit answers or regrade. Finalize again after checking the result.

- **Save answer** replaces the mapped text for that question. The original upload remains available. Marks stay as saved until you edit them or regrade. Resolve missing mappings before requesting a regrade.
- **Save grade** replaces edited scores and feedback without an AI call. Zero stays zero. Feedback cleared by the teacher stays empty. A missing score leaves the total incomplete. Saving feedback alone keeps existing marks. Use the same review page to enter marks manually without paying for an AI call.
- **Regrade** beside **Save grade** replaces marks and feedback, including teacher edits, only after successful publication. Confirm the named question or check the number of teacher-edited question grades for the student or class. If a newer save arrives during grading, the edit wins. Other students can finish.
- **Finalize** requires valid scores for every scored question and cleared grading flags. Check uncertain work even when finalization is allowed. A grade edit or successful regrade reopens the result. CSV includes every status, the current totals and question scores and feedback. Missing scores export as blanks. Check the status column before sharing results. Keep downloaded files private because they include student names and numbers.

If another tab changed the same answer or grade, the editor keeps your draft and reports the conflict. Copy anything you want to keep before choosing **Discard grade draft and reload** or **Discard answer draft and reload**. Compare against the current version and save again.

### What changes after confirmation?

When you see a change warning, **Cancel** is the default. Cancelling leaves the saved work intact. If the affected work changes before confirmation, check the new warning before proceeding.

| Teacher action                                           | When a warning appears and which grades change                                                                                                                                                                                                                                                                                             |
| -------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Delete a scored question or convert it to shared context | A saved reference, rubric, mapped answer or grade triggers confirmation. The action removes that work and feedback, recalculates totals and leaves a stale notice with the question label. Conversion keeps the text as context. An unused question needs no confirmation.                                                                 |
| Replace all questions                                    | Confirm replacement of an existing set. Successful extraction removes old questions and dependent work. Affected totals become blank. Failed replacement keeps the old set.                                                                                                                                                                |
| Change maximum marks                                     | When a rubric or grade exists, confirm proportional scaling of live criteria and published marks for that question. Halving a 10-mark maximum scales 6 and 4 to 3 and 2, and scores of 4 and 3 to 2 and 1.5. Other questions keep their marks. Totals update and affected grades become stale. An unchanged maximum needs no confirmation. |
| Edit, remove or regenerate rubric criteria               | Confirm before replacing criteria or affecting published grades. Removal has a separate warning. Each allocation changes independently. Published grades keep their saved rubric, marks and feedback. New grading requires matching totals. Reordering alone is safe.                                                                      |

Deleting a 5-mark question worth 5 from a finalized 10/10 leaves 5/5. The CSV loses that question's columns. Totals stay blank if any remaining score is missing or no scored questions remain.

### Decide what to send for another grade

For a transcription error, save the corrected answer and regrade just that question. A replacement of the whole student or class can overwrite unrelated teacher scores. If the confirmation count changes, read the updated scope before continuing. A question with several teacher-edited criteria counts once. Cancelling confirmation leaves the grades intact. A failed or interrupted job leaves the last complete grade visible.

Manual replacement also applies to shared context, question drafts, reference answers and rubrics. If you remove feedback, opening Review or exporting again will show the empty field. There is no earlier AI grade to restore. Save a private export first if you need a record of the current results.

## Admission and duplicate protection

An AI action validates teacher ownership, assignment readiness, explicit replacement/regrading, batch limits and worker readiness. Admission atomically stores an immutable snapshot, target claims and ordered steps, then returns `202` with a job ID. The frontend tracks the receipt and polls visible runnable jobs approximately every three seconds, with error backoff and no periodic polling for finished/paused work.

A [grading command](API.md#confirming-a-regrade) states whether to replace saved work. Class grading ignores display filters. First grading skips students with saved grades. A class regrade includes ungraded students and excludes finalized students. The server checks the current selection again after confirmation, even if the counts match. Cancel leaves grades and queue unchanged.

The same owner-scoped idempotency key replays the original receipt instead of creating another job. The frontend retains the key if acceptance cannot be confirmed. Active target claims prevent single/bulk overlap. Default grading selects eligible pending/failed submissions; replacing an existing grade requires explicit regrading. Default limits are ten students per batch, ten scored questions per student, three concurrent calls and three active students with PostgreSQL.

A batch parent tracks progress; each student has an independent child job. Admission validates the batch before accepting it. A student's later provider failure does not erase other students' published grades.

## What one student job does

```mermaid
flowchart TD
    Snapshot["Freeze grading inputs and AI configuration"] --> Saved{"Complete saved answers for regrading?"}
    Saved -->|Yes| Question
    Saved -->|First grade| Map["Map full response to every internal question key"]
    Map --> MapSave["Save mapping checkpoint"]
    MapSave --> Question["Next scored question"]
    Question --> Missing{"Usable answer?"}
    Missing -->|Yes| Provider["Grade with question, shared context, reference and rubric"]
    Missing -->|No| Zero["Zero per criterion and missing-answer feedback"]
    Provider --> Validate["Validate exact criteria, bounds and precision"]
    Zero --> Save["Save private question checkpoint"]
    Validate --> Save
    Save --> More{"More questions?"}
    More -->|Yes| Question
    More -->|No| Guard["Recheck inputs, claim and saved grade versions"]
    Guard --> Publish["Publish every result for this student in one transaction"]
```

**Mapping.** One request matches the full student text or original PDF to all scored questions and shared context. Missing, duplicate or unknown keys fail validation. Readable, partial, blank and unreadable answers stay distinct. The prompt asks for every mistake, line break and intermediate step to be preserved. Expand **Extraction issues** to see each warning and its reason. **Partially readable** means some work could not be transcribed. **Uncertain question match** means the work may belong to another question. The heading counts issues, while the roster counts an answer with both issues once. For text submissions, switch between **Reference answer** and **Original** to compare the saved answer with the entire submitted text. For file-only submissions, use **Download original file**. Questions without a mapped answer show the original directly. Correcting text increments the saved revision, preserves the original and leaves any placement concern visible. Handwriting accuracy remains unmeasured.

**Assignment preferences.** Existing assignments start with their old descriptions copied into grading instructions. New assignments start with empty instructions. Editing the description now changes the summary only. On **Rubric**, expand **Grading preferences** to edit these settings. Use **Insert example** in an empty field for an editable starting point. **Reset to defaults** prepares a draft. **Cancel** drops preference edits only. **Save preferences** applies them without running AI. **Save and continue** also saves pending rubric edits. Generating criteria leaves preference drafts alone. If someone else saved preferences, compare their values before keeping your edits or cancel to use the latest settings.

For a genuinely borderline answer, Balanced chooses the best-supported score, Strict the lower defensible score and Lenient the higher defensible score. Clear evidence should earn the same marks in every mode. The rubric and score limits take priority, followed by the most specific teacher rule, then the mode. Equally specific conflicting rules should trigger review.

All six optional policies start off. A teacher can award method points despite arithmetic slips, accept valid alternative approaches, require appropriate units, credit correct reasoning despite a wrong conclusion, require intermediate work for method points and ignore spelling unless assessed. These can be combined. For example, a student must show the method to earn working credit even when a calculation error is forgiven.

Feedback defaults to concise, supportive and professional, with actionable suggestions when useful. Tone, detail, suggestions and extra wording instructions affect presentation only. Changing preferences can mark existing AI feedback and grades stale and prevent older work in progress from publishing. It never schedules a regrade or clears saved marks. Fully manual grades and automatic blank-answer zeros remain independent of policy.

**Criterion grading.** The grader receives the mapped text for that question with its wording, shared context, maximum, reference, instructions and rubric. Every criterion ID must appear once with feedback and an in-range score to two decimal places at most. The model also supplies overall feedback, reasoning, confidence and a review flag.

The application checks the structure of the response and calculates totals itself. A valid response can still contain an incorrect transcription or an unfair deduction. Compare the marks with the original work and your rubric.

```text
Question score = sum of that question's criterion scores
Submission score = sum of question scores once every scored question has a score
Assignment maximum = sum of scored question maxima
```

Blank and unreadable answers receive zero and explanatory feedback without a grading call. The review shows the reason in feedback without a separate confidence badge. An unreadable response still needs a transcription check. A legible fragment still goes to the grader. Regrading retains the distinction between blank and unreadable work and keeps the two concerns separate. Ten answered questions typically use one mapping and ten scoring calls. A full regrade with saved answers skips mapping. [Configuration and token reservations](SETUP.md#upload-limits-and-ai-costs) determine what the worker can admit.

## Concurrency and publication

The worker admits students in a rolling window. With the default three-student/three-call configuration, each student advances through mapping and questions sequentially; different students overlap. When one completes, its entire result is committed and another student enters the window. Interactive answer/rubric/question jobs receive priority between grading steps, with a fairness threshold to avoid starvation.

Checkpoints are private. The frontend receives all question results for a student after publication, rather than partially replacing that student's old grade. Other students can remain queued/running. Bulk reference/rubric replacement likewise waits for all selected outputs before publishing atomically. Unrelated dirty frontend editors are preserved and refresh is deferred until drafts are resolved.

Publication rechecks saved inputs and grade versions. If a teacher saved a newer correction, the older job cannot publish over it. Published grades keep the rubric used for marking. Each teacher save or successful regrade updates one current value. Recovery copies are cleared after publication or when a job is superseded. [Deletion and retention](SETUP.md#assignment-deletion-and-ai-job-retention) also covers uploads and provider copies.

### Example from the synthetic workflow check

A teacher approves an uncertain unit in Q2. The original student work stays on the individual page. The class list contains only summary data. A partially legible Q1 answer is mapped once. The class list reports one extraction warning and one grading flag after marking. A simulated scoring failure leaves no partial grade. Resume reuses the transcription, and the teacher checks the grading flag, saves 5/5 and 1/1, then finalizes. Changing Q1 to 2.5 marks makes the saved total 3.5/3.5 for this student. A rubric title edit keeps those scores. Removing Q2 leaves 2.5/2.5 in review and 2.50 in the CSV, with no Q2 columns.

[Run the synthetic regression](../backend/apps/grading/tests/test_saved_work.py) from `backend/` with the test settings and PostgreSQL described in [Setup](SETUP.md):

```sh
python manage.py test apps.grading.tests.test_saved_work.SavedWorkTests.test_flagged_work_from_approval_through_retry_export_and_deletion --noinput
```

This check uses synthetic text and a CSV. The separate [upload tests](../backend/apps/grading/tests/test_uploads.py) exercise PDF handling, independent size limits and private downloads. [Job retention tests](../backend/apps/ai_jobs/tests/test_retention.py) cover rollback, batch deletion and another assignment surviving.

The fixture simulates extraction uncertainty, model responses, a scoring interruption and a usage receipt. It checks the app's handling of this work, including upload removal after commit. It does not measure real handwriting recognition, score agreement with teachers, latency or provider charges.

## Recovery, retries and accounting

Each step has an expiring claim and heartbeat. Usage is reserved before dispatch under short DB locks; the actual provider wait happens outside any database transaction. Successful responses are saved before advancing the checkpoint. Model/reasoning and snapshot/prompt/output versions are frozen so restart does not silently change the job recipe.

| Situation                               | Behavior                                                                                                                                      |
| --------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| Process dies before dispatch            | Recover the claim and safely continue.                                                                                                        |
| Saved response/checkpoint exists        | Reuse it and continue without repeating that provider call.                                                                                   |
| Publication is interrupted              | The transaction rolls back; publish the complete saved result on recovery.                                                                    |
| Dispatch occurred but response was lost | Pause as `needs_attention`, retain the uncertain reservation and require explicit acknowledgement before another potentially charged request. |
| Known-safe transient rejection          | Apply bounded retry/backoff, default two retries with a ten-second initial delay.                                                             |
| Token allowance exhausted               | Pause as `paused_quota`; Resume never bypasses quotas.                                                                                        |
| Unsupported saved job version           | Pause for a compatible worker or a deliberate new request.                                                                                    |
| Inputs changed                          | Mark `superseded`; start a request using the current inputs.                                                                                  |
| Cancellation                            | Stop future execution/publication; preserve published students. An in-flight charge cannot be undone.                                         |

Saved responses prevent repeat calls where their outcome is known. External requests are not guaranteed exactly once across crashes. Render sleep also stops execution; persisted work resumes after the service wakes. [Architecture](ARCHITECTURE.md) explains coordination, [benchmarks](BENCHMARKS.md) records measured timings, and [setup](SETUP.md#maintenance-and-recovery) covers operation.
