import { useEffect, useRef, useState } from 'react'
import type { RubricQuestion } from '../api/rubrics'
import type { SubmissionAnswerPart } from '../api/grading'
import { Icon } from './Icon'
import { reviewIndicators, type ReviewProgress } from '../lib/reviewLayout'

const colors = {
  Extraction: 'bg-amber-500',
  Grading: 'bg-purple-600',
  Incomplete: 'bg-slate-400',
  Complete: 'bg-emerald-600',
}

function Dot({ label }: { label: keyof typeof colors }) {
  return (
    <span
      aria-hidden="true"
      className={`inline-block size-2 shrink-0 rounded-full ${colors[label]}`}
    />
  )
}

export function ReviewNavigation({
  questions,
  answers,
  progress,
}: {
  questions: RubricQuestion[]
  answers: Map<number, SubmissionAnswerPart>
  progress: Record<number, ReviewProgress>
}) {
  const [current, setCurrent] = useState(questions[0]?.question_part_id)
  const strip = useRef<HTMLDivElement>(null)
  const [overflow, setOverflow] = useState(false)
  useEffect(() => {
    const list = strip.current
    if (!list) return
    const available = list.parentElement!
    const row = list.firstElementChild!
    const observer = new ResizeObserver(() => {
      // Measure the buttons against the whole strip, including space used by the arrows.
      setOverflow(row.scrollWidth > available.clientWidth)
    })
    observer.observe(available)
    observer.observe(row)
    return () => observer.disconnect()
  }, [questions])
  function scrollStrip(direction: number) {
    const list = strip.current!
    list.scrollBy({ left: direction * Math.max(48, list.clientWidth - 100) })
  }
  useEffect(() => {
    const cards = questions.map((q) => document.getElementById(`review-${q.question_part_id}`))
    function track() {
      const atEnd =
        window.scrollY > 0 &&
        window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2
      const next = cards.findIndex((card) => card && card.getBoundingClientRect().bottom > 110)
      setCurrent(questions[atEnd || next < 0 ? questions.length - 1 : next]?.question_part_id)
    }
    track()
    window.addEventListener('scroll', track, { passive: true })
    window.addEventListener('resize', track)
    return () => {
      window.removeEventListener('scroll', track)
      window.removeEventListener('resize', track)
    }
  }, [questions])
  useEffect(() => {
    const list = strip.current
    const active = list?.querySelector<HTMLButtonElement>('[aria-current]')
    if (!list || !active) return
    const offset = active.getBoundingClientRect().left - list.getBoundingClientRect().left
    if (offset < 0 || offset + active.offsetWidth > list.clientWidth)
      list.scrollLeft += offset - (list.clientWidth - active.offsetWidth) / 2
  }, [current, overflow])
  if (!questions.length) return null
  return (
    <nav
      aria-label="Question navigation"
      className="sticky top-0 z-10 flex min-w-0 items-center gap-3 rounded-2xl border border-slate-200 bg-white px-3 py-2 shadow-sm"
    >
      <div className="flex min-w-0 flex-1 items-center gap-1">
        {overflow && (
          <button
            type="button"
            className="rounded-md p-1 hover:bg-purple-50"
            aria-label="Earlier questions"
            onClick={() => scrollStrip(-1)}
          >
            <Icon name="back" />
          </button>
        )}
        <div ref={strip} className="min-w-0 flex-1 overflow-x-auto">
          <div className="flex w-max gap-1.5 p-1">
            {questions.map(({ question_part_id: id, display_label }, index) => {
              const answer = answers.get(id)
              const indicators = reviewIndicators(
                progress[id],
                Boolean(answer?.extraction_issue || answer?.mapping_issue),
              )
              const label = display_label || `Q${index + 1}`
              const description = `${label} · ${indicators.join(', ')}`
              return (
                <button
                  key={id}
                  type="button"
                  title={description}
                  aria-label={description}
                  aria-current={current === id ? 'location' : undefined}
                  onClick={() => {
                    const card = document.getElementById(`review-${id}`)
                    card?.focus({ preventScroll: true })
                    card?.scrollIntoView({
                      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches
                        ? 'instant'
                        : 'smooth',
                      block: 'start',
                    })
                  }}
                  className="flex min-w-10 shrink-0 flex-col items-center justify-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-sm font-semibold text-slate-700 hover:bg-slate-50 aria-[current=location]:border-purple-500 aria-[current=location]:bg-purple-50 aria-[current=location]:text-purple-900"
                >
                  {label}
                  <span className="flex gap-1">
                    {indicators.map((label) => (
                      <Dot key={label} label={label} />
                    ))}
                  </span>
                </button>
              )
            })}
          </div>
        </div>
        {overflow && (
          <button
            type="button"
            className="rounded-md p-1 hover:bg-purple-50"
            aria-label="Later questions"
            onClick={() => scrollStrip(1)}
          >
            <Icon name="forward" />
          </button>
        )}
      </div>
      <div className="hidden gap-x-3 gap-y-1 text-xs text-slate-600 lg:grid lg:grid-cols-2 xl:flex">
        {(Object.keys(colors) as (keyof typeof colors)[]).map((label) => (
          <span key={label} className="flex items-center gap-1.5">
            <Dot label={label} />
            {label}
          </span>
        ))}
      </div>
    </nav>
  )
}
