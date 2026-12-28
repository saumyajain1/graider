import { ApiError, apiRequest, confirmationHeaders } from './client'
import { aiAction } from './jobs'
import { isSubmissionGrading } from './reviewData'

export type ReferenceAnswerItem = {
  id: number | null
  question_part_id: number
  part_key: string
  source_label: string
  display_label: string
  question_text: string
  max_marks: string | null
  answer_text: string
  version: number | null
  source: 'ai' | 'teacher' | null
}

export type RubricCriterion = {
  id: number
  title: string
  description: string
  max_points: string
  display_order: number
  created_by_ai: boolean
  created_at: string
  updated_at: string
}

export type RubricQuestion = {
  question_part_id: number
  part_key: string
  source_label: string
  display_label: string
  question_text: string
  max_marks: string | null
  criteria: RubricCriterion[]
}

export type StudentSubmission = {
  id: number
  assignment: number
  student_name: string
  student_identifier: string
  raw_response_text: string
  response_file_url: string | null
  response_filename: string | null
  ingestion_notes: string
  upload_source: 'manual' | 'file' | 'csv'
  has_grades: boolean
  removed_questions: Record<string, string>
  grading_status: 'pending' | 'grading' | 'graded' | 'reviewed' | 'finalized' | 'failed'
  total_score: string | null
  last_error: string
  finalized_at: string | null
  created_at: string
  updated_at: string
}

export type SubmissionSummary = Pick<
  StudentSubmission,
  | 'id'
  | 'student_name'
  | 'student_identifier'
  | 'upload_source'
  | 'has_grades'
  | 'grading_status'
  | 'total_score'
  | 'finalized_at'
  | 'created_at'
> & {
  extraction_count: number
  grading_count: number
  stale_count: number
}

export type SubmissionImport = {
  id: number
  original_filename: string
  source_file_url: string
  row_count: number
  created_at: string
}

export type SubmissionAnswerPart = {
  id: number
  question_part_id: number
  part_key: string
  source_label: string
  display_label: string
  question_text: string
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
  part_key: string
  source_label: string
  display_label: string
  question_text: string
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
  reference_answers: ReferenceAnswerItem[]
}

export function listReferenceAnswers(assignmentId: string) {
  return apiRequest<ReferenceAnswerItem[]>(`/api/assignments/${assignmentId}/reference-answers`)
}

export function createReferenceAnswer(
  assignmentId: string,
  payload: { question_part_id: number; answer_text: string },
) {
  return apiRequest<ReferenceAnswerItem>(`/api/assignments/${assignmentId}/reference-answers`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updateReferenceAnswer(
  referenceAnswerId: number,
  payload: { answer_text: string; source?: 'ai' | 'teacher' },
) {
  return apiRequest<ReferenceAnswerItem>(`/api/reference-answers/${referenceAnswerId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export function generateReferenceAnswers(
  assignmentId: string,
  payload?: { question_part_id?: number; replace_existing?: boolean },
) {
  return aiAction(`/api/assignments/${assignmentId}/reference-answers/generate`, payload ?? {})
}

export function listRubric(assignmentId: string) {
  return apiRequest<RubricQuestion[]>(`/api/assignments/${assignmentId}/rubric`)
}

export function createRubricCriterion(
  assignmentId: string,
  payload: {
    question_part_id: number
    title: string
    description: string
    max_points: string
  },
  version?: string,
) {
  return apiRequest<RubricCriterion>(`/api/assignments/${assignmentId}/rubric`, {
    headers: confirmationHeaders(version),
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updateRubricCriterion(
  criterionId: number,
  payload: Partial<Pick<RubricCriterion, 'title' | 'description' | 'max_points'>>,
  version?: string,
) {
  return apiRequest<RubricCriterion>(`/api/rubric-criteria/${criterionId}`, {
    headers: confirmationHeaders(version),
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export function deleteRubricCriterion(criterionId: number, version?: string) {
  return apiRequest<void>(`/api/rubric-criteria/${criterionId}`, {
    headers: confirmationHeaders(version),
    method: 'DELETE',
  })
}

export function generateRubric(
  assignmentId: string,
  payload?: { question_part_id?: number; replace_existing?: boolean },
  version?: string,
) {
  return aiAction(`/api/assignments/${assignmentId}/rubric/generate`, payload ?? {}, version)
}

export function listSubmissions(assignmentId: string) {
  return apiRequest<SubmissionSummary[]>(`/api/assignments/${assignmentId}/submissions`)
}

export function listSubmissionImports(assignmentId: string) {
  return apiRequest<SubmissionImport[]>(`/api/assignments/${assignmentId}/imports`)
}

export function createSubmission(
  assignmentId: string,
  payload: {
    student_name: string
    student_identifier?: string
    raw_response_text?: string
    response_file?: File | null
  },
) {
  const formData = new FormData()
  formData.append('student_name', payload.student_name)
  formData.append('student_identifier', payload.student_identifier ?? '')
  formData.append('raw_response_text', payload.raw_response_text ?? '')
  if (payload.response_file) {
    formData.append('response_file', payload.response_file)
  }

  return apiRequest<StudentSubmission>(`/api/assignments/${assignmentId}/submissions`, {
    method: 'POST',
    body: formData,
  })
}

export function importSubmissionsCsv(assignmentId: string, file: File) {
  const formData = new FormData()
  formData.append('file', file)

  return apiRequest<StudentSubmission[]>(
    `/api/assignments/${assignmentId}/submissions/import-csv`,
    {
      method: 'POST',
      body: formData,
    },
  )
}

export function getSubmission(submissionId: number) {
  return apiRequest<StudentSubmission>(`/api/submissions/${submissionId}`)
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
  const data = await apiRequest<unknown>(`/api/submissions/${submissionId}/grading`)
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
    grade_updated_at?: string | null
    criterion_results: CriterionReview[]
    feedback: string
    needs_review: boolean
  },
) {
  return apiRequest<GradingResult>(`/api/submissions/${submissionId}/grading`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export function updateGradingResult(
  gradingResultId: number,
  payload: {
    score?: string | null
    feedback?: string
    needs_review?: boolean
  },
) {
  return apiRequest<GradingResult>(`/api/grading-results/${gradingResultId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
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
