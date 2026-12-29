import type { QueryClient } from '@tanstack/react-query'

export const keys = {
  dashboard: ['assignments'],
  assignment: (
    id?: string | null,
    resource?: 'questions' | 'reference-answers' | 'rubric' | 'submissions' | 'imports',
  ) => (resource ? ['assignments', id, resource] : ['assignments', id]),
  review: (id?: string) => ['submissions', id, 'grading'],
  jobs: (owner: number) => ['aiJobs', owner],
  session: ['auth', 'me'],
  options: ['auth', 'options'],
  limits: ['upload-limits'],
}

// Refresh the open assignment and its children once. Keep other workspaces untouched.
export async function refreshWorkspace(
  client: QueryClient,
  assignmentId?: string,
  submissionId?: string,
) {
  await Promise.all([
    client.invalidateQueries({ queryKey: keys.dashboard, exact: true }),
    assignmentId && client.invalidateQueries({ queryKey: keys.assignment(assignmentId) }),
    submissionId && client.invalidateQueries({ queryKey: keys.review(submissionId) }),
  ])
}
