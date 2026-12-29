import { useEffect, useId, useRef, useState, type ComponentProps } from 'react'
import 'katex/dist/katex.min.css'
import { hasMathStart, mathParts } from '../lib/math'

export function MathText({ children }: { children: string }) {
  return (
    <span className="block min-w-0 whitespace-pre-wrap break-words">
      {mathParts(children).map(({ text, html, warning }, index) =>
        html ? (
          <span
            key={index}
            className="inline-block max-w-full overflow-x-auto align-middle"
            dangerouslySetInnerHTML={{ __html: html }}
          />
        ) : (
          <span key={index}>
            {warning ? (
              <>
                <mark>{text}</mark> <span className="text-xs text-amber-800">{warning}</span>
              </>
            ) : (
              text
            )}
          </span>
        ),
      )}
    </span>
  )
}

function MathHelp() {
  const id = useId()
  const [visible, setVisible] = useState(false)
  return (
    <span className="relative inline-flex" onMouseLeave={() => setVisible(false)}>
      <button
        type="button"
        className="rounded-full border border-current px-2 font-semibold"
        aria-label="How to enter math"
        aria-describedby={id}
        onMouseEnter={() => setVisible(true)}
        onFocus={() => setVisible(true)}
        onClick={() => setVisible(true)}
        onBlur={() => setVisible(false)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') setVisible(false)
        }}
      >
        ∑
      </button>
      <span
        id={id}
        role="tooltip"
        hidden={!visible}
        className="absolute bottom-full left-0 z-20 w-64 max-w-[75vw] rounded-xl bg-slate-900 p-3 text-left text-sm font-normal text-white shadow-lg"
      >
        Math supported. Select text and choose a shortcut, or type LaTeX.
        <code className="block">{String.raw`\(x^2 + \pi\)`}</code> for inline math
        <code className="block">{String.raw`\[\frac{1}{2}\]`}</code> for a separate line.
      </span>
    </span>
  )
}

export function MathField({
  value,
  onChange,
  ...props
}: Omit<ComponentProps<'textarea'>, 'value' | 'onChange'> & {
  value: string
  onChange: (value: string) => void
}) {
  const [focused, setFocused] = useState(false)
  const input = useRef<HTMLTextAreaElement>(null)
  const disabled = props.disabled
  const math = hasMathStart(value)
  const showFormatted = math && !focused
  const group = useRef<HTMLSpanElement>(null)
  const pointerDown = useRef(false)
  // Closing the toolbar on mouse-down can move Save before the click reaches it.
  useEffect(() => {
    if (!focused) return
    function press() {
      pointerDown.current = true
    }
    function release() {
      pointerDown.current = false
      requestAnimationFrame(() => {
        if (group.current && !group.current.contains(document.activeElement)) setFocused(false)
      })
    }
    document.addEventListener('pointerdown', press, true)
    document.addEventListener('pointerup', release, true)
    document.addEventListener('pointercancel', release, true)
    return () => {
      document.removeEventListener('pointerdown', press, true)
      document.removeEventListener('pointerup', release, true)
      document.removeEventListener('pointercancel', release, true)
    }
  }, [focused])
  function insert(template: string) {
    const field = input.current!
    const start = field.selectionStart
    const end = field.selectionEnd
    const snippet = template.replace('|', value.slice(start, end))
    const cursor = start + template.indexOf('|') + end - start
    onChange(value.slice(0, start) + snippet + value.slice(end))
    requestAnimationFrame(() => {
      field.focus()
      field.setSelectionRange(cursor, cursor)
    })
  }
  return (
    <span
      ref={group}
      className="block min-w-0"
      onFocus={() => setFocused(true)}
      onBlur={(event) => {
        if (!pointerDown.current && !event.currentTarget.contains(event.relatedTarget))
          setFocused(false)
      }}
    >
      <span className="relative block">
        {showFormatted && (
          <span aria-hidden="true" className={'block w-full bg-white ' + props.className}>
            <MathText>{value}</MathText>
          </span>
        )}
        <textarea
          {...props}
          ref={input}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          className={`block w-full bg-white ${props.className ?? ''} ${showFormatted ? 'absolute inset-0 h-full cursor-text opacity-0' : ''}`}
        />
      </span>
      {focused && (
        <span className="mt-2 flex flex-wrap gap-3 text-sm text-fuchsia-800">
          <MathHelp />
          {Object.entries({
            Inline: '\\(|\\)',
            Display: '\\[|\\]',
            Fraction: '\\(\\frac{|}{}\\)',
            Root: '\\(\\sqrt{|}\\)',
          }).map(([name, template]) => (
            <button key={name} type="button" disabled={disabled} onClick={() => insert(template)}>
              {name}
            </button>
          ))}
        </span>
      )}
      {focused && math && (
        <span className="mt-2 block rounded-xl bg-slate-50 p-3 font-normal">
          <strong className="text-xs">Preview</strong>
          <MathText>{value}</MathText>
        </span>
      )}
    </span>
  )
}
