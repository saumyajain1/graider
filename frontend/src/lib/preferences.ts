import type { GradingPreferences } from '../api/assignments'

export const limits = { grading_instructions: 4000, feedback_instructions: 2000 }
export type Instructions = keyof typeof limits

function comparable(value: GradingPreferences[keyof GradingPreferences]) {
  if (Array.isArray(value)) return JSON.stringify([...value].sort())
  return typeof value === 'string' ? value.replace(/\r\n?/g, '\n').trim() : value
}

export function changes(
  saved: GradingPreferences,
  value: GradingPreferences,
): Partial<GradingPreferences> {
  return Object.fromEntries(
    (Object.keys(saved) as (keyof GradingPreferences)[])
      .filter((key) => comparable(value[key]) !== comparable(saved[key]))
      .map((key) => [key, value[key]]),
  )
}

export function validateInstructions(patch: Partial<GradingPreferences>) {
  return (Object.keys(limits) as Instructions[]).find(
    (key) => Array.from(patch[key] ?? '').length > limits[key] || patch[key]?.includes('\0'),
  )
}
