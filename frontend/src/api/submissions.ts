import { apiRequest } from './client'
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

export function listSubmissions(assignmentId: string) {
  return apiRequest<SubmissionSummary[]>(`/api/assignments/${assignmentId}/submissions`)
}

export function listSubmissionImports(assignmentId: string) {
  return apiRequest<SubmissionImport[]>(`/api/assignments/${assignmentId}/submission-imports`)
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

  return apiRequest<SubmissionImport>(`/api/assignments/${assignmentId}/submission-imports`, {
    method: 'POST',
    body: formData,
  })
}

export function exportUrl(id: number) {
  return `/api/assignments/${id}/export.csv`
}
