import type { AIProviders } from '../lib/providerNotice'
import { apiRequest } from './client'
export function getUploadLimits() {
  return apiRequest<{
    assignment_bytes: number
    submission_bytes: number
    ai_providers: AIProviders
  }>('/api/upload-limits')
}
export type AssignmentSummary = Pick<
  Assignment,
  | 'id'
  | 'course_name'
  | 'title'
  | 'status'
  | 'approval_pending'
  | 'question_count'
  | 'submission_count'
  | 'created_at'
  | 'updated_at'
>

export type GradingPreferences = {
  mode: 'strict' | 'balanced' | 'lenient'
  grading_instructions: string
  feedback_tone: 'supportive_professional' | 'direct' | 'encouraging'
  feedback_detail: 'concise' | 'detailed'
  improvement_suggestions: boolean
  feedback_instructions: string
  policies: Array<
    | 'method_credit'
    | 'alternative_methods'
    | 'require_units'
    | 'reasoning_credit'
    | 'require_working'
    | 'ignore_spelling'
  >
}

export type Assignment = {
  grading_defaults: GradingPreferences
  grading_preferences: GradingPreferences
  preferences_version: number
  id: number
  title: string
  course_name: string
  description: string
  raw_assignment_text: string
  source_file_url: string | null
  source_filename: string | null
  uses_pdf: boolean
  readiness: {
    questions_ready: boolean
    reference_answers_ready: boolean
    rubric_ready: boolean
    can_grade: boolean
    issues: { code: string; question_id: number | null; display_label: string; message: string }[]
  }
  approval_pending: boolean
  ingestion_notes: string
  status: string
  question_count: number
  submission_count: number
  created_at: string
  updated_at: string
}

export type AssignmentPayload = {
  title: string
  course_name: string
  description: string
  raw_assignment_text: string
  source_file?: File | null
  source_text_mode?: 'file' | 'text'
}

function toAssignmentFormData(payload: AssignmentPayload) {
  const formData = new FormData()
  formData.append('title', payload.title)
  formData.append('course_name', payload.course_name)
  formData.append('description', payload.description)
  formData.append('raw_assignment_text', payload.raw_assignment_text)
  if (payload.source_text_mode) formData.append('source_text_mode', payload.source_text_mode)

  if (payload.source_file) {
    formData.append('source_file', payload.source_file)
  }

  return formData
}

export function listAssignments() {
  return apiRequest<AssignmentSummary[]>('/api/assignments')
}

export function getAssignment(assignmentId: string) {
  return apiRequest<Assignment>(`/api/assignments/${assignmentId}`)
}

export function createAssignment(payload: AssignmentPayload) {
  return apiRequest<Assignment>('/api/assignments', {
    method: 'POST',
    body: toAssignmentFormData(payload),
  })
}

export function updateAssignment(assignmentId: string, payload: AssignmentPayload) {
  return apiRequest<Assignment>(`/api/assignments/${assignmentId}`, {
    method: 'PATCH',
    body: toAssignmentFormData(payload),
  })
}

export function updateGradingPreferences(
  assignmentId: string,
  preferencesVersion: number,
  changes: Partial<GradingPreferences>,
) {
  return apiRequest<Assignment>(`/api/assignments/${assignmentId}`, {
    method: 'PATCH',
    body: JSON.stringify({ preferences_version: preferencesVersion, grading_preferences: changes }),
  })
}

export function deleteAssignment(assignmentId: string) {
  return apiRequest<void>(`/api/assignments/${assignmentId}`, {
    method: 'DELETE',
  })
}

export function previewAssignmentSource(assignmentId: string, file: File) {
  const body = new FormData()
  body.append('source_file', file)
  return apiRequest<{ extracted_text: string; ingestion_notes: string }>(
    `/api/assignments/${assignmentId}/source-preview`,
    { method: 'POST', body },
  )
}
