import { apiRequest, confirmationHeaders } from './client'
import { aiAction } from './jobs'

export type QuestionPart = {
  id: number
  assignment: number
  part_key: string
  source_label: string
  display_label: string
  parent_key: string
  part_type: 'context' | 'question'
  text: string
  max_marks: string | null
  display_order: number
  created_by_ai: boolean
  uncertainty_reason: string
  teacher_approved: boolean
  created_at: string
  updated_at: string
}

export function listQuestions(assignmentId: string) {
  return apiRequest<QuestionPart[]>(`/api/assignments/${assignmentId}/questions`)
}

export function createQuestion(
  assignmentId: string,
  payload: {
    source_label?: string
    parent_key?: string
    text: string
    max_marks: string | null
    part_type: 'context' | 'question'
  },
) {
  return apiRequest<QuestionPart>(`/api/assignments/${assignmentId}/questions`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updateQuestion(
  questionId: number,
  payload: {
    approve_version?: string
    source_label?: string
    parent_key?: string
    text: string
    max_marks: string | null
    part_type: 'context' | 'question'
  },
  version?: string,
) {
  return apiRequest<QuestionPart>(`/api/questions/${questionId}`, {
    headers: confirmationHeaders(version),
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export function deleteQuestion(questionId: number, version?: string) {
  return apiRequest<void>(`/api/questions/${questionId}`, {
    headers: confirmationHeaders(version),
    method: 'DELETE',
  })
}

export function reorderQuestions(assignmentId: string, questionIds: number[]) {
  return apiRequest<QuestionPart[]>(`/api/assignments/${assignmentId}/questions/reorder`, {
    method: 'POST',
    body: JSON.stringify({ question_ids: questionIds }),
  })
}

export function approveQuestion(question: QuestionPart) {
  return apiRequest<QuestionPart>(`/api/questions/${question.id}`, {
    method: 'PATCH',
    body: JSON.stringify({ approve_version: question.updated_at }),
  })
}

export function generateQuestions(
  assignmentId: string,
  replaceExisting: boolean,
  usePdf: boolean,
  version?: string,
) {
  return aiAction(
    `/api/assignments/${assignmentId}/questions/generate`,
    {
      replace_existing: replaceExisting,
      use_pdf: usePdf,
    },
    version,
  )
}
