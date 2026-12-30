import { useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Link, useOutletContext } from 'react-router-dom'

import type { SubmissionSummary } from '../api/submissions'
import type { AIJob } from '../api/jobs'
import { useAIJobs } from '../hooks/useAIJobs'
import { flattenJobs } from '../lib/aiJobs'
import {
  filterAndSort,
  flagTypes,
  initialView,
  labels,
  nextSort,
  sourceNames,
  submissionRow,
  type ListFilters,
  type SortKey,
  type SubmissionListView,
} from '../lib/submissionList'

const columns = Object.keys(labels) as SortKey[]
const fieldClass =
  'mt-1.5 block w-full min-w-0 rounded-xl border border-slate-300 bg-white px-3 py-2.5 text-sm text-slate-950 focus:border-fuchsia-600'
const colors = {
  extraction_count: 'bg-amber-100 text-amber-950',
  grading_count: 'bg-purple-100 text-purple-950',
  stale_count: 'bg-blue-100 text-blue-950',
}

function SubmissionFilters({
  value,
  update,
  statuses,
}: {
  value: ListFilters
  update: (changes: Partial<ListFilters>) => void
  statuses: string[]
}) {
  return (
    <div className="mt-4 grid min-w-0 gap-4 rounded-2xl bg-slate-50 p-4 text-sm font-medium text-slate-700 sm:grid-cols-2 xl:grid-cols-3">
      <label>
        Status
        <select
          className={fieldClass}
          value={value.status}
          onChange={(e) => update({ status: e.target.value })}
        >
          <option value="">All statuses</option>
          {statuses.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
      </label>
      <label>
        Upload source
        <select
          className={fieldClass}
          value={value.source}
          onChange={(e) => update({ source: e.target.value })}
        >
          <option value="">All sources</option>
          {Object.entries(sourceNames).map(([id, name]) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </select>
      </label>
      <label>
        Grade
        <select
          className={fieldClass}
          value={value.grade}
          onChange={(e) => update({ grade: e.target.value as ListFilters['grade'] })}
        >
          <option value="all">All grades</option>
          <option value="range">Grade range</option>
          <option value="ungraded">Ungraded</option>
        </select>
      </label>
      {value.grade === 'range' && (
        <div className="grid grid-cols-2 gap-3 sm:col-span-2">
          <label>
            Minimum grade
            <input
              type="number"
              min="0"
              step="0.01"
              className={fieldClass}
              value={value.min}
              onChange={(e) => update({ min: e.target.value })}
            />
          </label>
          <label>
            Maximum grade
            <input
              type="number"
              min="0"
              step="0.01"
              className={fieldClass}
              value={value.max}
              onChange={(e) => update({ max: e.target.value })}
            />
          </label>
          {value.min && value.max && Number(value.min) > Number(value.max) && (
            <p className="col-span-2 text-rose-700" role="alert">
              Minimum grade must be at most the maximum.
            </p>
          )}
        </div>
      )}
      <label className="min-w-0">
        Submitted from
        <input
          className={fieldClass}
          type="date"
          value={value.from}
          onChange={(e) => update({ from: e.target.value })}
        />
      </label>
      <label className="min-w-0">
        Submitted through
        <input
          className={fieldClass}
          type="date"
          value={value.to}
          onChange={(e) => update({ to: e.target.value })}
        />
      </label>
      <label>
        Flags
        <select
          className={fieldClass}
          value={value.flags}
          onChange={(e) => update({ flags: e.target.value as ListFilters['flags'] })}
        >
          <option value="all">All submissions</option>
          <option value="any">Any flag</option>
          <option value="none">No flags</option>
          <option value="selected">Selected flag types</option>
        </select>
      </label>
      {value.from && value.to && value.from > value.to && (
        <p className="col-span-full text-rose-700" role="alert">
          The start date must be on or before the end date.
        </p>
      )}
      {value.flags === 'selected' && (
        <fieldset className="col-span-full flex flex-wrap gap-x-6 gap-y-3">
          <legend className="mb-2">Show students with at least one of these flags</legend>
          {flagTypes.map((key) => (
            <label key={key} className="flex items-center gap-2">
              <input
                type="checkbox"
                className="size-4 accent-fuchsia-800"
                checked={value.selected.includes(key)}
                onChange={(e) =>
                  update({
                    selected: e.target.checked
                      ? [...value.selected, key]
                      : value.selected.filter((item) => item !== key),
                  })
                }
              />
              {labels[key]}
            </label>
          ))}
        </fieldset>
      )}
    </div>
  )
}

export function SubmissionTable({
  submissions,
  assignmentId,
  gradeAction,
  intakeOpen,
  onRestoreIntake,
}: {
  submissions: SubmissionSummary[]
  assignmentId: number
  gradeAction: (submission: SubmissionSummary) => ReactNode
  intakeOpen: boolean
  onRestoreIntake: (open: boolean) => void
}) {
  const jobs = useAIJobs()
  const views = useOutletContext<Map<string, SubmissionListView>>()
  const key = String(assignmentId)
  const [view, setView] = useState(() => views.get(key) ?? initialView())
  const container = useRef<HTMLDivElement>(null)
  const [saved] = useState(view)
  useLayoutEffect(() => {
    const table = container.current
    onRestoreIntake(saved.intakeOpen)
    if (table) table.scrollLeft = saved.scrollLeft
    window.scrollTo(0, saved.scrollTop)
    return () => {
      const latest = views.get(key)
      if (latest)
        views.set(key, { ...latest, scrollTop: window.scrollY, scrollLeft: table?.scrollLeft ?? 0 })
    }
  }, [key, saved, views, onRestoreIntake])
  useLayoutEffect(() => {
    views.set(key, { ...view, intakeOpen })
  }, [key, view, views, intakeOpen])
  const students = useMemo(() => {
    const latest = new Map<number, AIJob>()
    for (const job of flattenJobs(jobs.jobs)) {
      if (
        job.operation === 'grade_submission' &&
        job.submission_id !== null &&
        !latest.has(job.submission_id)
      )
        latest.set(job.submission_id, job)
    }
    return submissions.map((student) => submissionRow(student, latest.get(student.id)))
  }, [jobs.jobs, submissions])
  const statuses = Array.from(new Set(students.map((row) => row.status)))
  if (view.filters.status && !statuses.includes(view.filters.status))
    statuses.push(view.filters.status)
  const rows = useMemo(() => filterAndSort(students, view), [students, view])
  const update = (changes: Partial<ListFilters>) =>
    setView((current) => ({ ...current, filters: { ...current.filters, ...changes } }))
  const filters = view.filters
  const filtered = Boolean(
    filters.search.trim() ||
    filters.status ||
    filters.source ||
    filters.grade !== 'all' ||
    filters.from ||
    filters.to ||
    filters.flags !== 'all',
  )
  const direction = view.descending ? 'descending' : 'ascending'

  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <label className="min-w-0 flex-1 basis-64">
          <span className="sr-only">Search by student name or number</span>
          <input
            type="search"
            className={fieldClass}
            placeholder="Search by name or student number"
            value={view.filters.search}
            onChange={(e) => update({ search: e.target.value })}
          />
        </label>
        <button
          type="button"
          className="workflow-button"
          aria-controls="submission-filters"
          aria-expanded={view.expanded}
          onClick={() => setView({ ...view, expanded: !view.expanded })}
        >
          {view.expanded ? 'Hide filters' : 'Filters'}
        </button>
        <button
          type="button"
          className="px-2 py-2 text-sm font-semibold text-fuchsia-800 hover:underline"
          onClick={() => setView(initialView())}
        >
          Reset
        </button>
      </div>
      <div id="submission-filters" hidden={!view.expanded}>
        <SubmissionFilters value={view.filters} update={update} statuses={statuses.sort()} />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-slate-600">
        <p role="status" aria-live="polite" aria-atomic="true">
          {rows.length} of {students.length} students · Sorted by {labels[view.sort]}, {direction}
        </p>
        {filtered && (
          <span className="font-medium text-slate-800">
            Export CSV includes all {students.length} students, regardless of filters.
          </span>
        )}
      </div>
      <p className="text-xs text-slate-600">
        Extraction issues count answers with unclear transcription or placement. Grading issues
        count grades flagged for review. Stale counts grades affected by changes and notices for
        removed questions.
      </p>
      <div
        ref={container}
        className="relative overflow-x-auto md:scroll-pe-56 rounded-2xl border border-slate-200 focus-visible:outline-fuchsia-700"
        tabIndex={0}
        role="region"
        aria-label="Scrollable student list"
      >
        <table className="w-full text-left text-sm">
          <caption className="sr-only">
            Student submissions, marks, flags and review actions
          </caption>
          <thead className="bg-slate-50 text-slate-700">
            <tr>
              {columns.map((column) => (
                <th
                  key={column}
                  scope="col"
                  aria-sort={view.sort === column ? direction : undefined}
                >
                  <button
                    type="button"
                    className="flex w-full items-center gap-1 whitespace-nowrap px-3 py-4 text-left font-semibold hover:text-fuchsia-800 focus-visible:outline-fuchsia-700 focus-visible:-outline-offset-2"
                    onClick={() => setView(nextSort(view, column))}
                  >
                    {labels[column]}
                    <span
                      aria-hidden="true"
                      className={column === view.sort ? 'text-fuchsia-800' : 'text-slate-400'}
                    >
                      {column === view.sort ? (view.descending ? '↓' : '↑') : '↕'}
                    </span>
                  </button>
                </th>
              ))}
              <th
                scope="col"
                className="bg-slate-50 px-3 py-4 text-right md:sticky md:right-0 md:shadow-[-1px_0_0_0_#e2e8f0]"
              >
                Actions
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {rows.map((row) => (
              <tr key={row.id} className="align-middle hover:bg-fuchsia-50/40">
                <th
                  scope="row"
                  className="min-w-36 max-w-64 break-words px-3 py-2 font-medium text-slate-950"
                >
                  <Link
                    className="font-semibold hover:underline"
                    to={`/assignments/${assignmentId}/review/${row.id}`}
                  >
                    {row.student_name}
                  </Link>
                </th>
                <td className="max-w-56 break-words px-3 py-2 text-slate-600">
                  {row.student_identifier || '—'}
                </td>
                <td className="whitespace-nowrap px-3 py-2 tabular-nums">
                  {row.total_score ?? 'Ungraded'}
                </td>
                <td className="min-w-32 px-3 py-2">
                  <span className="whitespace-nowrap rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold">
                    {row.status}
                  </span>
                  {row.job && (
                    <p className="mt-2 text-xs tabular-nums">
                      {row.job.completed_steps}/{row.job.total_steps} steps
                    </p>
                  )}
                  {row.job?.error_message && (
                    <p className="mt-2 max-w-52 break-words text-xs text-rose-700">
                      {row.job.error_message}
                    </p>
                  )}
                </td>
                <td className="px-3 py-2 text-slate-600">{sourceNames[row.upload_source]}</td>
                <td className="whitespace-nowrap px-3 py-2 text-slate-600">
                  <time dateTime={row.created_at}>
                    {new Date(row.created_at).toLocaleDateString()}
                  </time>
                </td>
                {flagTypes.map((flag) => (
                  <td key={flag} className="px-3 py-2 text-center tabular-nums">
                    <span
                      className={
                        row[flag]
                          ? `inline-block min-w-7 rounded-full px-2 py-1 font-semibold ${colors[flag]}`
                          : 'text-slate-500'
                      }
                    >
                      {row[flag] > 0 && (
                        <span aria-hidden="true">
                          {flag === 'extraction_count'
                            ? '⚠ '
                            : flag === 'grading_count'
                              ? '◆ '
                              : '↻ '}
                        </span>
                      )}
                      {row[flag]}
                    </span>
                  </td>
                ))}
                <td className="bg-white px-3 py-2 md:sticky md:right-0 md:shadow-[-1px_0_0_0_#e2e8f0]">
                  <div className="flex items-center justify-end gap-1.5 whitespace-nowrap">
                    {row.grading_status !== 'finalized' && gradeAction(row)}
                    <Link
                      aria-label={`Review ${row.student_name}`}
                      to={`/assignments/${assignmentId}/review/${row.id}`}
                      className="inline-flex h-8 items-center rounded-lg bg-violet-50 px-3 text-sm font-semibold leading-none text-violet-900 ring-1 ring-inset ring-violet-200 transition hover:bg-violet-100 hover:ring-violet-400"
                    >
                      Review
                    </Link>
                  </div>
                </td>
              </tr>
            ))}
            {!rows.length && (
              <tr>
                <td colSpan={columns.length + 1} className="px-4 py-8 text-slate-600">
                  {students.length
                    ? 'No students match these filters.'
                    : 'No submissions yet. Choose Add submissions to get started.'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
