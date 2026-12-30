import assert from 'node:assert/strict'
import test from 'node:test'
import { providerNotice } from '../src/lib/providerNotice.ts'

const mixed = {
  question_generation: 'OpenAI',
  reference_answer: 'Claude (Anthropic)',
  rubric_generation: 'OpenAI',
  answer_mapping: 'Claude (Anthropic)',
  submission_grading: 'OpenAI',
}
test('PDF disclosure names the recipient for each file and distinguishes scoring', () => {
  assert.match(providerNotice('assignment', mixed), /entire assignment PDF to OpenAI/)
  assert.match(providerNotice('submission', mixed), /entire student PDF.*Claude \(Anthropic\)/)
  assert.match(providerNotice('grading', mixed), /Claude \(Anthropic\).*OpenAI.*saved answer/)
  assert.match(providerNotice('grading', mixed), /Regrades use your saved edits/)
})
test('independent artifact choices and fallback avoid guessing a provider', () => {
  assert.match(providerNotice('reference', mixed), /Claude/)
  assert.match(providerNotice('rubric', mixed), /OpenAI/)
  assert.doesNotMatch(
    providerNotice('rubric', { ...mixed, rubric_generation: 'Unavailable' }),
    /to Unavailable/,
  )
  assert.match(providerNotice('assignment'), /entire assignment PDF/)
})
