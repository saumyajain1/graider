import assert from 'node:assert/strict'
import test from 'node:test'

import {
  filterAndSort,
  flagTypes,
  initialView,
  labels,
  nextSort,
  submissionRow,
} from '../src/lib/submissionList.ts'

function student(id, changes = {}, job) {
  return submissionRow(
    {
      id,
      student_name: 'Sam',
      student_identifier: 'SN-' + id,
      grading_status: 'pending',
      upload_source: 'manual',
      total_score: null,
      created_at: new Date(2026, 1, 12, 23, 59).toISOString(),
      extraction_count: 0,
      grading_count: 0,
      stale_count: 0,
      ...changes,
    },
    job,
  )
}
function visible(rows, changes) {
  const view = initialView()
  view.filters = { ...view.filters, ...changes }
  return filterAndSort(rows, view).map((r) => r.id)
}

test('numeric marks keep zero ahead of missing grades in both directions', () => {
  const rows = [
    student(1),
    student(3, { total_score: '12.25' }),
    student(2, { total_score: '2.00' }),
    student(4, { total_score: '0.00' }),
  ]
  let view = nextSort(initialView(), 'total_score')
  assert.deepEqual(
    filterAndSort(rows, view).map((row) => row.id),
    [4, 2, 3, 1],
  )
  view = nextSort(view, 'total_score')
  assert.deepEqual(
    filterAndSort(rows, view).map((row) => row.id),
    [3, 2, 4, 1],
  )
  assert.deepEqual(visible(rows, { grade: 'range', min: '0', max: '0' }), [4])
  assert.deepEqual(visible(rows, { grade: 'ungraded' }), [1])
  assert.deepEqual(visible(rows, { grade: 'range', min: '2', max: '12.25' }), [2, 3])
})

test('every column sorts in both directions with stable name and ID ties', () => {
  const base = student(7, { total_score: '0.00', student_name: 'Same', student_identifier: 'SN-2' })
  const later = student(4, {
    total_score: '10.00',
    student_name: 'Zoe',
    student_identifier: 'SN-10',
    grading_status: 'reviewed',
    upload_source: 'file',
    created_at: new Date(2026, 1, 13, 0, 1).toISOString(),
    extraction_count: 1,
    grading_count: 2,
    stale_count: 3,
  })
  const rows = [later, base, { ...base, id: 5 }]
  for (const key of Object.keys(labels)) {
    const view = nextSort(initialView(), key)
    assert.equal(view.descending, flagTypes.includes(key) || key === 'student_name')
    const ids = (descending) => filterAndSort(rows, { ...view, descending }).map((row) => row.id)
    const first = key === 'upload_source' ? [4, 5, 7] : [5, 7, 4]
    assert.deepEqual(ids(false), first, key)
    assert.deepEqual(ids(true), key === 'upload_source' ? [5, 7, 4] : [4, 5, 7], key)
  }
  assert.equal(rows[0].id, 4)
})

test('name or number, dates, status, upload, score and flag filters combine', () => {
  const rows = [
    student(4, {
      student_name: 'Alex',
      total_score: '0',
      grading_count: 1,
      upload_source: 'csv',
      grading_status: 'reviewed',
    }),
    student(7, {
      student_name: 'Alex',
      total_score: '10',
      upload_source: 'csv',
      stale_count: 2,
      grading_status: 'reviewed',
    }),
    student(9, { student_name: 'Bo', extraction_count: 1 }),
    student(10),
  ]
  assert.deepEqual(
    visible(rows, {
      search: '  alex  ',
      status: 'Reviewed',
      source: 'csv',
      grade: 'range',
      min: '0',
      max: '0',
      from: '2026-02-12',
      to: '2026-02-12',
      flags: 'selected',
      selected: ['grading_count', 'stale_count'],
    }),
    [4],
  )
  assert.deepEqual(visible(rows, { search: 'sn-7', flags: 'any' }), [7])
  assert.deepEqual(
    visible(rows, { flags: 'selected', selected: ['extraction_count', 'stale_count'] }),
    [7, 9],
  )
  assert.deepEqual(visible(rows, { flags: 'none' }), [10])
  assert.deepEqual(visible(rows, { to: '2026-02-11' }), [])
  assert.deepEqual(visible(rows, { from: '2026-02-13' }), [])
})

test('status follows the live job and falls back to the saved status after completion', () => {
  const queued = student(1, { grading_status: 'graded' }, { state: 'queued' })
  const done = student(2, { grading_status: 'graded' }, { state: 'succeeded' })
  const failed = student(3, { grading_status: 'pending' }, { state: 'failed' })
  assert.deepEqual(visible([queued, done, failed], { status: 'Queued' }), [1])
  assert.deepEqual(visible([queued, done, failed], { status: 'Graded' }), [2])
  assert.deepEqual(visible([queued, done, failed], { status: 'Failed' }), [3])
  const view = nextSort(initialView(), 'status')
  assert.deepEqual(
    filterAndSort([queued, done, failed], view).map((row) => row.status),
    ['Failed', 'Graded', 'Queued'],
  )
})
