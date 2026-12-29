import { apiRequest } from './client'
import { aiAction } from './jobs'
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

export function listReferenceAnswers(assignmentId: string) {
  return apiRequest<ReferenceAnswerItem[]>(`/api/assignments/${assignmentId}/reference-answers`)
}

export function saveReferenceAnswer(questionId: number, answer_text: string) {
  return apiRequest<ReferenceAnswerItem>(`/api/questions/${questionId}/reference-answer`, {
    method: 'PUT',
    body: JSON.stringify({ answer_text }),
  })
}

export function generateReferenceAnswers(
  assignmentId: string,
  payload?: { question_part_id?: number; replace_existing?: boolean },
) {
  return aiAction(`/api/assignments/${assignmentId}/reference-answers/generate`, payload ?? {})
}
