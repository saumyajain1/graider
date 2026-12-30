import { ProviderNotice } from '../components/ProviderNotice'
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
  canRegrade,
  refresh,
}: {
  answer: SubmissionAnswerPart
  submissionId: number
  locked: boolean
  canRegrade: boolean
  refresh: () => Promise<void>
}) {
  const jobs = useAIJobs()
  const drafts = useDraftSaves()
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
  const { protect, dialog, rememberTrigger } = useSavedWorkConfirmation()
  const grade = useMutation({
    mutationFn: () => protect((version) => gradeSubmission(submissionId, true, version, answer)),
    onSuccess: (job) => {
      jobs.track(job)
    },
    onError: () => jobs.refresh(),
  })
  useDraft(`correction-${answer.id}`, {
    dirty,
    validate: () => {},
    save: () => (dirty ? save.mutateAsync(value) : Promise.resolve()),
  })
  const busy =
    locked || save.isPending || grade.isPending || Boolean(jobs.forSubmission(submissionId))
  return (
    <div className="mt-3 space-y-3 text-sm text-slate-700">
      {dialog}
      <MathField
        id={`answer-${answer.id}`}
        aria-label="Student answer"
        rows={4}
        value={value}
        placeholder="No readable answer saved."
        disabled={busy}
        onChange={(source) => {
          save.reset()
          grade.reset()
          setCorrection(
            source === saved
              ? null
              : { text: source, version: correction?.version ?? answer.updated_at },
          )
        }}
        className="rounded-xl border border-slate-300 p-3"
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
            Save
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
        {canRegrade && (
          <button
            type="button"
            disabled={busy || drafts.hasChanges}
            className="rounded-lg border border-fuchsia-300 bg-white px-3 py-1.5 font-semibold text-fuchsia-900 disabled:opacity-50"
            onClickCapture={rememberTrigger}
            onClick={() => grade.mutate()}
          >
            Regrade
          </button>
        )}
      </div>
      {canRegrade && (
        <p className="mt-1 text-sm text-slate-600">
          <ProviderNotice action="regrade" />
        </p>
      )}
      {save.isSuccess && !dirty && !grade.isSuccess && (
        <p role="status">Answer saved. Marks change only after a regrade or manual edit.</p>
      )}
      {(save.isError || grade.isError) && (
        <p role="alert" className="text-rose-700">
          {getApiErrorMessage(save.error ?? grade.error)}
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

function ReviewEditor({
  question,
  referenceAnswer,
  answerPart,
  gradingResult,
  isBusy,
  onSave,
  onTotal,
  submissionId,
  finalized,
  refresh,
}: {
  submissionId: number
  finalized: boolean
  refresh: () => Promise<void>
  question: RubricQuestion
  referenceAnswer: string
  answerPart?: SubmissionAnswerPart
  gradingResult?: GradingResult
  isBusy: boolean
  onSave: (payload: ReviewPayload) => Promise<unknown>
  onTotal: (questionId: number, total: number | null) => void
}) {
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
    onTotal(question.question_part_id, total)
  }, [onTotal, question.question_part_id, total])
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
      className="rounded-[1.75rem] border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="text-xs font-semibold tracking-[0.18em] text-slate-400 uppercase">
            {question.display_label}
          </p>
          <h2 className="mt-2 font-['Space_Grotesk'] text-2xl font-bold text-slate-950">
            <MathText>{question.question_text}</MathText>
          </h2>
        </div>
        <p
          className="rounded-full bg-fuchsia-50 px-4 py-2 text-sm font-semibold text-fuchsia-800"
          aria-live="polite"
        >
          Question total: {total === null ? 'Incomplete' : (total / 100).toFixed(2)}
          {Number(max) > 0 ? ` / ${max}` : ' · total not set'}
        </p>
      </div>
      <div className="mt-5 grid gap-4 lg:grid-cols-2">
        <div className="rounded-xl bg-slate-50 p-4">
          <h3 className="text-sm font-semibold text-slate-700">Student answer</h3>
          {answerPart && (answerPart.extraction_issue || answerPart.mapping_issue) && (
            <section className="mt-2 space-y-2 rounded-xl bg-amber-100 px-3 py-3 text-sm text-amber-950 wrap-anywhere">
              <h4 className="font-bold">Extraction issues</h4>
              {answerPart.extraction_issue && (
                <div>
                  <strong>Transcription · {answerPart.extraction_status}</strong>
                  <p className="whitespace-pre-wrap">{answerPart.extraction_issue}</p>
                  {!finalized && (
                    <button
                      className="underline"
                      type="button"
                      onClick={() => document.getElementById(`answer-${answerPart.id}`)?.focus()}
                    >
                      Check transcription
                    </button>
                  )}
                </div>
              )}
              {answerPart.mapping_issue && (
                <div>
                  <strong>Question match</strong>
                  <p className="whitespace-pre-wrap">{answerPart.mapping_issue}</p>
                  <button
                    className="underline"
                    type="button"
                    onClick={() => {
                      const original = document.getElementById('original-submission')
                      const text = original?.querySelector('details')
                      if (text) text.open = true
                      original?.focus()
                      original?.scrollIntoView({ block: 'center' })
                    }}
                  >
                    Compare with original submission
                  </button>
                </div>
              )}
            </section>
          )}
          {gradingResult?.needs_review && (
            <div className="mt-2 rounded-xl bg-purple-100 px-3 py-2 text-sm text-purple-950">
              <strong>
                <span aria-hidden="true">◆ </span>Grading
              </strong>
              <p className="mt-1 whitespace-pre-wrap">
                {gradingResult.reasoning_summary || 'Review the suggested marks before finalizing.'}
              </p>
            </div>
          )}
          {answerPart ? (
            <MappedAnswerEditor
              answer={answerPart}
              submissionId={submissionId}
              locked={isBusy || finalized}
              canRegrade={Boolean(gradingResult) && validSetup}
              refresh={refresh}
            />
          ) : (
            <p className="mt-2">Read the original submission below to grade manually.</p>
          )}
        </div>
        <details className="rounded-xl bg-slate-50 p-4">
          <summary className="cursor-pointer text-sm font-semibold text-slate-700">
            Reference answer
          </summary>
          <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-slate-600">
            <MathText>{referenceAnswer || 'No reference answer has been added yet.'}</MathText>
          </p>
        </details>
      </div>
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
      {gradingResult?.teacher_edited && (
        <p className="mt-4 text-sm font-medium text-slate-700">Edited by teacher</p>
      )}
      {gradingResult?.confidence_score != null ? (
        <p className="mt-4 text-sm text-slate-600">
          AI confidence: {gradingResult.confidence_score}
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
      <fieldset disabled={isBusy || !validSetup} className="mt-5 space-y-4">
        <legend className="text-base font-semibold text-slate-900">
          Rubric marks and feedback
        </legend>
        {criteria.map((criterion, index) => {
          const row = draft.rows.find((item) => item.criterion_id === criterion.criterion_id)
          if (!row) return null
          return (
            <section
              key={criterion.criterion_id}
              className="grid items-center gap-3 border-b border-slate-200 py-3 lg:grid-cols-[1fr_auto_1.15fr]"
            >
              <div className="min-w-0">
                {criterion.title && (
                  <h3 className="font-semibold text-slate-950">{criterion.title}</h3>
                )}
                <MathText>{criterion.description}</MathText>
                {'origin' in criterion &&
                  criterion.origin === 'automatic' &&
                  row.score !== null &&
                  Number(row.score) === 0 && (
                    <p className="mt-2 rounded-lg bg-slate-100 p-2 text-xs text-slate-700">
                      Automatic zero · 5/5 confidence in applying the no-readable-work rule. This
                      does not assess transcription accuracy.
                    </p>
                  )}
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
            Saved question score{' '}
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
        {!aggregate && (
          <p className="text-sm text-slate-600" aria-live="polite">
            {entered} of {criteria.length} criterion scores entered.{' '}
            {total === null
              ? `Partial total: ${(partialTotal / 100).toFixed(2)} marks.`
              : `Total: ${(total / 100).toFixed(2)} / ${max}.`}
          </p>
        )}
        <label className="block text-sm font-medium text-slate-700">
          Overall feedback for {question.display_label}
          <MathField
            key={saved}
            rows={3}
            value={draft.feedback}
            onChange={(source) => setDraft((current) => ({ ...current, feedback: source }))}
            className="mt-2 block w-full rounded-xl border border-slate-300 px-3 py-2"
          />
        </label>
        <label className="inline-flex items-center gap-3 text-sm font-medium text-slate-700">
          <input
            type="checkbox"
            checked={draft.needsReview}
            onChange={(event) =>
              setDraft((current) => ({ ...current, needsReview: event.target.checked }))
            }
          />
          Keep this grading flag for review
        </label>
        <div>
          <button
            type="submit"
            className="rounded-lg bg-slate-950 px-3 py-1.5 text-sm font-semibold text-white transition hover:bg-fuchsia-700 disabled:opacity-60"
          >
            {isBusy ? 'Saving…' : 'Save'}
          </button>
        </div>
      </fieldset>
      {gradingResult?.reasoning_summary ? (
        <details className="mt-4 text-sm text-slate-600">
          <summary className="cursor-pointer font-medium">AI grading reasoning</summary>
          <p className="mt-2 whitespace-pre-wrap">
            <MathText>{gradingResult.reasoning_summary}</MathText>
          </p>
        </details>
      ) : null}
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

  const [draftTotals, setDraftTotals] = useState<Record<number, number | null>>({})
  const onTotal = useCallback(
    (id: number, total: number | null) =>
      setDraftTotals((current) => (current[id] === total ? current : { ...current, [id]: total })),
    [],
  )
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

  return (
    <div className="space-y-8">
      <AIJobNotice job={job} />
      <section className="grid gap-6 xl:grid-cols-[1.1fr_0.9fr]">
        <div className="rounded-[2rem] border border-slate-200 p-6">
          <p className="text-sm font-semibold tracking-[0.18em] text-slate-400 uppercase">
            Student review
          </p>
          <h1 className="mt-3 section-title">{submission.student_name}</h1>
          <p className="mt-3 text-sm leading-6 text-slate-600">
            Review saved grades or enter marks manually. Edit scores and feedback for each rubric
            criterion, save your changes, and finalize when the result is ready to export.
          </p>

          <div className="mt-5 flex flex-wrap gap-3 text-xs font-semibold">
            <span className="rounded-full bg-slate-100 px-3 py-1 text-slate-600">
              {assignment.title}
            </span>
            <span className="rounded-full bg-slate-100 px-3 py-1 text-slate-600">
              Status: {formatStatus(submission.grading_status)}
            </span>
            <span className="rounded-full bg-emerald-50 px-3 py-1 text-emerald-700">
              Saved total {submission.total_score ?? 'Incomplete'}
            </span>
          </div>
        </div>

        <div className="rounded-[2rem] bg-slate-950 px-6 py-7 text-white">
          <p className="text-sm font-semibold tracking-[0.18em] text-fuchsia-200/65 uppercase">
            Review status
          </p>
          {submission.grading_status === 'finalized' && !drafts.hasChanges ? (
            <>
              <h2 className="font-bold text-lg">Finalized</h2>
              <p className="my-3 text-sm">
                Reopen to correct answers or regrade. Your marks and feedback will stay in place.
              </p>
              <button
                type="button"
                className="rounded-lg bg-white px-3 py-1.5 text-sm font-semibold text-slate-950"
                disabled={reopen.isPending}
                onClick={() => reopen.mutate()}
              >
                Reopen
              </button>
            </>
          ) : (
            <>
              <h2 className="mt-3 font-['Space_Grotesk'] text-3xl font-bold">
                Mark this review complete
              </h2>
              <p className="mt-4 text-sm leading-6 text-fuchsia-100/72">
                Finalize saves your edits, checks that every question is scored, and marks this
                submission complete. Clear the Grading flags first. Extraction notes can stay.
                Editing a finalized review reopens it.
              </p>
              <button
                type="button"
                disabled={
                  finalizeMutation.isPending ||
                  updateMutation.isPending ||
                  drafts.isSaving ||
                  !grading.questions.length ||
                  submission.grading_status === 'grading' ||
                  Boolean(jobs.forSubmission(submission.id))
                }
                onClick={() => finalizeMutation.mutate()}
                className="mt-6 inline-flex rounded-lg bg-white px-3 py-1.5 text-sm font-semibold text-slate-950 transition hover:bg-fuchsia-100 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {finalizeMutation.isPending ? 'Finalizing...' : 'Finalize'}
              </button>
            </>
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

      <section
        id="original-submission"
        tabIndex={-1}
        className="rounded-2xl border border-slate-200 bg-white p-5"
      >
        <div className="flex flex-wrap justify-between gap-3 text-sm">
          <p>
            <strong>Student number:</strong> {submission.student_identifier || 'Not provided'}
          </p>
          <p aria-live="polite">
            <strong>Draft assignment total:</strong>{' '}
            {(
              Object.values(draftTotals).reduce<number>((sum, total) => sum + (total ?? 0), 0) / 100
            ).toFixed(2)}{' '}
            /{' '}
            {grading.questions.reduce((sum, question) => sum + Number(question.max_marks ?? 0), 0)}
            {grading.questions.some((question) => draftTotals[question.question_part_id] == null)
              ? ' · incomplete'
              : ''}
          </p>
        </div>
        {submission.raw_response_text && (
          <details className="mt-4" open={!grading.answer_parts.length}>
            <summary className="cursor-pointer text-sm font-semibold text-slate-700">
              {grading.answer_parts.length
                ? 'Original response'
                : 'Original response for manual grading'}
            </summary>
            <p className="mt-3 whitespace-pre-wrap text-sm leading-6 text-slate-600">
              {submission.raw_response_text}
            </p>
          </details>
        )}
        {submission.response_file_url ? (
          <a
            href={submission.response_file_url}
            className="mt-3 inline-block text-sm text-fuchsia-700 underline"
          >
            {submission.response_filename || 'Download original submission'}
          </a>
        ) : null}

        {submission.ingestion_notes ? (
          <p className="mt-3 text-sm text-amber-800">{submission.ingestion_notes}</p>
        ) : null}
        {submission.last_error ? (
          <p role="alert" className="mt-3 text-sm text-rose-700">
            {submission.last_error}
          </p>
        ) : null}
      </section>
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
            submissionId={submission.id}
            finalized={submission.grading_status === 'finalized'}
            refresh={refreshReviewData}
            answerPart={answerPartsByQuestionId.get(question.question_part_id)}
            onSave={(payload) => updateMutation.mutateAsync(payload)}
            onTotal={onTotal}
          />
        ))}
        {!grading.questions.length ? (
          <p className="rounded-2xl bg-slate-50 p-6 text-sm text-slate-600">
            Add scored questions and their rubric to start reviewing this submission.
          </p>
        ) : null}
      </section>

      <div className="flex flex-wrap gap-3">
        <WorkflowBack to={`/assignments/${assignment.id}/submissions`}>
          Back to submissions
        </WorkflowBack>
      </div>
    </div>
  )
}
