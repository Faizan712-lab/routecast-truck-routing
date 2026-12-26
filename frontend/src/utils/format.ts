export const miles = (n: number) =>
  n.toLocaleString('en-US', { maximumFractionDigits: 1 })
export function duration(seconds: number) {
  const minutes = Math.round(seconds / 60)
  return (
    Math.floor(minutes / 60) +
    'h ' +
    String(minutes % 60).padStart(2, '0') +
    'm'
  )
}
export function timestamp(iso: string, utc = false) {
  return new Date(iso).toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
    timeZone: utc ? 'UTC' : undefined,
    timeZoneName: 'short',
  })
}
export function nextHour() {
  const now = new Date()
  now.setHours(now.getHours() + 1, 0, 0, 0)
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 16)
}
