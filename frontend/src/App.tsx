import { lazy, Suspense, useMemo, useRef, useState } from 'react'
import {
  ArrowDownUp,
  ArrowRight,
  ChevronDown,
  ChevronUp,
  CloudSun,
  CloudSnow,
  LoaderCircle,
  Pencil,
  Route,
  Truck,
  Wind,
  TriangleAlert,
  MapPinned,
} from 'lucide-react'
import { fetchJson } from './api/client'
import type {
  AnalyzeRouteRequest,
  AnalyzeRouteResponse,
  GeocodeResult,
  Scenario,
} from './types/routing'
import { nextHour, timestamp } from './utils/format'
import { rankRoutes } from './utils/risk'
import { PlaceInput } from './components/PlaceInput'
import { Results } from './components/Results'
const RouteMap = lazy(() => import('./components/RouteMap'))

const corridors: [GeocodeResult, GeocodeResult][] = [
  [
    { label: 'Denver, CO', lat: 39.7392, lng: -104.9903 },
    { label: 'Omaha, NE', lat: 41.2565, lng: -95.9345 },
  ],
  [
    { label: 'Chicago, IL', lat: 41.8781, lng: -87.6298 },
    { label: 'Minneapolis, MN', lat: 44.9778, lng: -93.265 },
  ],
  [
    { label: 'Salt Lake City, UT', lat: 40.7608, lng: -111.891 },
    { label: 'Cheyenne, WY', lat: 41.14, lng: -104.8202 },
  ],
]
const defaults = corridors[0]!

type Sheet = 'peek' | 'mid' | 'full'

function BrandIcon() {
  return (
    <div className="brand-icon">
      <svg viewBox="0 0 38 38" aria-hidden="true">
        <circle cx="26" cy="11" r="5" fill="#ffbf61" />
        <path fill="#fff" d="M3 31 15 8h4l-7 23zm14 0 3-15 3 4 9 11z" />
      </svg>
    </div>
  )
}

function TripPanel({
  state,
  change,
  title,
  subtitle,
  children,
  ref,
}: {
  state: Sheet
  change: (next: Sheet) => void
  title: string
  subtitle: string
  children: React.ReactNode
  ref: React.Ref<HTMLElement>
}) {
  const start = useRef<number | null>(null)
  const swiped = useRef(false)
  const open = state !== 'peek'
  return (
    <div className="trip-panel">
      <div
        className="sheet-head"
        onPointerDown={(event) => {
          start.current = event.clientY
          swiped.current = false
          if (event.target instanceof Element)
            event.target.setPointerCapture(event.pointerId)
        }}
        onPointerUp={(event) => {
          if (start.current === null) return
          const delta = event.clientY - start.current
          swiped.current = Math.abs(delta) > 24
          if (swiped.current) {
            if (delta < 0) change(open ? 'full' : 'mid')
            else change(state === 'full' ? 'mid' : 'peek')
          }
          start.current = null
        }}
        onPointerCancel={() => {
          start.current = null
        }}
        onClickCapture={(event) => {
          if (swiped.current && event.detail) event.stopPropagation()
        }}
      >
        <button
          className="sheet-title"
          aria-expanded={open}
          aria-controls="trip-content"
          onClick={() => change(state === 'full' ? 'mid' : 'full')}
        >
          <BrandIcon />
          <span>
            <small>{subtitle}</small>
            <strong>{title}</strong>
          </span>
          {state !== 'full' && <ChevronUp size={19} />}
        </button>
        {open && (
          <button aria-label="Collapse to map" onClick={() => change('peek')}>
            <ChevronDown size={20} />
          </button>
        )}
      </div>
      <aside
        id="trip-content"
        ref={ref}
        onFocusCapture={(e) => {
          if (
            state === 'mid' &&
            e.target instanceof HTMLInputElement &&
            window.innerWidth < 768
          )
            change('full')
        }}
      >
        {children}
      </aside>
    </div>
  )
}

export default function App() {
  const [origin, setOrigin] = useState<GeocodeResult | null>(defaults[0])
  const [destination, setDestination] = useState<GeocodeResult | null>(
    defaults[1],
  )
  const [departure, setDeparture] = useState(nextHour)
  const [interval, setIntervalMiles] = useState<10 | 25 | 50>(25)
  const [scenario, setScenario] = useState<Scenario>('live')
  const [load, setLoad] = useState('42000')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [data, setData] = useState<AnalyzeRouteResponse | null>(null)
  const [selected, setSelected] = useState('')
  const [lastWeight, setLastWeight] = useState(42000)
  const [edit, setEdit] = useState(true)
  const [sheet, setSheet] = useState<Sheet>('mid')
  const sidebar = useRef<HTMLElement>(null)
  const weight = Number(load)
  const valid = load !== '' && weight >= 0 && weight <= 120000
  const ranking = useMemo(
    () => (data ? rankRoutes(data, lastWeight) : null),
    [data, lastWeight],
  )
  function updateLoad(text: string) {
    setLoad(text)
    if (text !== '' && +text >= 0 && +text <= 120000) {
      setLastWeight(+text)
      setSelected('')
    }
  }
  async function analyze(a = origin, b = destination, mode = scenario) {
    if (loading) return
    setError('')
    if (!a || !b) {
      setError('Select an origin and destination from the suggestions.')
      return
    }
    if (a.lat === b.lat && a.lng === b.lng) {
      setError('Choose a different destination.')
      return
    }
    if (!valid || !departure || isNaN(Date.parse(departure))) {
      setError('Check your departure time and load weight.')
      return
    }
    const body: AnalyzeRouteRequest = {
      origin: a,
      destination: b,
      departure_time: new Date(departure).toISOString(),
      sample_interval_miles: interval,
      load_weight_lbs: weight,
      scenario: mode,
    }
    setLoading(true)
    try {
      const response = await fetchJson<AnalyzeRouteResponse>(
        '/api/routes/analyze/',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
          signal: AbortSignal.timeout(90000),
        },
      )
      setData(response)
      setSelected('')
      setEdit(false)
      setSheet('peek')
      sidebar.current?.scrollTo(0, 0)
    } catch (e) {
      setError(
        e instanceof TypeError
          ? 'Cannot reach the routing service. Check your connection and try again.'
          : e instanceof Error
            ? e.message
            : 'Analysis failed. Please try again.',
      )
      setData(null)
      setEdit(true)
      setSheet('full')
    } finally {
      setLoading(false)
    }
  }
  function weather(mode: Scenario) {
    if (mode === scenario) return
    setScenario(mode)
    if (!edit) void analyze(origin, destination, mode)
  }
  const active = selected || ranking?.winner.id || ''
  return (
    <main
      className="dashboard"
      data-sheet={sheet}
      data-unsafe={ranking?.unsafe}
    >
      <TripPanel
        ref={sidebar}
        state={sheet}
        change={setSheet}
        title={
          edit
            ? 'Plan a trip'
            : origin?.label.split(',')[0] +
              ' → ' +
              destination?.label.split(',')[0]
        }
        subtitle={
          loading
            ? 'Analyzing routes…'
            : edit
              ? 'Routecast'
              : ranking?.unsafe
                ? 'Do not travel'
                : ranking?.routes.length === 1
                  ? 'Route details'
                  : 'Route comparison'
        }
      >
        <header>
          <BrandIcon />
          <div>
            <h1>Routecast</h1>
            <p>Weather-aware truck routing</p>
          </div>
        </header>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void analyze()
          }}
        >
          <fieldset disabled={loading}>
            {edit ? (
              <>
                <div className="section-title">
                  <h2>Plan a trip</h2>
                  <button
                    type="button"
                    className="text-link"
                    disabled={!origin || !destination}
                    onClick={() => {
                      setOrigin(destination)
                      setDestination(origin)
                    }}
                  >
                    <ArrowDownUp size={14} /> Swap
                  </button>
                </div>
                <PlaceInput place={origin} change={setOrigin} label="Origin" />
                <PlaceInput
                  place={destination}
                  change={setDestination}
                  label="Destination"
                />
                <label htmlFor="departure">
                  Departure <small>Local time</small>
                </label>
                <input
                  id="departure"
                  type="datetime-local"
                  value={departure}
                  required
                  onChange={(e) => setDeparture(e.target.value)}
                />
              </>
            ) : (
              <div className="summary">
                <button
                  className="text-link float-right"
                  type="button"
                  onClick={() => {
                    setEdit(true)
                    setSheet('full')
                    setData(null)
                    setError('')
                  }}
                >
                  <Pencil size={13} /> Edit trip
                </button>
                <h2>
                  {origin?.label.split(',')[0]} →{' '}
                  {destination?.label.split(',')[0]}
                </h2>
                <small>
                  {timestamp(new Date(departure).toISOString())} · {interval} mi
                  samples
                </small>
              </div>
            )}
            <label htmlFor="weight">
              Load weight{' '}
              {lastWeight > 30000 && valid && (
                <span
                  className="rule"
                  title="Above 30,000 lb, 45–55 mph winds escalate. Above 40,000 lb, 35–45 mph winds also escalate."
                >
                  <Wind size={14} />
                  {lastWeight > 40000
                    ? '2 wind rules active'
                    : '1 wind rule active'}
                </span>
              )}
            </label>
            <div className="field">
              <Truck size={17} />
              <input
                id="weight"
                type="number"
                min={0}
                max={120000}
                step="any"
                required
                value={load}
                onChange={(e) => updateLoad(e.target.value)}
              />
              <span>lb</span>
            </div>
            {!valid && (
              <p className="warning">Enter a load from 0 to 120,000 lb.</p>
            )}
            <div className="presets">
              {[15000, 30000, 32000, 42000].map((n) => (
                <button
                  type="button"
                  key={n}
                  aria-pressed={weight === n}
                  onClick={() => updateLoad(String(n))}
                >
                  {n.toLocaleString('en-US')} lb
                </button>
              ))}
            </div>
            {edit && (
              <>
                <label>Sample interval</label>
                <div className="segment">
                  {([10, 25, 50] as const).map((n) => (
                    <button
                      key={n}
                      type="button"
                      aria-pressed={interval === n}
                      onClick={() => setIntervalMiles(n)}
                    >
                      {n} mi
                    </button>
                  ))}
                </div>
              </>
            )}
            <label>Weather mode</label>
            <div className="segment modes">
              <button
                type="button"
                aria-pressed={scenario === 'live'}
                onClick={() => weather('live')}
              >
                <CloudSun size={16} />
                Live Weather
              </button>
              <button
                type="button"
                aria-pressed={scenario === 'storm_demo'}
                onClick={() => weather('storm_demo')}
              >
                <CloudSnow size={16} />
                Simulated Storm (Demo)
              </button>
            </div>
            {error && (
              <p role="alert" className="error">
                <TriangleAlert size={17} />
                {error}
              </p>
            )}
            {(edit || loading) && (
              <button className="primary" type="submit">
                {loading ? (
                  <>
                    <LoaderCircle size={18} className="animate-spin" />
                    Analyzing routes…
                  </>
                ) : (
                  <>
                    <Route size={18} />
                    Analyze routes
                  </>
                )}
              </button>
            )}
            {edit && (
              <section className="corridors">
                <h3>
                  <MapPinned size={15} />
                  Demo corridors
                </h3>
                {corridors.map(([a, b]) => (
                  <button
                    type="button"
                    key={a.label}
                    onClick={() => {
                      setOrigin(a)
                      setDestination(b)
                      void analyze(a, b)
                    }}
                  >
                    {a.label}
                    <ArrowRight size={14} />
                    {b.label}
                    <ArrowRight size={15} className="ml-auto" />
                  </button>
                ))}
              </section>
            )}
          </fieldset>
        </form>
        {ranking && data && !loading && (
          <Results
            ranking={ranking}
            selected={active}
            select={setSelected}
            clamped={data.forecast_clamped}
            notice={data.meta?.route_notice}
          />
        )}
      </TripPanel>
      <Suspense
        fallback={
          <div className="map-area grid place-items-center">Loading map…</div>
        }
      >
        <RouteMap
          sheet={sheet}
          routes={loading ? undefined : ranking?.routes}
          selected={active}
          select={setSelected}
          heatmap={loading ? undefined : data?.heatmap}
          weight={lastWeight}
          origin={origin}
          destination={destination}
        />
      </Suspense>
    </main>
  )
}
