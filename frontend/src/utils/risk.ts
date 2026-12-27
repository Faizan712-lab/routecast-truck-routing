import type {
  Checkpoint,
  RiskLevel,
  RouteOption,
  RouteSummary,
  AnalyzeRouteResponse,
} from '../types/routing'
import { duration } from './format'

export const labels = [
  'Low',
  'Moderate',
  'High',
  'Severe',
  'No Travel',
] as const
export const colors = [
  '#16a34a',
  '#eab308',
  '#f97316',
  '#dc2626',
  '#581c87',
] as const
export const buckets = [
  'low_miles',
  'moderate_miles',
  'high_miles',
  'severe_miles',
  'no_travel_miles',
] as const

export function evaluate(
  wind: number,
  rain: number,
  snow: number,
  weight: number,
) {
  const base = wind < 25 ? 0 : wind < 35 ? 1 : wind < 45 ? 2 : wind < 55 ? 3 : 4
  const load_escalated =
    (base === 3 && weight > 30000) || (base === 2 && weight > 40000)
  const wind_level = (base + Number(load_escalated)) as RiskLevel
  const rain_level: RiskLevel =
    rain < 0.1 ? 0 : rain <= 0.25 ? 1 : rain <= 0.5 ? 2 : rain <= 1 ? 3 : 4
  const snow_level: RiskLevel =
    snow < 0.5 ? 0 : snow <= 1 ? 1 : snow <= 2 ? 2 : snow <= 3 ? 3 : 4
  const risk = Math.max(wind_level, rain_level, snow_level) as RiskLevel
  return { wind_level, rain_level, snow_level, risk, load_escalated }
}

function recalculate(p: Checkpoint, weight: number): Checkpoint {
  const levels = evaluate(p.wind_mph, p.rain_in_hr, p.snow_in_hr, weight)
  const { wind_level, rain_level, snow_level, risk, load_escalated } = levels
  const names = ['Wind', 'Rain', 'Snow'].filter(
    (_, i) => [wind_level, rain_level, snow_level][i] === risk,
  )
  let primary_factor =
    risk === 0
      ? 'No elevated weather hazards'
      : names.join(', ') + ' (' + labels[risk] + ')'
  if (load_escalated)
    primary_factor += ' — load weight escalated wind to ' + labels[wind_level]
  return { ...p, ...levels, primary_factor, risk_label: labels[risk] }
}

function summarize(route: RouteOption, weight: number): RouteOption {
  const checkpoints = route.checkpoints.map((p) => recalculate(p, weight))
  const summary: RouteSummary = {
    ...route.summary,
    low_miles: 0,
    moderate_miles: 0,
    high_miles: 0,
    severe_miles: 0,
    no_travel_miles: 0,
    max_risk: 0,
  }
  for (const p of checkpoints) {
    summary[buckets[p.risk]] += p.segment_miles
    if (p.risk > summary.max_risk) summary.max_risk = p.risk
  }
  summary.avg_risk =
    buckets.reduce((total, b, i) => total + summary[b] * i, 0) /
    route.distance_miles
  return { ...route, checkpoints, summary }
}

// Python round uses ties-to-even. Exact binary halfway cases at 4 places are odd multiples of 1/32.
function round4(n: number) {
  if ((n * 32) % 2 === 1 && Math.floor(n * 10000) % 2 === 0)
    return Math.floor(n * 10000) / 10000
  return Number(n.toFixed(4))
}
function key({ summary: s }: RouteOption) {
  return [
    s.no_travel_miles,
    s.severe_miles,
    s.high_miles,
    round4(s.avg_risk),
    s.duration_seconds,
  ]
}
const criteria = [
  'fewer No Travel miles',
  'fewer Severe miles',
  'fewer High miles',
  'lower average risk',
  'a shorter drive',
]
const label = (id: string) => id.replace(/^route-(\d+)$/, 'Route $1')

export function rankRoutes(data: AnalyzeRouteResponse, weight: number) {
  // Provider order is the stable tiebreak for exact ties, independent of the initial load.
  const routes = data.routes
    .map((r) => summarize(r, weight))
    .sort((a, b) => {
      const x = key(a),
        y = key(b)
      for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return x[i]! - y[i]!
      return a.id.localeCompare(b.id)
    })
  const winner = routes[0]!,
    runner = routes[1]
  const unsafe = winner.summary.no_travel_miles > 0
  const warning = unsafe
    ? 'Safety warning! All routes include No Travel miles. Do not travel. '
    : ''
  if (!runner)
    return {
      routes,
      winner,
      unsafe,
      reason: warning + label(winner.id) + ' is the only route.',
    }
  const x = key(winner),
    y = key(runner)
  const i = x.findIndex((n, j) => n !== y[j])
  const name = label(winner.id),
    other = label(runner.id)
  let reason = `${name} and ${other} tie on all criteria. Input order retained.`
  if (i !== -1) {
    const precise = i === 4 && duration(x[i]!) === duration(y[i]!)
    const value = (n: number) =>
      i === 4 ? duration(n, precise) : Number(n.toPrecision(6))
    reason = `${name} ranks ahead of ${other} with ${criteria[i]} (${value(x[i]!)} vs ${value(y[i]!)}).`
  }
  return {
    routes,
    winner,
    unsafe,
    reason: warning + reason,
  }
}
