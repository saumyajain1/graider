import type { StudentSubmission } from './submissions'
import type { ReferenceAnswerItem } from './referenceAnswers'
import type { RubricQuestion } from './rubrics'
import { ApiError, apiRequest } from './client'
import { aiAction } from './jobs'
import { isSubmissionGrading } from './reviewData'

export type SubmissionAnswerPart = {
  id: number
  question_part_id: number
  answer_text: string
  extraction_status: 'readable' | 'partial' | 'blank' | 'unreadable' | ''
  extraction_reason: string
  mapping_confidence: string | null
  created_at: string
  updated_at: string
}

export type CriterionResult = {
  criterion_id: number
  title: string
  description: string
  max_points: string
  score: string | null
  feedback: string
}

export type CriterionReview = Pick<CriterionResult, 'criterion_id' | 'score' | 'feedback'>

export type GradingResult = {
  id: number
  question_part_id: number
  score: string | null
  teacher_edited: boolean
  stale_reasons: string[]
  max_score: string
  feedback: string
  criterion_results: CriterionResult[]
  reasoning_summary: string
  confidence_score: string | null
  needs_review: boolean
  created_at: string
  updated_at: string
}

export type SubmissionGrading = {
  submission: StudentSubmission
  answer_parts: SubmissionAnswerPart[]
  grading_results: GradingResult[]
  questions: RubricQuestion[]
  reference_answers: Pick<ReferenceAnswerItem, 'question_part_id' | 'answer_text'>[]
}

export function saveCorrection(
  submissionId: number,
  answer: SubmissionAnswerPart,
  correction: string,
) {
  return apiRequest<SubmissionAnswerPart>(
    `/api/submissions/${submissionId}/answers/${answer.question_part_id}`,
    {
      method: 'PATCH',
      body: JSON.stringify({ answer_text: correction, updated_at: answer.updated_at }),
    },
  )
}

export function gradePreview(path: string) {
  return apiRequest<{ teacher_count: number; grade_count: number; version: string }>(path)
}

export function regradeAnswer(submissionId: number, answer: SubmissionAnswerPart, version: string) {
  return aiAction(`/api/submissions/${submissionId}/grade`, {
    regrade: true,
    grade_version: version,
    question_part_id: answer.question_part_id,
    answer_updated_at: answer.updated_at,
  })
}

export function gradeSubmission(submissionId: number, version?: string) {
  return aiAction(`/api/submissions/${submissionId}/grade`, {
    regrade: Boolean(version),
    grade_version: version,
  })
}

export function gradeAllSubmissions(assignmentId: string, version?: string) {
  return aiAction(`/api/assignments/${assignmentId}/grade-all`, {
    regrade: Boolean(version),
    grade_version: version,
  })
}

export async function getSubmissionGrading(submissionId: number) {
  const data = await apiRequest<unknown>(`/api/submissions/${submissionId}`)
  if (!isSubmissionGrading(data)) {
    throw new ApiError('Could not load the review data. Refresh the page and try again.', 200, null)
  }
  return data
}

export function dismissRemovedQuestion(submissionId: number, questionId: string) {
  return apiRequest<void>(`/api/submissions/${submissionId}/removed-questions/${questionId}`, {
    method: 'DELETE',
  })
}

export function saveQuestionReview(
  submissionId: number,
  payload: {
    question_part_id: number
    grade_updated_at: string | null
    score?: string | null
    criterion_results?: CriterionReview[]
    feedback: string
    needs_review: boolean
  },
) {
  const { question_part_id, ...edit } = payload
  return apiRequest<GradingResult>(`/api/submissions/${submissionId}/grades/${question_part_id}`, {
    method: 'PATCH',
    body: JSON.stringify(edit),
  })
}

export function reopenSubmission(id: number) {
  return apiRequest<StudentSubmission>(`/api/submissions/${id}/reopen`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
}

export function finalizeSubmission(submissionId: number) {
  return apiRequest<StudentSubmission>(`/api/submissions/${submissionId}/finalize`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
}
