export const miles = (n: number) =>
  n.toLocaleString('en-US', { maximumFractionDigits: 1 })
export function duration(seconds: number, precise = false) {
  const minutes = precise
    ? Math.floor(seconds / 60)
    : Math.floor(seconds / 60 + 0.5)
  const label =
    Math.floor(minutes / 60) +
    'h ' +
    String(minutes % 60).padStart(2, '0') +
    'm'
  return precise
    ? label + ' ' + Number((seconds % 60).toPrecision(6)) + 's'
    : label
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
