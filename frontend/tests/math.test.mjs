import test from 'node:test'
import assert from 'node:assert/strict'
import { hasMathStart, mathParts } from '../src/lib/math.ts'

test('preview starts at an explicit opening delimiter, even while typing', () => {
  for (const source of ['', 'Plain text', '$5 + $7', '2 + 2 = 5', '\\\\(', '\\)']) {
    assert.equal(hasMathStart(source), false)
  }
  for (const source of ['Start \\(', '\\[', 'Cost $5 \\(x\\)']) {
    assert.equal(hasMathStart(source), true)
  }
})

test('currency, prose and explicit equations retain their order and breaks', () => {
  const source = String.raw`Cost $5 and $7. \(x+1\)
\[\frac{3}{4}\]`
  const parts = mathParts(source)
  assert.equal(parts.map((part) => part.text).join(''), source)
  assert.equal(parts.filter((part) => part.html).length, 2)
  assert.equal(parts[0].text, 'Cost $5 and $7. ')
})

test('broken and unsupported math preserve source and recover at the next expression', () => {
  const source = String.raw`first \(bad \[\unknowncmd\] then \(2\) <img>`
  const parts = mathParts(source)
  assert.equal(parts.filter((part) => part.warning).length, 2)
  assert.equal(parts.map((part) => part.text).join(''), source)
  assert.equal(parts.filter((part) => part.html).length, 1)
  assert.equal(parts.at(-1).text, ' <img>')
})
