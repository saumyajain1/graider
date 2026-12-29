import type { SubmissionSummary } from '../api/submissions'
import type { AIJob } from '../api/jobs'
import { formatStatus } from './format.ts'
import { jobLabels } from './aiJobs.ts'

export const sourceNames = { manual: 'Manual', file: 'File', csv: 'CSV' }
export const flagTypes = ['extraction_count', 'grading_count', 'stale_count'] as const
export const labels = {
  student_name: 'Student name',
  student_identifier: 'Student number',
  total_score: 'Grade',
  status: 'Status',
  upload_source: 'Source',
  created_at: 'Submitted',
  extraction_count: 'Extraction issues',
  grading_count: 'Grading issues',
  stale_count: 'Stale',
}

export type SortKey = keyof typeof labels
type Flag = (typeof flagTypes)[number]
export type ListFilters = {
  search: string
  status: string
  source: string
  grade: 'all' | 'range' | 'ungraded'
  min: string
  max: string
  from: string
  to: string
  flags: 'all' | 'any' | 'none' | 'selected'
  selected: Flag[]
}

export type SubmissionListView = {
  filters: ListFilters
  sort: SortKey
  descending: boolean
  scrollTop: number
  scrollLeft: number
  expanded: boolean
  intakeOpen: boolean
}

export function initialView(): SubmissionListView {
  return {
    filters: {
      search: '',
      status: '',
      source: '',
      grade: 'all',
      min: '',
      max: '',
      from: '',
      to: '',
      flags: 'all',
      selected: [],
    },
    sort: 'student_name',
    descending: false,
    scrollTop: 0,
    scrollLeft: 0,
    expanded: false,
    intakeOpen: false,
  }
}

export function nextSort(view: SubmissionListView, key: SortKey) {
  return {
    ...view,
    sort: key,
    descending: view.sort === key ? !view.descending : key.endsWith('_count'),
  }
}

export function submissionRow(student: SubmissionSummary, latest?: AIJob) {
  const job =
    latest && !['succeeded', 'cancelled', 'superseded'].includes(latest.state) ? latest : undefined
  const submitted = new Date(student.created_at)
  const localDay = [
    submitted.getFullYear(),
    String(submitted.getMonth() + 1).padStart(2, '0'),
    String(submitted.getDate()).padStart(2, '0'),
  ].join('-')
  return {
    ...student,
    job,
    localDay,
    status: job?.cancel_requested
      ? 'Cancelling…'
      : job
        ? jobLabels[job.state]
        : formatStatus(student.grading_status),
    grade: student.total_score === null ? null : Number(student.total_score),
  }
}

export type SubmissionRow = ReturnType<typeof submissionRow>
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })

function compare(a: SubmissionRow, b: SubmissionRow, key: SortKey) {
  switch (key) {
    case 'student_identifier':
    case 'student_name':
    case 'status':
      return collator.compare(a[key], b[key])
    case 'upload_source':
      return collator.compare(sourceNames[a.upload_source], sourceNames[b.upload_source])
    case 'created_at':
      return Date.parse(a.created_at) - Date.parse(b.created_at)
    case 'total_score':
      return (a.grade ?? 0) - (b.grade ?? 0)
    default:
      return a[key] - b[key]
  }
}

export function matches(row: SubmissionRow, f: ListFilters) {
  const search = f.search.trim().toLocaleLowerCase()
  if (
    search &&
    !row.student_name.toLocaleLowerCase().includes(search) &&
    !row.student_identifier.toLocaleLowerCase().includes(search)
  )
    return false
  if (f.source && f.source !== row.upload_source) return false
  if (f.status && f.status !== row.status) return false
  if ((f.from && row.localDay < f.from) || (f.to && row.localDay > f.to)) return false
  if (f.grade === 'ungraded' && row.grade !== null) return false
  if (
    f.grade === 'range' &&
    (row.grade === null ||
      (f.min !== '' && row.grade < Number(f.min)) ||
      (f.max !== '' && row.grade > Number(f.max)))
  )
    return false
  switch (f.flags) {
    case 'any':
      return flagTypes.some((key) => row[key] > 0)
    case 'none':
      return flagTypes.every((key) => row[key] === 0)
    case 'selected':
      return f.selected.some((key) => row[key] > 0)
    default:
      return true
  }
}

export function filterAndSort(rows: SubmissionRow[], view: SubmissionListView) {
  const { sort, filters, descending } = view
  return rows
    .filter((row) => matches(row, filters))
    .sort((a, b) => {
      if (sort === 'total_score' && (a.grade === null || b.grade === null)) {
        if (a.grade !== b.grade) return a.grade === null ? 1 : -1
      }
      return (
        compare(a, b, sort) * (descending ? -1 : 1) ||
        collator.compare(a.student_name, b.student_name) ||
        a.id - b.id
      )
    })
}
