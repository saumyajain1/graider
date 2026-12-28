import type { QuestionPart } from '../api/assignments'

type ReviewItem = Pick<
  QuestionPart,
  'uncertainty_reason' | 'teacher_approved' | 'part_type' | 'max_marks'
>

export function needsApproval(item: ReviewItem) {
  return Boolean(item.uncertainty_reason && !item.teacher_approved)
}

export function canApprove(item: ReviewItem, dirty: boolean) {
  return (
    !dirty && needsApproval(item) && (item.part_type === 'context' || Number(item.max_marks) > 0)
  )
}
