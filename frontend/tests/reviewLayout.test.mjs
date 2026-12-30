import assert from 'node:assert/strict'
import test from 'node:test'
import { answerSplit, defaultSplit, reviewIndicators } from '../src/lib/reviewLayout.ts'

test('question indicators preserve overlapping issues and incomplete scoring', () => {
  assert.deepEqual(reviewIndicators({ total: null, flagged: true }, true), [
    'Extraction',
    'Grading',
    'Incomplete',
  ])
  assert.deepEqual(reviewIndicators({ total: 100, flagged: true }, false), ['Grading'])
  assert.deepEqual(reviewIndicators(undefined, false), ['Incomplete'])
})
test('a zero is scored and a cleared grading flag leaves extraction visible', () => {
  assert.deepEqual(reviewIndicators({ total: 0, flagged: false }, false), ['Complete'])
  assert.deepEqual(reviewIndicators({ total: 0, flagged: false }, true), ['Extraction'])
})
test('answer split starts at 70 percent, preserves minimum widths and stacks on narrow screens', () => {
  assert.equal(answerSplit(1000, defaultSplit).value, 70)
  assert.equal(answerSplit(1000, 5).value, 35)
  assert.equal(answerSplit(1000, 90).value, 74)
  assert.equal(answerSplit(650, 70).value, 60)
  assert.equal(answerSplit(609, 70), null)
})
