import assert from 'node:assert/strict'
import test from 'node:test'
import { build } from 'esbuild'

const compiled = await build({
  entryPoints: ['src/api/jobs.ts'],
  bundle: true,
  write: false,
  format: 'esm',
  platform: 'node',
})
const source = `data:text/javascript;base64,${Buffer.from(compiled.outputFiles[0].text).toString('base64')}`
const { aiAction, setAIActionOwner, discoverJobs } = await import(source)
const stored = new Map()
globalThis.sessionStorage = {
  getItem: (key) => stored.get(key) ?? null,
  setItem: (key, value) => stored.set(key, value),
  removeItem: (key) => stored.delete(key),
}
globalThis.document = { cookie: 'csrftoken=test-csrf' }
globalThis.window = { location: { origin: 'http://localhost' }, setTimeout, clearTimeout }
const receipt = {
  id: 'accepted',
  operation: 'questions',
  state: 'queued',
  completed_steps: 0,
  total_steps: 1,
  question_part_ids: [],
}
const response = (data, status = 200) =>
  new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })

test('lost response retries preserve the action key across navigation and reload, then clear it on success', async () => {
  setAIActionOwner(1)
  const keys = []
  let count = 0
  globalThis.fetch = async (_, options) => {
    keys.push(options.headers.get('Idempotency-Key'))
    assert.equal(options.headers.get('X-CSRFToken'), 'test-csrf')
    if (++count === 1) throw new TypeError('Lost response')
    return response(receipt, 202)
  }
  await assert.rejects(aiAction('/action', { regrade: false }))
  // Reload creates a fresh module; the session-stored key must still replay admission.
  const reloaded = await import(source + '#reload')
  reloaded.setAIActionOwner(1)
  await reloaded.aiAction('/action', { regrade: false })
  await reloaded.aiAction('/action', { regrade: false })
  assert.equal(keys[0], keys[1])
  assert.notEqual(keys[1], keys[2])
  assert.equal(stored.size, 0)
})

test('owner scope prevents one user reusing another user’s pending action key', async () => {
  const keys = []
  globalThis.fetch = async (_, options) => {
    keys.push(options.headers.get('Idempotency-Key'))
    throw new TypeError('Lost response')
  }
  setAIActionOwner(10)
  await assert.rejects(aiAction('/scope', {}))
  setAIActionOwner(11)
  await assert.rejects(aiAction('/scope', {}))
  assert.notEqual(keys[0], keys[1])
})

test('server errors preserve an uncertain admission key; explicit rejection releases it', async () => {
  setAIActionOwner(20)
  const keys = []
  const statuses = [500, 409, 200]
  globalThis.fetch = async (_, options) => {
    keys.push(options.headers.get('Idempotency-Key'))
    const status = statuses.shift()
    return response(status >= 400 ? { detail: 'test' } : receipt, status)
  }
  await assert.rejects(aiAction('/uncertain', {}))
  await assert.rejects(aiAction('/uncertain', {}))
  await aiAction('/uncertain', {})
  assert.equal(keys[0], keys[1])
  assert.notEqual(keys[1], keys[2])
})

test('discovers active jobs beyond the recent page and expands child progress', async () => {
  const seen = []
  globalThis.fetch = async (path) => {
    seen.push(path)
    if (path === '/api/ai/jobs/')
      return response({
        results: [{ id: 'recent', operation: 'questions', created_at: '2026-10-03' }],
        next: null,
      })
    if (path === '/api/ai/jobs/?active_only=true')
      return response({
        results: [{ id: 'older-batch', operation: 'grade_batch', created_at: '2026-10-01' }],
        next: 'http://localhost/api/ai/jobs/?active_only=true&page=2',
      })
    if (path.includes('page=2'))
      return response({
        results: [{ id: 'older-single', operation: 'rubric', created_at: '2026-10-02' }],
        next: null,
      })
    return response({
      id: 'older-batch',
      operation: 'grade_batch',
      created_at: '2026-10-01',
      children: [
        { id: 'first', state: 'succeeded' },
        { id: 'second', state: 'running' },
      ],
    })
  }
  const jobs = await discoverJobs()
  assert.deepEqual(
    jobs.map((job) => job.id),
    ['recent', 'older-single', 'older-batch'],
  )
  assert.equal(jobs[2].children[0].state, 'succeeded')
  assert.ok(seen.includes('/api/ai/jobs/?active_only=true&page=2'))
})

test('an unexpected AI response preserves the key for checking admission on retry', async () => {
  setAIActionOwner(30)
  const keys = []
  let count = 0
  globalThis.fetch = async (_, options) => {
    keys.push(options.headers.get('Idempotency-Key'))
    return response(++count === 1 ? { submissions: [] } : receipt, 202)
  }
  await assert.rejects(aiAction('/invalid-receipt', {}), /Could not confirm the AI job/)
  await aiAction('/invalid-receipt', {})
  assert.equal(keys[0], keys[1])
})

test('impact confirmation reuses the key after lost delivery and cancellation clears it', async () => {
  setAIActionOwner(44)
  const keys = []
  const body = { regrade: true }
  globalThis.fetch = async (_, options) => {
    keys.push(options.headers.get('Idempotency-Key'))
    assert.deepEqual(JSON.parse(options.body), body)
    if (keys.length === 2) {
      assert.equal(options.headers.get('X-Confirm-Impact'), 'v1')
      throw new TypeError('Lost receipt')
    }
    if (keys.length === 3) return response(receipt, 202)
    return response({ code: 'confirmation_required', action: 'regrade', version: 'v1' }, 409)
  }
  const send = (version) => aiAction('/action', body, version)
  await assert.rejects(send())
  await assert.rejects(send('v1'))
  await send()
  assert.equal(new Set(keys).size, 1)
  await send().catch((error) => error.cancelIntent())
  await assert.rejects(send())
  assert.notEqual(keys[3], keys[4])
})
