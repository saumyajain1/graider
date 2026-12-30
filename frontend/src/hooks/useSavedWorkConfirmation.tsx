import { regradeImpact } from '../api/impact'
import { useEffect, useRef, useState } from 'react'
import { ApiError } from '../api/client'
import { ReplacementConfirmation } from '../components/ReplacementConfirmation'
import { useConfirmation } from './useConfirmation'

const actions = {
  regrade: ['Confirm regrading', 'Regrade', ''],
  delete: [
    'Delete this question?',
    'Delete question',
    'This permanently removes its reference answer, rubric, saved student answers, marks and feedback. Graider will recalculate totals and flag affected submissions for review.',
  ],
  context: [
    'Make this question unscored context?',
    'Convert to context',
    'This removes the reference answer, rubric, saved student answers, marks and feedback for this question. Graider will recalculate totals and flag affected submissions for review.',
  ],
  marks: [
    'Change the marks for this question?',
    'Change marks',
    'Graider will adjust the rubric and saved scores in proportion to the new maximum, recalculate totals and mark affected grades as stale.',
  ],
  criterion: [
    'Delete this criterion?',
    'Delete criterion',
    'This removes the criterion from the current rubric. Graider will flag affected grades as stale and keep each student’s original rubric, marks and feedback.',
  ],
  regenerate: [
    'Replace saved rubric criteria?',
    'Replace rubric',
    'When AI generation succeeds, the new criteria will replace the saved rubric. Existing scores and feedback will stay visible with a stale warning.',
  ],
  rubric: [
    'Change this rubric?',
    'Change rubric',
    'Existing grades may no longer match the rubric. Graider will mark affected grades as stale and keep their saved scores and feedback. Replaced criteria will be removed from the current rubric.',
  ],
  replace: [
    'Replace all questions?',
    'Replace questions',
    'When extraction succeeds, this permanently removes existing questions, reference answers, rubrics, saved student answers, marks and feedback. Totals will be blank and affected submissions will be marked stale.',
  ],
}

type Action = keyof typeof actions

export function useSavedWorkConfirmation() {
  const confirmation = useConfirmation()
  const [action, setAction] = useState<Action>('delete')

  // A pending command disables the trigger before the dialog opens. Restore focus
  // after both the dialog closes and React Query releases the button.
  const trigger = useRef<HTMLButtonElement | null>(null)
  const cancelled = useRef(false)
  useEffect(() => {
    const button = trigger.current
    if (!cancelled.current || confirmation.message || !button || button.disabled) return
    // Let the native dialog finish restoring focus before checking where it landed.
    const frame = requestAnimationFrame(() => {
      if (!cancelled.current || button.disabled) return
      cancelled.current = false
      if (document.activeElement === document.body) button.focus()
    })
    return () => cancelAnimationFrame(frame)
  })

  async function protect<T>(send: (version?: string) => Promise<T>, unsaved = false): Promise<T> {
    let version: string | undefined
    for (;;) {
      try {
        return await send(version)
      } catch (error) {
        if (!(error instanceof ApiError) || error.status !== 409) throw error
        const change = error.data as { action?: Action; version?: string } | null
        if (
          !change?.version ||
          !change.action ||
          !Object.prototype.hasOwnProperty.call(actions, change.action)
        )
          throw error
        const description =
          change.action === 'regrade' ? regradeImpact(change) : actions[change.action][2]
        if (!description) {
          error.cancelIntent?.()
          throw error
        }
        setAction(change.action)
        const updated = version ? 'Saved work changed since you confirmed. ' : ''
        const warning = unsaved ? ' This will also discard unsaved edits.' : ''
        if (!(await confirmation.ask(updated + description + warning))) {
          error.cancelIntent?.()
          cancelled.current = true
          throw new ApiError('Change cancelled.', 409, { detail: 'Change cancelled.' })
        }
        version = change.version
      }
    }
  }

  const [titleText, confirmLabel] = actions[action]
  return {
    protect,
    rememberTrigger: (event: React.MouseEvent<HTMLButtonElement>) => {
      trigger.current = event.currentTarget
      cancelled.current = false
    },
    dialog: (
      <ReplacementConfirmation
        usesAI={action === 'regrade' || action === 'replace' || action === 'regenerate'}
        confirmation={confirmation}
        titleText={titleText}
        confirmLabel={confirmLabel}
        cancelLabel="Cancel"
      />
    ),
  }
}
