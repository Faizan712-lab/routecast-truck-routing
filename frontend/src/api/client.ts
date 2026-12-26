const baseUrl = (
  import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'
).replace(/\/+$/, '')

export async function fetchJson<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers)
  if (!headers.has('Accept')) headers.set('Accept', 'application/json')

  const response = await fetch(`${baseUrl}/${path.replace(/^\/+/, '')}`, {
    ...options,
    headers,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail =
      body?.detail ??
      (response.status === 400 ? Object.values(body ?? {}).flat()[0] : null)
    throw new Error(
      typeof detail === 'string'
        ? detail
        : `Request failed (HTTP ${response.status}). Please try again.`,
    )
  }
  return response.json() as Promise<T>
}
