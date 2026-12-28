import assert from 'node:assert/strict'
import test from 'node:test'
import { canApprove, needsApproval } from '../src/lib/questionReview.ts'

const question = {
  part_type: 'question',
  max_marks: '3.00',
  uncertainty_reason: 'Check the exponent.',
  teacher_approved: false,
}

test('flagged questions require positive saved marks and explicit approval', () => {
  assert.equal(canApprove(question, true), false)
  for (const marks of [null, '', '0', '-1']) {
    assert.equal(canApprove({ ...question, max_marks: marks }, false), false)
  }
  assert.equal(canApprove(question, false), true)
  assert.equal(needsApproval(question), true)
  assert.equal(needsApproval({ ...question, teacher_approved: true }), false)
  assert.equal(needsApproval({ ...question, uncertainty_reason: '' }), false)
})

test('unscored shared context needs review even without marks', () => {
  const context = { ...question, part_type: 'context', max_marks: null }
  assert.equal(needsApproval(context), true)
  assert.equal(canApprove(context, false), true)
  assert.equal(canApprove(context, true), false)
})
