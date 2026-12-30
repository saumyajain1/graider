import assert from 'node:assert/strict'
import test from 'node:test'
import { isSubmissionGrading } from '../src/api/reviewData.ts'

function ungraded() {
  return {
    submission: {
      id: 1,
      assignment: 2,
      student_name: 'Student',
      grading_status: 'pending',
      total_score: null,
    },
    answer_parts: [],
    grading_results: [],
    questions: [
      {
        question_part_id: 3,
        question_text: 'Question',
        display_label: '1',
        max_marks: '5.00',
        criteria: [{ id: 4, title: 'Accuracy', description: 'Correct answer', max_points: '5.00' }],
      },
    ],
    reference_answers: [{ question_part_id: 3, answer_text: 'Reference' }],
  }
}

function graded() {
  const data = ungraded()
  data.grading_results = [
    {
      question_part_id: 3,
      max_score: '5.00',
      updated_at: '2026-10-01T12:00:00Z',
      feedback: 'Feedback',
      score: '0.00',
      criterion_results: [
        {
          criterion_id: 4,
          title: 'Accuracy',
          description: 'Correct answer',
          max_points: '5.00',
          score: '0.00',
          feedback: 'No correct answer',
        },
      ],
    },
  ]
  return data
}

test('accepts cleared feedback and incomplete scores on the current grade', () => {
  const data = graded()
  const grade = data.grading_results[0]
  grade.feedback = ''
  grade.criterion_results[0].feedback = ''
  grade.score = null
  grade.criterion_results[0].score = null
  assert.equal(isSubmissionGrading(data), true)
})

test('accepts ungraded review data and explicit zero criterion grades', () => {
  assert.equal(isSubmissionGrading(ungraded()), true)
  assert.equal(isSubmissionGrading(graded()), true)
})

test('rejects the old backend response before the page reads missing questions', () => {
  const data = ungraded()
  delete data.questions
  delete data.reference_answers
  assert.equal(isSubmissionGrading(data), false)
})

test('rejects malformed nested rubric and result arrays', () => {
  const data = ungraded()
  data.questions[0].criteria = null
  assert.equal(isSubmissionGrading(data), false)
  const result = graded()
  delete result.grading_results[0].criterion_results
  assert.equal(isSubmissionGrading(result), false)
})

test('rejects invalid score types that would crash editor formatting', () => {
  const data = graded()
  data.grading_results[0].criterion_results[0].score = 2
  assert.equal(isSubmissionGrading(data), false)
})

test('rejects non-JSON and non-object responses', () => {
  for (const value of [null, [], '<html>Error</html>', { submission: null }]) {
    assert.equal(isSubmissionGrading(value), false)
  }
})

test('review loads partial work and accepts an answer cleared by the teacher', () => {
  const review = ungraded()
  const answer = {
    question_part_id: 3,
    answer_text: '42',
    extraction_status: 'partial',
    extraction_issue: 'Unclear second line',
    mapping_issue: null,
    revision: 1,
    updated_at: '2026-10-01T12:00:00Z',
  }
  review.answer_parts = [answer]
  assert.equal(isSubmissionGrading(review), true)
  answer.answer_text = ''
  answer.extraction_status = 'blank'
  answer.extraction_issue = null
  assert.equal(isSubmissionGrading(review), true)
  answer.extraction_status = 'unknown'
  assert.equal(isSubmissionGrading(review), false)
})

test('a missing grade version cannot be mistaken for a new manual grade', () => {
  const data = graded()
  delete data.grading_results[0].updated_at
  assert.equal(isSubmissionGrading(data), false)
})

test('mapped answers require distinct nullable issues and a saved revision', () => {
  const data = ungraded()
  const answer = {
    question_part_id: 3,
    answer_text: 'x',
    extraction_status: 'readable',
    mapping_issue: 'Two labels',
    extraction_issue: null,
    revision: 1,
    updated_at: '2026-10-01T12:00:00Z',
  }
  data.answer_parts = [answer]
  assert.equal(isSubmissionGrading(data), true)
  for (const bad of [
    { revision: 0 },
    { revision: 1.1 },
    { mapping_issue: 0.8 },
    { extraction_issue: {} },
    { answer_text: '' },
    { extraction_status: 'partial' },
  ]) {
    data.answer_parts = [{ ...answer, ...bad }]
    assert.equal(isSubmissionGrading(data), false)
  }
})
