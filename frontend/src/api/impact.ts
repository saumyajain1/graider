export function regradeImpact(value: unknown): string | null {
  if (!value || typeof value !== 'object') return null
  const {
    code,
    action,
    version,
    student_count: students,
    grade_count: grades,
    teacher_count: edits,
    target_label: label,
  } = value as Record<string, unknown>
  if (
    code !== 'confirmation_required' ||
    action !== 'regrade' ||
    typeof version !== 'string' ||
    !version ||
    typeof students !== 'number' ||
    typeof grades !== 'number' ||
    typeof edits !== 'number' ||
    typeof label !== 'string' ||
    ![students, grades, edits].every(Number.isSafeInteger) ||
    students < 1 ||
    edits < 0 ||
    grades < edits
  )
    return null
  return (
    label +
    ' · ' +
    students +
    (students === 1 ? ' student' : ' students') +
    '. Regrading will replace ' +
    grades +
    (grades === 1 ? ' saved question grade, including ' : ' saved question grades, including ') +
    edits +
    (edits === 1 ? ' teacher-edited grade.' : ' teacher-edited grades.') +
    " Each student's marks and feedback change only after successful grading."
  )
}
