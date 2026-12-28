import { useId, useRef, useState, type ComponentProps } from 'react'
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
  open = false,
  ...props
}: Omit<ComponentProps<'textarea'>, 'value' | 'onChange'> & {
  value: string
  onChange: (value: string) => void
  open?: boolean
}) {
  const [original, setOriginal] = useState<string | null>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const disabled = props.disabled
  if (!open && original === null)
    return (
      <span className="block min-w-0 py-2">
        <MathText>{value || props.placeholder || 'No feedback'}</MathText>
        <button
          type="button"
          disabled={disabled}
          className="mt-2 font-semibold text-fuchsia-800 underline"
          onClick={() => setOriginal(value)}
        >
          Edit
        </button>
      </span>
    )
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
    <span className="group/math block min-w-0 space-y-2">
      <textarea
        {...props}
        autoFocus={!open}
        ref={input}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className={'block w-full ' + props.className}
      />
      <span className="hidden flex-wrap gap-3 text-sm text-fuchsia-800 group-focus-within/math:flex">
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
      {hasMathStart(value) && (
        <span className="block rounded-xl bg-slate-50 p-3 font-normal">
          <strong className="text-xs">Preview</strong>
          <MathText>{value}</MathText>
        </span>
      )}
      {original !== null && (
        <span className="flex gap-4 text-sm">
          <button type="button" disabled={disabled} onClick={() => setOriginal(null)}>
            Done
          </button>
          <button
            type="button"
            disabled={disabled}
            onClick={() => {
              onChange(original)
              setOriginal(null)
            }}
          >
            Cancel
          </button>
        </span>
      )}
    </span>
  )
}
