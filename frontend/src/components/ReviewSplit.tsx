import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { answerSplit, defaultSplit } from '../lib/reviewLayout'

const preferenceKey = 'graider.review.answerWidth'
const SplitContext = createContext<{ percent: number; resize: (percent: number) => void }>({
  percent: defaultSplit,
  resize: () => {},
})

function readPreference() {
  try {
    const value = Number(localStorage.getItem(preferenceKey))
    if (value > 0 && value < 100) return value
  } catch {
    // Storage can be disabled in a private browser.
  }
  return defaultSplit
}

export function ReviewSplitProvider({ children }: { children: ReactNode }) {
  const [percent, resize] = useState(readPreference)
  useEffect(() => {
    const timer = setTimeout(() => {
      try {
        localStorage.setItem(preferenceKey, String(percent))
      } catch {
        // Keep the split for this session even if persistence is unavailable.
      }
    }, 150)
    return () => clearTimeout(timer)
  }, [percent])
  return <SplitContext.Provider value={{ percent, resize }}>{children}</SplitContext.Provider>
}

const dividerWidth = 24

export function ReviewSplit({
  children,
  panel,
  heading,
  collapsedSummary,
}: {
  children: ReactNode
  panel: ReactNode
  heading: string
  collapsedSummary: ReactNode
}) {
  const { percent, resize } = useContext(SplitContext)
  const container = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)
  const [collapsed, setCollapsed] = useState(false)
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) =>
      setWidth(entry.contentRect.width - dividerWidth),
    )
    observer.observe(container.current!)
    return () => observer.disconnect()
  }, [])
  const split = collapsed ? null : answerSplit(width, percent)
  return (
    <div
      ref={container}
      className="mt-4 grid min-w-0 grid-cols-1 gap-y-3 rounded-xl bg-slate-50 p-4 text-sm text-slate-700"
      style={
        split
          ? {
              gridTemplateColumns: `minmax(0,${split.value}fr) ${dividerWidth}px minmax(0,${100 - split.value}fr)`,
            }
          : undefined
      }
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="font-semibold">{heading}</h3>
          {collapsed && collapsedSummary}
          <button
            type="button"
            aria-expanded={!collapsed}
            className="ml-auto text-xs font-medium text-slate-600 hover:underline"
            onClick={() => setCollapsed(!collapsed)}
          >
            {collapsed ? 'Show details' : 'Hide details'}
          </button>
        </div>
        {children}
      </div>
      {split && (
        <div
          role="separator"
          aria-label="Student answer width"
          aria-orientation="vertical"
          tabIndex={0}
          aria-valuenow={Math.round(split.value)}
          aria-valuemin={Math.round(split.min)}
          aria-valuemax={Math.round(split.max)}
          aria-valuetext={`${Math.round(split.value)}% student answer`}
          title="Drag or use arrow keys to resize. Double-click to reset."
          className="group flex touch-none cursor-col-resize items-center justify-center rounded focus-visible:outline-purple-500"
          onPointerDown={(e) => {
            if (e.button === 0) e.currentTarget.setPointerCapture(e.pointerId)
          }}
          onPointerMove={(e) => {
            if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
            const start = container.current!.firstElementChild!.getBoundingClientRect().left
            const next = ((e.clientX - start - dividerWidth / 2) / width) * 100
            resize(Math.max(split.min, Math.min(split.max, next)))
          }}
          onDoubleClick={() => resize(defaultSplit)}
          onKeyDown={(e) => {
            const positions: Record<string, number> = {
              ArrowLeft: split.value - 5,
              ArrowRight: split.value + 5,
              Home: split.min,
              End: split.max,
            }
            if (!Object.prototype.hasOwnProperty.call(positions, e.key)) return
            e.preventDefault()
            resize(Math.max(split.min, Math.min(split.max, positions[e.key])))
          }}
        >
          <span className="flex h-full w-px items-center justify-center bg-slate-300 group-hover:bg-purple-500">
            <span className="h-9 w-1 shrink-0 rounded-full bg-slate-400 group-hover:bg-purple-600" />
          </span>
        </div>
      )}
      <div hidden={collapsed} className="min-w-0 space-y-3 [overflow-wrap:anywhere]">
        {panel}
      </div>
    </div>
  )
}
