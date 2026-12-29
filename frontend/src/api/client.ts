export class ApiError extends Error {
  status: number
  data: unknown
  cancelIntent?: () => void

  constructor(message: string, status: number, data: unknown) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.data = data
  }
}

function getCookie(name: string) {
  const cookies = document.cookie ? document.cookie.split('; ') : []
  const match = cookies.find((cookie) => cookie.startsWith(`${name}=`))
  return match ? decodeURIComponent(match.split('=').slice(1).join('=')) : null
}

export function confirmationHeaders(version?: string) {
  return version ? { 'X-Confirm-Impact': version } : undefined
}

type RequestOptions = {
  body?: BodyInit | null
  headers?: HeadersInit
  method?: string
  timeoutMs?: number
  signal?: AbortSignal
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}) {
  const headers = new Headers(options.headers)
  const csrfToken = getCookie('csrftoken')
  const controller = new AbortController()
  const abort = () => controller.abort()
  options.signal?.addEventListener('abort', abort, { once: true })
  if (options.signal?.aborted) controller.abort()
  const timeoutId =
    typeof options.timeoutMs === 'number'
      ? window.setTimeout(() => controller.abort(), options.timeoutMs)
      : null

  if (!headers.has('Content-Type') && !(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }

  if (csrfToken) {
    headers.set('X-CSRFToken', csrfToken)
  }

  let response: Response
  try {
    response = await fetch(path, {
      method: options.method ?? 'GET',
      body: options.body ?? null,
      credentials: 'include',
      headers,
      signal: controller.signal,
    })
  } catch (error) {
    options.signal?.removeEventListener('abort', abort)
    if (timeoutId !== null) {
      window.clearTimeout(timeoutId)
    }

    if (error instanceof DOMException && error.name === 'AbortError') {
      if (options.signal?.aborted) throw error
      throw new ApiError(
        'Graider is taking longer than expected to wake. Refresh in a moment.',
        0,
        null,
      )
    }

    throw new ApiError('Could not connect to Graider. Please try again in a moment.', 0, null)
  }

  if (timeoutId !== null) {
    window.clearTimeout(timeoutId)
  }
  options.signal?.removeEventListener('abort', abort)

  const contentType = response.headers.get('content-type') ?? ''
  const data = contentType.includes('application/json')
    ? await response.json()
    : await response.text()

  if (!response.ok) {
    const message =
      typeof data === 'object' && data !== null && 'detail' in data
        ? String((data as { detail: string }).detail)
        : `Request failed with status ${response.status}`
    throw new ApiError(message, response.status, data)
  }

  return data as T
}
