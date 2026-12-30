export type ReviewProgress = { total: number | null; flagged: boolean }

export function reviewIndicators(progress: ReviewProgress | undefined, extraction: boolean) {
  const indicators: ('Extraction' | 'Grading' | 'Incomplete' | 'Complete')[] = []
  if (extraction) indicators.push('Extraction')
  if (progress?.flagged) indicators.push('Grading')
  if (progress?.total == null) indicators.push('Incomplete')
  if (!indicators.length) indicators.push('Complete')
  return indicators
}

export const defaultSplit = 70

// Width excludes the divider. Stack when both editors cannot fit.
export function answerSplit(width: number, preferred: number) {
  if (width < 350 + 260) return null
  const min = (350 / width) * 100
  const max = 100 - (260 / width) * 100
  const value = Math.max(min, Math.min(max, preferred))
  return { min, max, value }
}
