import { ReviewNavigation } from '../components/ReviewNavigation'
import { ReviewSplit, ReviewSplitProvider } from '../components/ReviewSplit'
import type { ReviewProgress } from '../lib/reviewLayout'
import { AIButton } from '../components/AIButton'
import { keys, refreshWorkspace } from '../api/queries'
import { useSavedWorkConfirmation } from '../hooks/useSavedWorkConfirmation'
import { MathField, MathText } from '../components/MathText'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useParams } from 'react-router-dom'

import { getAssignment } from '../api/assignments'
import { ApiError } from '../api/client'
import { useAIJobs } from '../hooks/useAIJobs'
import { AIJobNotice } from '../components/AIJobNotice'
import { getApiErrorMessage } from '../api/errors'
import {
  dismissRemovedQuestion,
  reopenSubmission,
  finalizeSubmission,
  saveCorrection,
  gradeSubmission,
  getSubmissionGrading,
  saveQuestionReview,
  type CriterionReview,
  type GradingResult,
  type SubmissionAnswerPart,
} from '../api/grading'
import type { StudentSubmission } from '../api/submissions'
import { type RubricQuestion } from '../api/rubrics'
import { QueryError } from '../components/QueryError'
import { WorkflowBack } from '../components/WorkflowNavigation'
import { useDraft, useDraftSaves } from '../hooks/useDraftSaves'
import { formatStatus } from '../lib/format'

type ReviewPayload = {
  question_part_id: number
  grade_updated_at: string | null
  criterion_results?: CriterionReview[]
  score?: string | null
  feedback: string
  needs_review: boolean
}

function scoreCents(value: string | null, max: string): number | null {
  if (value === null || !/^\d+(?:\.\d{1,2})?$/.test(value.trim())) return null
  const cents = Math.round(Number(value) * 100)
  return cents >= 0 && cents <= Math.round(Number(max) * 100) ? cents : null
}

function MappedAnswerEditor({
  answer,
  submissionId,
  locked,
  refresh,
}: {
  answer: SubmissionAnswerPart
  submissionId: number
  locked: boolean
  refresh: () => Promise<void>
}) {
  const saved = answer.answer_text
  const [correction, setCorrection] = useState<{ text: string; version: string } | null>(null)
  const value = correction?.text ?? saved
  const dirty = value !== saved
  const save = useMutation({
    mutationFn: (text: string) =>
      saveCorrection(
        submissionId,
        { ...answer, updated_at: correction?.version ?? answer.updated_at },
        text,
      ),
    onSuccess: async () => {
      await refresh()
      setCorrection(null)
    },
  })
  useDraft(`correction-${answer.id}`, {
    dirty,
    validate: () => {},
    save: () => (dirty ? save.mutateAsync(value) : Promise.resolve()),
  })
  const busy = locked || save.isPending
  return (
    <div className="mt-3 space-y-3 text-sm text-slate-700">
      <MathField
        id={`answer-${answer.id}`}
        aria-label="Student answer"
        rows={3}
        value={value}
        placeholder="No readable answer saved."
        disabled={busy}
        onChange={(source) => {
          save.reset()
          setCorrection(
            source === saved
              ? null
              : { text: source, version: correction?.version ?? answer.updated_at },
          )
        }}
        className="min-h-20 max-h-80 rounded-xl border border-slate-300 p-3 [field-sizing:content]"
      />
      {dirty && (
        <p>Saving keeps the current marks. Regrade separately to score the edited answer.</p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {!locked && (
          <button
            type="button"
            disabled={busy || !dirty}
            onClick={() => save.mutate(value)}
            className="rounded-lg bg-slate-900 px-3 py-1.5 font-semibold text-white disabled:opacity-50"
          >
            Save answer
          </button>
        )}
        {dirty && (
          <button
            type="button"
            disabled={busy}
            className="underline"
            onClick={() => {
              setCorrection(null)
              save.reset()
            }}
          >
            Cancel
          </button>
        )}
      </div>
      {save.isSuccess && !dirty && (
        <p role="status">Answer saved. Marks change only after a regrade or manual edit.</p>
      )}
      {save.isError && (
        <p role="alert" className="text-rose-700">
          {getApiErrorMessage(save.error)}
          {save.error instanceof ApiError && save.error.status === 409 && (
            <button
              type="button"
              className="ml-2 underline"
              onClick={async () => {
                await refresh()
                setCorrection(null)
                save.reset()
              }}
            >
              Discard answer draft and reload
            </button>
          )}
        </p>
      )}
    </div>
  )
}

function OriginalSubmission({ submission }: { submission: StudentSubmission }) {
  return (
    <div className="mt-2 space-y-2 text-sm">
      {submission.raw_response_text && (
        <p
          tabIndex={0}
          className="max-h-60 overflow-auto whitespace-pre-wrap [overflow-wrap:anywhere]"
        >
          {submission.raw_response_text}
        </p>
      )}
      {submission.response_file_url && (
        <a
          href={submission.response_file_url}
          className="block text-fuchsia-800 underline [overflow-wrap:anywhere]"
        >
          Download original file
        </a>
      )}
      {!submission.raw_response_text && !submission.response_file_url && (
        <p>No original submission available.</p>
      )}
    </div>
  )
}

function ReviewEditor({
  question,
  referenceAnswer,
  answerPart,
  gradingResult,
  isBusy,
  onSave,
  onProgress,
  submission,
  finalized,
  refresh,
}: {
  submission: StudentSubmission
  finalized: boolean
  refresh: () => Promise<void>
  question: RubricQuestion
  referenceAnswer: string
  answerPart?: SubmissionAnswerPart
  gradingResult?: GradingResult
  isBusy: boolean
  onSave: (payload: ReviewPayload) => Promise<unknown>
  onProgress: (questionId: number, progress: ReviewProgress) => void
}) {
  const jobs = useAIJobs()
  const drafts = useDraftSaves()
  const { protect, dialog, rememberTrigger } = useSavedWorkConfirmation()
  const grade = useMutation({
    mutationFn: (answer: SubmissionAnswerPart) =>
      protect((version) => gradeSubmission(submission.id, true, version, answer)),
    onSuccess: (job) => jobs.track(job),
    onError: () => jobs.refresh(),
  })
  const [showOriginal, setShowOriginal] = useState(false)
  const issueCount = [answerPart?.extraction_issue, answerPart?.mapping_issue].filter(
    Boolean,
  ).length
  const gradingBusy = isBusy || grade.isPending || Boolean(jobs.forSubmission(submission.id))
  const aggregate = Boolean(gradingResult && !gradingResult.criterion_results.length)
  const criteria = gradingResult
    ? gradingResult.criterion_results
    : question.criteria.map((criterion) => ({
        criterion_id: criterion.id,
        title: criterion.title,
        description: criterion.description,
        max_points: criterion.max_points,
        score: null,
        feedback: '',
      }))
  const saved = JSON.stringify({
    version: gradingResult?.updated_at ?? null,
    score: gradingResult?.score ?? null,
    rows: criteria.map((row) => ({
      criterion_id: row.criterion_id,
      score: row.score,
      feedback: row.feedback,
    })),
    feedback: gradingResult?.feedback ?? '',
    needsReview: gradingResult?.needs_review ?? false,
  })
  const [draft, setDraft] = useState<{
    version: string | null
    score: string | null
    rows: CriterionReview[]
    feedback: string
    needsReview: boolean
  }>(() => JSON.parse(saved))
  const [error, setError] = useState<string | null>(null)
  const [baseline, setBaseline] = useState(saved)
  const dirty = JSON.stringify(draft) !== baseline
  const [conflict, setConflict] = useState(false)
  useEffect(() => {
    if (!dirty && saved !== baseline) {
      setDraft(JSON.parse(saved))
      setBaseline(saved)
      setError(null)
    }
  }, [saved, baseline, dirty])

  const scores = draft.rows.map((row) =>
    scoreCents(
      row.score,
      criteria.find((criterion) => criterion.criterion_id === row.criterion_id)?.max_points ?? '0',
    ),
  )
  const entered = scores.filter((score) => score !== null).length
  const partialTotal = scores.reduce<number>((sum, score) => sum + (score ?? 0), 0)
  const total = aggregate
    ? scoreCents(draft.score, gradingResult!.max_score)
    : criteria.length > 0 && entered === criteria.length
      ? partialTotal
      : null
  const max = gradingResult?.max_score ?? question.max_marks
  const rubricMax = criteria.reduce((sum, row) => sum + Math.round(Number(row.max_points) * 100), 0)
  const validSetup = Number(max) > 0 && (aggregate || rubricMax === Math.round(Number(max) * 100))
  useEffect(() => {
    onProgress(question.question_part_id, { total, flagged: draft.needsReview })
  }, [onProgress, question.question_part_id, total, draft.needsReview])
  const editRow = (id: number, changes: Partial<CriterionReview>) =>
    setDraft((current) => ({
      ...current,
      rows: current.rows.map((row) => (row.criterion_id === id ? { ...row, ...changes } : row)),
    }))
  const payload = {
    question_part_id: question.question_part_id,
    grade_updated_at: draft.version,
    ...(aggregate ? { score: draft.score } : { criterion_results: draft.rows }),
    feedback: draft.feedback,
    needs_review: draft.needsReview,
  }
  const validate = () => {
    if (!validSetup)
      throw new Error(
        'Set valid question marks and rubric allocations before saving review scores.',
      )
    if (
      draft.rows.some(
        (row) =>
          row.score !== null &&
          scoreCents(
            row.score,
            criteria.find((criterion) => criterion.criterion_id === row.criterion_id)!.max_points,
          ) === null,
      )
    )
      throw new Error(
        'Each score must be between zero and its criterion maximum, with at most two decimal places.',
      )
  }
  const saveDraft = async () => {
    try {
      await onSave(payload)
      setBaseline(JSON.stringify(draft))
      setConflict(false)
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) setConflict(true)
      throw error
    }
  }
  useDraft(`review-${question.question_part_id}`, {
    dirty,
    validate,
    save: saveDraft,
  })
  return (
    <form
      id={`review-${question.question_part_id}`}
      tabIndex={-1}
      aria-label={question.display_label}
      onSubmit={(event) => {
        event.preventDefault()
        try {
          validate()
          setError(null)
          void saveDraft().catch(() => {})
        } catch (error) {
          setError(error instanceof Error ? error.message : 'Could not save review.')
        }
      }}
      className="scroll-mt-24 rounded-3xl border border-slate-200 bg-white p-4 shadow-sm md:p-5 focus:outline-none"
    >
      {dialog}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 basis-full sm:flex-1 [overflow-wrap:anywhere]">
          <p className="text-xs font-semibold tracking-[0.18em] text-slate-400 uppercase">
            {question.display_label}
          </p>
          <h2 className="font-['Space_Grotesk'] text-xl font-bold text-slate-950">
            <MathText>{question.question_text}</MathText>
          </h2>
        </div>
        <p
          className="flex flex-wrap items-center gap-2 text-sm font-semibold text-fuchsia-800"
          aria-live="polite"
        >
          {gradingResult?.teacher_edited && (
            <span className="text-xs font-medium text-slate-500">Edited by teacher</span>
          )}
          <span className="rounded-full bg-fuchsia-50 px-3 py-1.5">
            {total === null ? 'Incomplete' : (total / 100).toFixed(2)}
            {Number(max) > 0 ? ` / ${max}` : ' · total not set'}
          </span>
        </p>
      </div>
      <ReviewSplit
        heading={answerPart ? 'Student answer' : 'Original submission'}
        collapsedSummary={
          <>
            {issueCount > 0 && (
              <span className="rounded-full bg-amber-100 px-2.5 py-1 text-xs font-semibold text-amber-950">
                {issueCount} extraction {issueCount === 1 ? 'issue' : 'issues'}
              </span>
            )}
            {draft.needsReview && (
              <span className="rounded-full bg-purple-100 px-2.5 py-1 text-xs font-semibold text-purple-950">
                1 grading flag
              </span>
            )}
          </>
        }
        panel={
          <>
            {answerPart && submission.raw_response_text ? (
              <div className="flex flex-wrap gap-1 border-b border-slate-200 pb-1">
                {[false, true].map((original) => (
                  <button
                    key={String(original)}
                    type="button"
                    aria-pressed={showOriginal === original}
                    onClick={() => setShowOriginal(original)}
                    className="rounded-md px-2 py-1 text-xs font-semibold text-slate-600 hover:bg-slate-200 aria-pressed:bg-purple-100 aria-pressed:text-purple-900"
                  >
                    {original ? 'Original' : 'Reference answer'}
                  </button>
                ))}
              </div>
            ) : (
              <h3 className="font-semibold">Reference answer</h3>
            )}
            {answerPart && showOriginal && submission.raw_response_text ? (
              <OriginalSubmission submission={submission} />
            ) : (
              <>
                <div className="max-h-60 overflow-auto whitespace-pre-wrap leading-6">
                  <MathText>
                    {referenceAnswer || 'No reference answer has been added yet.'}
                  </MathText>
                </div>
                {answerPart && !submission.raw_response_text && submission.response_file_url && (
                  <OriginalSubmission submission={submission} />
                )}
              </>
            )}
            {answerPart && issueCount > 0 && (
              <details className="mt-2 rounded-lg bg-amber-100 text-sm text-amber-950 [overflow-wrap:anywhere]">
                <summary className="cursor-pointer rounded-lg px-3 py-2 font-semibold">
                  Extraction issues ({issueCount})
                </summary>
                <div className="space-y-1 px-3 pb-2">
                  {answerPart.extraction_issue && (
                    <p className="whitespace-pre-wrap">
                      <strong>
                        {answerPart.extraction_status === 'partial'
                          ? 'Partially readable'
                          : answerPart.extraction_status === 'unreadable'
                            ? 'Unreadable answer'
                            : 'Uncertain transcription'}
                      </strong>
                      {' · '}
                      {answerPart.extraction_issue}
                    </p>
                  )}
                  {answerPart.mapping_issue && (
                    <p className="whitespace-pre-wrap">
                      <strong>Uncertain question match</strong>
                      {' · '}
                      {answerPart.mapping_issue}
                    </p>
                  )}
                </div>
              </details>
            )}

            {draft.needsReview && (
              <div className="rounded-lg bg-purple-100 px-3 py-2 text-purple-950">
                <strong>Grading review required</strong>
                <p className="mt-1 whitespace-pre-wrap">
                  <MathText>
                    {gradingResult?.reasoning_summary ||
                      'Check the marks and clear the flag before finalizing.'}
                  </MathText>
                </p>
              </div>
            )}
            {!draft.needsReview && gradingResult?.reasoning_summary && (
              <details>
                <summary className="cursor-pointer font-semibold">AI grading reasoning</summary>
                <p className="mt-2 whitespace-pre-wrap">
                  <MathText>{gradingResult.reasoning_summary}</MathText>
                </p>
              </details>
            )}
            {gradingResult?.confidence_score != null && (
              <p className="text-xs text-slate-600">
                AI confidence: {gradingResult.confidence_score}
              </p>
            )}
          </>
        }
      >
        {answerPart ? (
          <MappedAnswerEditor
            answer={answerPart}
            submissionId={submission.id}
            locked={gradingBusy || finalized}
            refresh={refresh}
          />
        ) : (
          <OriginalSubmission submission={submission} />
        )}
      </ReviewSplit>
      {gradingResult?.stale_reasons?.length ? (
        <p className="mt-4 rounded-xl bg-blue-50 px-4 py-3 text-sm text-blue-950">
          <strong>Stale</strong> · {gradingResult.stale_reasons.join(' · ')}
          {gradingResult.stale_reasons.includes('Rubric changed') && (
            <span className="mt-1 block">
              The marks and feedback below use the rubric saved with this grade.
            </span>
          )}
        </p>
      ) : null}
      {!validSetup ? (
        <p role="alert" className="mt-4 text-sm text-amber-800">
          Set positive question marks and matching rubric allocations before saving criterion
          grades.
        </p>
      ) : null}
      {conflict && (
        <button
          type="button"
          className="mt-3 text-sm underline"
          onClick={async () => {
            await refresh()
            setDraft(JSON.parse(baseline))
            setConflict(false)
          }}
        >
          Discard grade draft and reload
        </button>
      )}
      <fieldset disabled={gradingBusy || !validSetup} className="mt-4 min-w-0 space-y-2">
        <legend className="text-base font-semibold text-slate-900">
          Rubric marks and feedback
        </legend>
        {criteria.map((criterion, index) => {
          const row = draft.rows.find((item) => item.criterion_id === criterion.criterion_id)
          if (!row) return null
          return (
            <section
              key={criterion.criterion_id}
              className="grid items-center gap-3 border-b border-slate-200 py-2 lg:grid-cols-[1fr_auto_1.15fr]"
            >
              <div className="min-w-0">
                {criterion.title && (
                  <h3 className="font-semibold text-slate-950">{criterion.title}</h3>
                )}
                <MathText>{criterion.description}</MathText>
              </div>
              <label className="inline-flex items-center gap-2 text-sm tabular-nums">
                <span className="sr-only">
                  Score for {criterion.title || 'criterion ' + (index + 1)}
                </span>
                <input
                  type="number"
                  min="0"
                  max={criterion.max_points}
                  step="0.01"
                  value={row.score ?? ''}
                  onChange={(event) =>
                    editRow(criterion.criterion_id, { score: event.target.value || null })
                  }
                  className="w-20 rounded-lg border border-slate-300 bg-white p-2 text-center font-semibold"
                />
                <span>/ {Number(criterion.max_points)}</span>
              </label>
              <div className="min-w-0 text-sm">
                <MathField
                  placeholder="Feedback"
                  aria-label={'Feedback for ' + (criterion.title || 'criterion ' + (index + 1))}
                  key={saved}
                  rows={2}
                  value={row.feedback}
                  onChange={(source) => editRow(criterion.criterion_id, { feedback: source })}
                  className="rounded-lg border border-slate-300 bg-white p-2 placeholder:text-slate-400"
                />
              </div>
            </section>
          )
        })}
        {aggregate && (
          <label>
            Score{' '}
            <input
              className="w-24 rounded-lg border p-2"
              type="number"
              min="0"
              max={max ?? undefined}
              step="0.01"
              value={draft.score ?? ''}
              onChange={(event) => setDraft({ ...draft, score: event.target.value || null })}
            />{' '}
            / {max}
          </label>
        )}
        {!aggregate && !criteria.length ? (
          <p className="text-sm text-slate-600">
            Add rubric criteria to this question to enter grades.
          </p>
        ) : null}
        {!aggregate && total === null && (
          <p className="text-sm text-slate-600" aria-live="polite">
            {entered} of {criteria.length} criterion scores entered. Partial total:{' '}
            {(partialTotal / 100).toFixed(2)} marks.
          </p>
        )}
        <label className="block text-sm font-medium text-slate-700">
          Overall feedback for {question.display_label}
          <MathField
            key={saved}
            rows={2}
            value={draft.feedback}
            onChange={(source) => setDraft((current) => ({ ...current, feedback: source }))}
            className="mt-2 block max-h-80 min-h-14 w-full rounded-xl border border-slate-300 px-3 py-2 [field-sizing:content]"
          />
        </label>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <label className="inline-flex items-center gap-2 text-sm font-medium text-slate-700">
            <input
              type="checkbox"
              checked={draft.needsReview}
              onChange={(event) =>
                setDraft((current) => ({ ...current, needsReview: event.target.checked }))
              }
            />
            Flag for review
          </label>
          <div className="flex flex-wrap gap-2">
            <button
              type="submit"
              className="rounded-lg bg-slate-950 px-3 py-1.5 text-sm font-semibold text-white hover:bg-fuchsia-700 disabled:opacity-60"
            >
              {isBusy ? 'Saving…' : 'Save grade'}
            </button>
            {answerPart && gradingResult && validSetup && !finalized && (
              <AIButton
                busy={grade.isPending}
                disabled={gradingBusy || drafts.hasChanges}
                className="rounded-lg px-3 py-1.5"
                onClickCapture={rememberTrigger}
                onClick={() => grade.mutate(answerPart)}
              >
                Regrade
              </AIButton>
            )}
          </div>
        </div>
      </fieldset>
      {grade.isError && (
        <p role="alert" className="mt-3 text-sm text-rose-700">
          {getApiErrorMessage(grade.error)}
        </p>
      )}
      {error ? (
        <p role="alert" className="mt-3 text-sm text-rose-700">
          {error}
        </p>
      ) : null}
    </form>
  )
}

export function SubmissionReviewPage() {
  const { assignmentId, submissionId } = useParams()
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [submissionId])
  const queryClient = useQueryClient()
  const drafts = useDraftSaves()
  const jobs = useAIJobs()
  const job = jobs.latestForSubmission(Number(submissionId))
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [hideHelp, setHideHelp] = useState(false)
  const [statusMessage, setStatusMessage] = useState<string | null>(null)

  const assignmentQuery = useQuery({
    queryKey: keys.assignment(assignmentId),
    queryFn: () => getAssignment(assignmentId!),
    enabled: Boolean(assignmentId),
  })

  const gradingQuery = useQuery({
    queryKey: keys.review(submissionId),
    refetchOnMount: 'always',
    queryFn: () => getSubmissionGrading(Number(submissionId)),
    enabled: Boolean(submissionId),
    retry: (failures, error) =>
      !(error instanceof ApiError && error.status === 200) && failures < 2,
  })

  const refreshReviewData = async () => {
    await refreshWorkspace(queryClient, assignmentId, submissionId)
  }

  const updateMutation = useMutation({
    mutationFn: (payload: ReviewPayload) => saveQuestionReview(Number(submissionId), payload),
    onSuccess: async () => {
      setErrorMessage(null)
      setStatusMessage('Review changes saved.')
      await refreshReviewData()
    },
    onError: (error) => {
      setStatusMessage(null)
      setErrorMessage(getApiErrorMessage(error))
    },
  })

  const reopen = useMutation({
    mutationFn: () => reopenSubmission(Number(submissionId)),
    onSuccess: async () => {
      setStatusMessage('Reopened for review. Marks and feedback kept.')
      setErrorMessage(null)
      await refreshReviewData()
    },
    onError: (error) => setErrorMessage(getApiErrorMessage(error)),
  })
  const finalizeMutation = useMutation({
    mutationFn: async () => {
      await drafts.saveAll({ dirtyOnly: true })
      return finalizeSubmission(Number(submissionId))
    },
    onSuccess: async () => {
      setErrorMessage(null)
      setStatusMessage('Submission finalized.')
      await refreshReviewData()
    },
    onError: (error) => {
      setStatusMessage(null)
      setErrorMessage(getApiErrorMessage(error))
    },
  })

  const [progress, setProgress] = useState<Record<number, ReviewProgress>>({})
  const onProgress = useCallback((id: number, next: ReviewProgress) => {
    setProgress((current) =>
      current[id]?.total === next.total && current[id]?.flagged === next.flagged
        ? current
        : { ...current, [id]: next },
    )
  }, [])
  const grading = gradingQuery.data
  const answerPartsByQuestionId = useMemo(() => {
    return new Map(
      (grading?.answer_parts ?? []).map((answerPart) => [answerPart.question_part_id, answerPart]),
    )
  }, [grading?.answer_parts])

  if (assignmentQuery.isPending || gradingQuery.isPending) {
    return <div className="text-sm text-slate-600">Loading submission review...</div>
  }

  if (assignmentQuery.isError || gradingQuery.isError) {
    return (
      <div className="space-y-5">
        <h1 className="section-title">Could not load submission review</h1>
        <QueryError
          error={assignmentQuery.error || gradingQuery.error}
          onRetry={() => {
            void assignmentQuery.refetch()
            void gradingQuery.refetch()
          }}
        />
        <WorkflowBack to={`/assignments/${assignmentId}/submissions`}>
          Back to submissions
        </WorkflowBack>
      </div>
    )
  }

  const assignment = assignmentQuery.data
  const submission = grading?.submission

  if (!assignment || !submission) {
    return <div className="text-sm text-rose-700">Submission not found.</div>
  }

  const maximum = grading.questions.reduce(
    (sum, q) => sum + Math.round(Number(q.max_marks ?? 0) * 100),
    0,
  )
  const points = grading.questions.reduce(
    (sum, q) => sum + (progress[q.question_part_id]?.total ?? 0),
    0,
  )
  const incomplete = grading.questions.some((q) => progress[q.question_part_id]?.total == null)
  const changedTotal =
    submission.total_score === null
      ? !incomplete
      : incomplete || Math.round(Number(submission.total_score) * 100) !== points
  const reopening = submission.grading_status === 'finalized' && !drafts.hasChanges
  return (
    <div className="min-w-0 space-y-3">
      <AIJobNotice job={job} />
      <section className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-200 bg-white px-5 py-4">
        <div className="min-w-0 [overflow-wrap:anywhere]">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="section-title">{submission.student_name}</h1>
            <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-700">
              {formatStatus(submission.grading_status)}
            </span>
          </div>
          <p className="mt-1 text-sm text-slate-600">
            {assignment.title}
            {submission.student_identifier && ` · #${submission.student_identifier}`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-4">
          <div aria-live="polite" className="text-right text-sm tabular-nums">
            <p className="font-semibold">
              {changedTotal ? 'Draft' : 'Total'} {(points / 100).toFixed(2)} / {maximum / 100}
              {incomplete ? ' · incomplete' : ''}
            </p>
            {changedTotal && (
              <p className="text-xs text-slate-500">
                {submission.total_score === null
                  ? 'Saved grade incomplete'
                  : `Saved ${submission.total_score}`}
              </p>
            )}
          </div>
          {reopening ? (
            <button
              type="button"
              className="workflow-button"
              disabled={reopen.isPending}
              onClick={() => reopen.mutate()}
              title="Reopen to correct answers or regrade. Marks and feedback stay in place."
            >
              Reopen
            </button>
          ) : (
            <div
              className="group relative"
              onMouseEnter={() => setHideHelp(false)}
              onFocus={() => setHideHelp(false)}
              onKeyDown={(event) => {
                if (event.key === 'Escape') setHideHelp(true)
              }}
            >
              <button
                type="button"
                aria-describedby="finalize-help"
                disabled={
                  finalizeMutation.isPending ||
                  updateMutation.isPending ||
                  drafts.isSaving ||
                  !grading.questions.length ||
                  submission.grading_status === 'grading' ||
                  Boolean(jobs.forSubmission(submission.id))
                }
                onClick={() => finalizeMutation.mutate()}
                className="rounded-lg bg-slate-950 px-4 py-2 text-sm font-semibold text-white transition hover:bg-fuchsia-800 disabled:opacity-60"
              >
                {finalizeMutation.isPending ? 'Finalizing…' : 'Finalize'}
              </button>
              <div
                id="finalize-help"
                role="tooltip"
                hidden={hideHelp}
                className="invisible absolute right-0 top-full z-20 w-64 max-w-[65vw] pt-2 group-hover:visible group-focus-within:visible"
              >
                <p className="rounded-xl bg-slate-950 p-3 text-sm text-white shadow-lg">
                  Saves edits and marks the submission complete. Score every question and clear
                  grading flags first. Extraction issues can stay. Saving a grade change reopens the
                  review.
                </p>
              </div>
            </div>
          )}
        </div>
      </section>
      {errorMessage ? (
        <div
          role="alert"
          className="rounded-2xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700"
        >
          {errorMessage}
        </div>
      ) : null}

      {Object.entries(submission.removed_questions ?? {}).map(([id, label]) => (
        <div
          key={id}
          className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-blue-50 px-4 py-3 text-sm text-blue-950"
        >
          <p>
            <strong>Stale</strong> · Question {label} was removed. Totals now use the remaining
            questions.
          </p>
          <button
            type="button"
            className="font-semibold underline"
            onClick={async () => {
              try {
                await dismissRemovedQuestion(submission.id, id)
                await refreshReviewData()
              } catch (error) {
                setErrorMessage(getApiErrorMessage(error))
              }
            }}
          >
            Dismiss
          </button>
        </div>
      ))}
      {statusMessage ? (
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700">
          {statusMessage}
        </div>
      ) : null}

      {submission.ingestion_notes && (
        <p className="text-sm text-amber-800">{submission.ingestion_notes}</p>
      )}
      {submission.last_error && (
        <p role="alert" className="text-sm text-rose-700">
          {submission.last_error}
        </p>
      )}
      <ReviewNavigation
        questions={grading.questions}
        answers={answerPartsByQuestionId}
        progress={progress}
      />
      <ReviewSplitProvider>
        <section className="space-y-4">
          {grading.questions.map((question) => (
            <ReviewEditor
              key={question.question_part_id}
              question={question}
              referenceAnswer={
                grading.reference_answers.find(
                  (answer) => answer.question_part_id === question.question_part_id,
                )?.answer_text ?? ''
              }
              gradingResult={grading.grading_results.find(
                (result) => result.question_part_id === question.question_part_id,
              )}
              isBusy={
                reopen.isPending ||
                drafts.isSaving ||
                updateMutation.isPending ||
                finalizeMutation.isPending
              }
              submission={submission}
              finalized={submission.grading_status === 'finalized'}
              refresh={refreshReviewData}
              answerPart={answerPartsByQuestionId.get(question.question_part_id)}
              onSave={(payload) => updateMutation.mutateAsync(payload)}
              onProgress={onProgress}
            />
          ))}
          {!grading.questions.length ? (
            <div className="rounded-2xl bg-slate-50 p-6 text-sm text-slate-600">
              Add scored questions and their rubric to start reviewing this submission.
              <OriginalSubmission submission={submission} />
            </div>
          ) : null}
        </section>
      </ReviewSplitProvider>
      <div className="flex flex-wrap gap-3">
        <WorkflowBack to={`/assignments/${assignment.id}/submissions`}>
          Back to submissions
        </WorkflowBack>
      </div>
    </div>
  )
}
