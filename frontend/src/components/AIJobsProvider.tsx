import { keys } from '../api/queries'
import { useEffect, useRef, useState, type PropsWithChildren } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useLocation } from 'react-router-dom'
import { ApiError } from '../api/client'
import { discoverJobs, setAIActionOwner, type AIJob } from '../api/jobs'
import {
  activeJobStates,
  coversQuestion,
  flattenJobs,
  pollingDelay,
  publications,
} from '../lib/aiJobs'
import { useWorkflowDrafts } from '../hooks/useDraftSaves'

import { AIJobContext, type JobContext } from '../hooks/useAIJobs'

export function AIJobsProvider({ userId, children }: PropsWithChildren<{ userId: number }>) {
  const client = useQueryClient()
  const { hasChanges, isSaving, isDirty } = useWorkflowDrafts()
  const location = useLocation()
  const queryKey = keys.jobs(userId)
  useEffect(() => {
    setAIActionOwner(userId)
  }, [userId])
  const query = useQuery({
    queryKey,
    queryFn: ({ signal }) => discoverJobs(signal),
    refetchOnWindowFocus: true,
    refetchInterval: (query) =>
      pollingDelay(
        query.state.data,
        query.state.error ? query.state.errorUpdateCount : 0,
        query.state.error instanceof ApiError && [401, 403].includes(query.state.error.status),
      ),
    refetchIntervalInBackground: false,
  })
  const refresh = () => {
    void query.refetch()
  }
  const [started] = useState(() => Date.now())
  const initial = useRef(true)
  const seen = useRef(new Set<string>())
  const waiting = useRef(new Map<string, AIJob>())
  useEffect(() => {
    void client.invalidateQueries({ queryKey: keys.jobs(userId) })
  }, [location.pathname, userId, client])
  useEffect(() => {
    if (query.error instanceof ApiError && [401, 403].includes(query.error.status)) {
      void client.invalidateQueries({ queryKey: keys.session })
    }
  }, [query.error, client])
  useEffect(() => {
    if (!query.data) return
    const completed = publications(query.data, initial.current ? started : undefined)
    if (initial.current) {
      const recent = new Set(completed.map((job) => job.id))
      for (const job of publications(query.data)) {
        if (!recent.has(job.id)) seen.current.add(job.id)
      }
      initial.current = false
    }
    const changed = new Set<string>()
    for (const job of completed) {
      if (job.assignment_id === null || seen.current.has(job.id)) continue
      seen.current.add(job.id)
      changed.add(String(job.assignment_id))
      waiting.current.set(job.id, job)
    }
    if (changed.size) void client.invalidateQueries({ queryKey: keys.dashboard, exact: true })
    if (isDirty() || isSaving) {
      for (const id of changed)
        void client.invalidateQueries({ queryKey: keys.assignment(id, 'submissions'), exact: true })
      return
    }
    const pending = [...waiting.current.values()]
    for (const id of new Set(pending.map((job) => String(job.assignment_id))))
      void client.invalidateQueries({ queryKey: keys.assignment(id) })
    for (const id of new Set(pending.map((job) => job.submission_id)))
      if (id !== null) void client.invalidateQueries({ queryKey: keys.review(String(id)) })
    waiting.current.clear()
  }, [query.data, hasChanges, isSaving, isDirty, client, started])
  const jobs = query.data ?? []
  const active = flattenJobs(jobs).filter((job) => activeJobStates.includes(job.state))
  const value: JobContext = {
    jobs,
    error: query.error,
    isLoading: query.isPending,
    refresh,
    track: (job) => {
      client.setQueryData<AIJob[]>(queryKey, (previous = []) => [
        job,
        ...previous.filter((row) => row.id !== job.id),
      ])
      void client.invalidateQueries({ queryKey })
    },
    find: (operation, assignmentId, questionId) =>
      active.find(
        (job) =>
          job.operation === operation &&
          String(job.assignment_id) === String(assignmentId) &&
          (questionId === undefined
            ? job.question_part_id === null
            : coversQuestion(job, questionId)),
      ),
    forSubmission: (submissionId) =>
      active.find(
        (job) => job.operation === 'grade_submission' && job.submission_id === submissionId,
      ),
    latestForSubmission: (submissionId) =>
      flattenJobs(jobs).find(
        (job) => job.operation === 'grade_submission' && job.submission_id === submissionId,
      ),
    hasOperation: (operation, assignmentId) =>
      active.some(
        (job) => job.operation === operation && String(job.assignment_id) === String(assignmentId),
      ),
  }
  return <AIJobContext.Provider value={value}>{children}</AIJobContext.Provider>
}
