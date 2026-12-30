import assert from 'node:assert/strict'
import test from 'node:test'
import { changes, validateInstructions } from '../src/lib/preferences.ts'
const saved = {
  mode: 'balanced',
  grading_instructions: '',
  feedback_instructions: '',
  feedback_tone: 'supportive_professional',
  feedback_detail: 'concise',
  improvement_suggestions: true,
  policies: [],
}
test('each field is independently editable and reset uses server defaults', () => {
  const custom = {
    mode: 'strict',
    grading_instructions: 'Show work',
    feedback_instructions: 'Use bullets',
    feedback_tone: 'direct',
    feedback_detail: 'detailed',
    improvement_suggestions: false,
    policies: ['require_units'],
  }
  for (const [key, value] of Object.entries(custom))
    assert.deepEqual(changes(saved, { ...saved, [key]: value }), { [key]: value })
  assert.deepEqual(changes(custom, saved), saved)
})
test('cosmetic changes and reordered policies do not dirty the editor', () => {
  const base = {
    ...saved,
    grading_instructions: '  Δ\r\nwork',
    policies: ['method_credit', 'require_units'],
  }
  assert.deepEqual(
    changes(base, {
      ...base,
      grading_instructions: 'Δ\nwork ',
      policies: [...base.policies].reverse(),
    }),
    {},
  )
})
test('preserve long migrated text and focus the first invalid updated field', () => {
  const old = { ...saved, grading_instructions: 'x'.repeat(4100) }
  assert.equal(validateInstructions(changes(old, { ...old, mode: 'strict' })), undefined)
  assert.equal(
    validateInstructions({ grading_instructions: 'x'.repeat(4001) }),
    'grading_instructions',
  )
  assert.equal(
    validateInstructions({ feedback_instructions: 'x'.repeat(2001) }),
    'feedback_instructions',
  )
  assert.equal(validateInstructions({ feedback_instructions: '🙂'.repeat(2000) }), undefined)
})
