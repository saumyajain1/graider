import katex from 'katex'

export function hasMathStart(source: string) {
  return /(?:^|[^\\])(?:\\\\)*\\[([]/.test(source)
}

export function mathParts(source: string) {
  const parts: { text: string; html?: string; warning?: string }[] = []
  let start = 0
  let opening = ''
  for (const match of source.matchAll(/\\(?:\\|[()[\]])/g)) {
    const token = match[0]
    if (token === '\\\\') continue
    const index = match.index
    const opens = token === '\\(' || token === '\\['
    const displayMode = opening === '\\['
    if (opening && !opens && token === (displayMode ? '\\]' : '\\)')) {
      const text = source.slice(start, index + 2)
      try {
        const html = katex.renderToString(text.slice(2, -2), {
          displayMode,
          trust: false,
          throwOnError: true,
          maxSize: 20,
          maxExpand: 500,
        })
        parts.push({ text, html })
      } catch {
        parts.push({ text, warning: 'Cannot display this formula. Check the source.' })
      }
      opening = ''
    } else {
      if (start < index)
        parts.push({
          text: source.slice(start, index),
          warning: opening ? 'Missing closing math delimiter.' : undefined,
        })
      opening = opens ? token : ''
      if (!opens) parts.push({ text: token, warning: 'Unexpected closing math delimiter.' })
    }
    start = opens ? index : index + 2
  }
  if (start < source.length)
    parts.push({
      text: source.slice(start),
      warning: opening ? 'Missing closing math delimiter.' : undefined,
    })
  return parts
}
