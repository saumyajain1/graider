import assert from 'node:assert/strict'
import test from 'node:test'
import { regradeImpact } from '../src/api/impact.ts'

const conflict = {
  code: 'confirmation_required',
  action: 'regrade',
  version: 'v1',
  student_count: 3,
  grade_count: 4,
  teacher_count: 1,
  target_label: 'Class',
}
test('regrade warning includes all students and edited grades', () => {
  const warning = regradeImpact(conflict)
  assert.match(warning, /3 students/)
  assert.match(warning, /4 saved/)
  assert.match(warning, /1 teacher-edited/)
})
test('ordinary conflicts and incomplete impact data cannot be confirmed', () => {
  for (const value of [
    null,
    {},
    { ...conflict, code: 'conflict' },
    { ...conflict, teacher_count: 5 },
    { ...conflict, version: '' },
  ])
    assert.equal(regradeImpact(value), null)
})
