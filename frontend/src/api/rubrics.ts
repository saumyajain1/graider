import { apiRequest, confirmationHeaders } from './client'
import { aiAction } from './jobs'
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

export function listRubric(assignmentId: string) {
  return apiRequest<RubricQuestion[]>(`/api/assignments/${assignmentId}/rubric`)
}

export function createRubricCriterion(
  payload: {
    question_part_id: number
    title: string
    description: string
    max_points: string
  },
  version?: string,
) {
  const { question_part_id, ...fields } = payload
  return apiRequest<RubricCriterion>(`/api/questions/${question_part_id}/rubric-criteria`, {
    headers: confirmationHeaders(version),
    method: 'POST',
    body: JSON.stringify(fields),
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
