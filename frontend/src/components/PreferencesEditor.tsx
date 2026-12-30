import { useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import {
  updateGradingPreferences,
  type Assignment,
  type GradingPreferences,
} from '../api/assignments'
import type { SubmissionGrading } from '../api/grading'
import { ApiError } from '../api/client'
import { getApiErrorMessage } from '../api/errors'
import { keys } from '../api/queries'
import { useDraft, useWorkflowDrafts } from '../hooks/useDraftSaves'
import { changes, limits, validateInstructions, type Instructions } from '../lib/preferences'

const policies: Record<GradingPreferences['policies'][number], string> = {
  method_credit: 'Give method credit despite arithmetic slips.',
  reasoning_credit: 'Credit sound reasoning even if the conclusion is wrong.',
  alternative_methods: 'Accept valid alternative approaches.',
  require_working: 'Require intermediate steps for method marks.',
  require_units: 'Require appropriate units for quantities.',
  ignore_spelling: 'Ignore spelling unless explicitly assessed.',
}
const input =
  'mt-1 block w-full rounded-xl border border-slate-300 bg-white px-3 py-2 font-normal focus:outline-fuchsia-700'
const secondary = 'rounded-lg px-3 py-2 font-semibold text-slate-700 hover:bg-slate-100'
type Draft = { base: GradingPreferences; version: number; value: GradingPreferences }

export function PreferencesEditor({ assignment }: { assignment: Assignment }) {
  const client = useQueryClient()
  const workflow = useWorkflowDrafts()
  const section = useRef<HTMLDetailsElement>(null)
  const pending = useRef(false)
  const [draft, setDraft] = useState<Draft>()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const id = String(assignment.id)
  const saved = assignment.grading_preferences
  const current = draft ?? { base: saved, version: assignment.preferences_version, value: saved }
  const value = current.value
  const patch = changes(current.base, value)
  const dirty = Object.keys(patch).length > 0
  const conflict = dirty && current.version !== assignment.preferences_version
  const invalid = validateInstructions(patch)
  function edit(next: Partial<GradingPreferences>) {
    setNotice('')
    setError('')
    const updated = { ...value, ...next }
    setDraft(
      Object.keys(changes(current.base, updated)).length
        ? { ...current, value: updated }
        : undefined,
    )
  }
  function validate() {
    if (!dirty) return
    if (invalid || conflict || pending.current) {
      const message = invalid
        ? 'Check the highlighted instructions and their character limit.'
        : conflict
          ? 'Review the latest settings before saving.'
          : 'Please wait for saving to finish.'
      setError(message)
      if (section.current) {
        section.current.open = true
        section.current.querySelector<HTMLElement>(invalid ? '#' + invalid : 'summary')?.focus()
      }
      throw new Error(message)
    }
  }
  async function save() {
    validate()
    if (!dirty) return
    pending.current = true
    setSaving(true)
    setError('')
    try {
      const result = await updateGradingPreferences(id, current.version, patch)
      await client.cancelQueries({ queryKey: keys.assignment(id), exact: true })
      client.setQueryData(keys.assignment(id), result)
      setDraft(undefined)
      setNotice('Grading preferences saved.')
      await Promise.all([
        client.invalidateQueries({ queryKey: keys.assignment(id, 'submissions') }),
        client.invalidateQueries({
          queryKey: ['submissions'],
          predicate: (q) =>
            (q.state.data as SubmissionGrading | undefined)?.submission?.assignment ===
            assignment.id,
        }),
      ])
    } catch (e) {
      if (section.current) section.current.open = true
      setError(
        getApiErrorMessage(e, 'Could not save grading preferences. Your edits are still here.'),
      )
      if (e instanceof ApiError && e.status === 409)
        await client.invalidateQueries({ queryKey: keys.assignment(id), exact: true })
      throw e
    } finally {
      pending.current = false
      setSaving(false)
    }
  }
  useDraft('preferences', { dirty, validate, save })
  const instructions = (key: Instructions, label: string, example: string) => {
    const count = Array.from(value[key]).length
    return (
      <div>
        <label className="font-semibold" htmlFor={key}>
          {label}
        </label>
        <textarea
          className={input}
          rows={3}
          id={key}
          value={value[key]}
          aria-invalid={invalid === key}
          placeholder={example}
          aria-describedby={key + '-limit'}
          onChange={(e) => edit({ [key]: e.target.value })}
        />
        <div className="mt-1 flex flex-wrap justify-between gap-2 text-xs">
          <button
            type="button"
            className="text-fuchsia-800 underline"
            hidden={Boolean(value[key])}
            onClick={() => {
              edit({ [key]: example })
              document.getElementById(key)?.focus()
            }}
          >
            Insert example
          </button>
          <span
            id={key + '-limit'}
            className={invalid === key ? 'font-bold text-rose-700' : 'text-slate-600'}
          >
            {count} / {limits[key]}
            {count > limits[key] && !patch[key] ? ' · Previous instructions preserved' : ''}
          </span>
        </div>
      </div>
    )
  }
  return (
    <details
      ref={section}
      className="rounded-3xl border border-slate-200 bg-white text-sm text-slate-800 shadow-sm"
    >
      <summary className="cursor-pointer rounded-3xl p-5 focus-visible:outline-fuchsia-700">
        <strong className="text-base">Grading preferences</strong>
        <span className="ml-3 inline-block rounded-full bg-fuchsia-50 px-3 py-1 font-semibold capitalize text-fuchsia-900">
          {value.mode}
        </span>
        {dirty && <span className="ml-2 text-amber-800">Unsaved</span>}
        <span className="mt-1 block text-slate-600 first-letter:uppercase">
          {value.feedback_detail} feedback · {value.feedback_tone.replace('_', ' and ')} ·{' '}
          {value.policies.length} optional {value.policies.length === 1 ? 'policy' : 'policies'}
        </span>
      </summary>
      <fieldset
        className="min-w-0 space-y-5 border-t border-slate-200 p-5"
        disabled={saving || workflow.isSaving}
      >
        <p className="text-slate-600">
          Applies to every question. Saving can mark existing AI grades or feedback stale. It never
          starts grading or changes saved marks.
        </p>
        <fieldset>
          <legend className="mb-2 font-semibold">Grading mode</legend>
          <div className="grid gap-2 sm:grid-cols-3">
            {(['strict', 'balanced', 'lenient'] as const).map((mode) => (
              <label
                key={mode}
                className="cursor-pointer rounded-xl border border-slate-200 p-3 has-checked:border-fuchsia-600 has-checked:bg-fuchsia-50"
              >
                <input
                  type="radio"
                  name="mode"
                  value={mode}
                  className="mr-2 accent-fuchsia-700"
                  checked={value.mode === mode}
                  onChange={() => edit({ mode })}
                />
                <strong className="capitalize">{mode}</strong>
                <span className="mt-1 block text-slate-600">
                  {
                    {
                      strict: 'Lower defensible score',
                      balanced: 'Best-supported score',
                      lenient: 'Higher defensible score',
                    }[mode]
                  }
                </span>
              </label>
            ))}
          </div>
          <p className="mt-2 text-slate-600">
            Only borderline decisions change. The rubric and maximum marks always take priority.
          </p>
        </fieldset>
        <fieldset>
          <legend className="mb-2 font-semibold">Optional grading policies</legend>
          <div className="grid gap-3 sm:grid-cols-2">
            {(Object.keys(policies) as (keyof typeof policies)[]).map((key) => (
              <label key={key} className="flex items-start gap-2">
                <input
                  type="checkbox"
                  className="mt-1 accent-fuchsia-700"
                  checked={value.policies.includes(key)}
                  onChange={(e) =>
                    edit({
                      policies: e.target.checked
                        ? [...value.policies, key]
                        : value.policies.filter((p) => p !== key),
                    })
                  }
                />
                {policies[key]}
              </label>
            ))}
          </div>
        </fieldset>
        <div className="grid gap-4 sm:grid-cols-2">
          {instructions(
            'grading_instructions',
            'Custom grading instructions',
            'Accept equivalent forms of the final answer.',
          )}
          {instructions(
            'feedback_instructions',
            'Additional feedback instructions',
            'Start with one strength and explain the largest deduction.',
          )}
        </div>
        <div className="grid items-center gap-4 sm:grid-cols-3">
          <label className="font-semibold">
            Feedback tone
            <select
              className={input}
              value={value.feedback_tone}
              onChange={(e) =>
                edit({ feedback_tone: e.target.value as GradingPreferences['feedback_tone'] })
              }
            >
              <option value="supportive_professional">Supportive and professional</option>
              <option value="direct">Direct</option>
              <option value="encouraging">Encouraging</option>
            </select>
          </label>
          <label className="font-semibold">
            Feedback detail
            <select
              className={input}
              value={value.feedback_detail}
              onChange={(e) =>
                edit({ feedback_detail: e.target.value as GradingPreferences['feedback_detail'] })
              }
            >
              <option value="concise">Concise</option>
              <option value="detailed">Detailed</option>
            </select>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              className="accent-fuchsia-700"
              checked={value.improvement_suggestions}
              onChange={(e) => edit({ improvement_suggestions: e.target.checked })}
            />
            Suggest improvements
          </label>
        </div>
        {conflict && (
          <div role="alert" className="rounded-xl bg-amber-50 p-3 text-amber-950">
            <p>
              Another edit was saved. Compare the latest values below with your draft above. Keeping
              your edits replaces only the fields you changed.
            </p>
            <dl>
              {Object.keys(patch).map((name) => (
                <div key={name} className="mt-2 wrap-anywhere">
                  <dt className="font-semibold capitalize">{name.replace(/_/g, ' ')}</dt>
                  <dd>
                    {String(saved[name as keyof GradingPreferences]).replace(/_/g, ' ') || 'Empty'}
                  </dd>
                </div>
              ))}
            </dl>
            <button
              type="button"
              className={secondary}
              onClick={() => {
                setError('')
                setDraft({
                  base: saved,
                  value: { ...saved, ...patch },
                  version: assignment.preferences_version,
                })
              }}
            >
              Keep my edits for review
            </button>
          </div>
        )}
        {error && !conflict && (
          <p role="alert" className="text-rose-700">
            {error}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={!dirty}
            className="rounded-xl bg-slate-950 px-4 py-2 font-semibold text-white disabled:opacity-50"
            onClick={() => void save().catch(() => {})}
          >
            {saving ? 'Saving…' : 'Save preferences'}
          </button>
          <button
            type="button"
            className={secondary}
            onClick={() => {
              setDraft(undefined)
              setError('')
              setNotice('')
            }}
          >
            Cancel
          </button>
          <button
            type="button"
            className={secondary + ' ml-auto'}
            onClick={() => edit(assignment.grading_defaults)}
          >
            Reset to defaults
          </button>
        </div>
      </fieldset>
      <p role="status" className="px-5 text-emerald-800 empty:hidden pb-4">
        {notice}
      </p>
    </details>
  )
}
