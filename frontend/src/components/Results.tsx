import { Check, Info, TriangleAlert } from 'lucide-react'
import { colors, buckets, labels, rankRoutes } from '../utils/risk'
import { duration, miles } from '../utils/format'
import type { RiskLevel } from '../types/routing'

export function Badge({ risk }: { risk: RiskLevel }) {
  return (
    <span className={'badge level' + risk}>
      <i style={{ background: colors[risk] }} />
      {labels[risk]}
    </span>
  )
}

export function Results({
  ranking,
  selected,
  select,
  clamped,
  notice,
}: {
  ranking: ReturnType<typeof rankRoutes>
  selected: string
  select: (id: string) => void
  clamped: boolean
  notice?: string
}) {
  const { winner, reason, routes, unsafe } = ranking
  return (
    <section className="results">
      <div className={unsafe ? 'banner danger' : 'banner'} role="status">
        {unsafe ? <TriangleAlert size={18} /> : <Check size={18} />}
        <div>
          <strong>
            {unsafe
              ? 'Do not travel'
              : winner.name.split(' · ')[0] + ' recommended'}
          </strong>
          <p>{reason}</p>
        </div>
      </div>
      {notice && (
        <p className="forecast-note" role="status">
          <Info size={16} />
          {notice}
        </p>
      )}
      {clamped && (
        <p className="forecast-note" role="status">
          <Info size={16} /> Some times fall outside the 7-day forecast. They
          use the nearest available hour.
        </p>
      )}
      <div className="section-title">
        <h2>{routes.length === 1 ? 'Route details' : 'Route comparison'}</h2>
        {routes.length > 1 && <small>Ranked by risk</small>}
      </div>
      {routes.map((r, i) => (
        <button
          type="button"
          key={r.id}
          className="card"
          aria-pressed={r.id === selected}
          onClick={() => select(r.id)}
        >
          <div className="flex items-center gap-2">
            <span className="rank">#{i + 1}</span>
            <strong>{r.name.split(' · ')[0]}</strong>
            {i === 0 && !unsafe && (
              <span className="recommended">Recommended</span>
            )}
            <span className="ml-auto">
              <Badge risk={r.summary.max_risk} />
            </span>
          </div>
          {r.name.includes(' · ') && (
            <p className="highways">{r.name.split(' · ')[1]}</p>
          )}
          <div className="stats">
            <span>{miles(r.distance_miles)} mi</span>
            <span>{duration(r.duration_seconds)}</span>
            <span>
              Avg risk <b>{r.summary.avg_risk.toFixed(2)}</b> / 4
            </span>
          </div>
          <div className="bar">
            {buckets.map((key, j) => (
              <span
                key={key}
                title={labels[j] + ': ' + miles(r.summary[key]) + ' mi'}
                style={{
                  width: (r.summary[key] / r.distance_miles) * 100 + '%',
                  background: colors[j],
                }}
              />
            ))}
          </div>
          <div className="breakdown">
            {buckets.map(
              (key, j) =>
                r.summary[key] > 0 && (
                  <span key={key}>
                    <i style={{ background: colors[j] }} />
                    {labels[j]} {miles(r.summary[key])} mi
                  </span>
                ),
            )}
          </div>
        </button>
      ))}
    </section>
  )
}
