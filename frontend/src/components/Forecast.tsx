import { useEffect, useState } from 'react'
import {
  Eye,
  EyeOff,
  Layers,
  Pause,
  Play,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import type { Map as GLMap } from 'maplibre-gl'
import type { HeatmapData } from '../types/routing'
import { colors, evaluate, labels } from '../utils/risk'
import { timestamp } from '../utils/format'
import { heatLayers, update } from '../map/layers'

const metrics = ['Combined Risk', 'Wind (mph)', 'Rain (in/hr)', 'Snow (in/hr)']
const maximum = ['4', '55 mph', '1 in/hr', '3 in/hr']

type Controls = {
  panel: 'legend' | 'forecast' | null
  toggle: (panel: 'legend' | 'forecast') => void
}

export function Legend({
  metric = 0,
  visible = false,
  panel,
  toggle,
}: Controls & {
  metric?: number
  visible?: boolean
}) {
  return (
    <>
      <button
        className="risk-toggle pane"
        aria-expanded={panel === 'legend'}
        aria-controls="route-legend"
        onClick={() => toggle('legend')}
      >
        {panel === 'legend' ? <X size={16} /> : <Layers size={16} />} Risk
      </button>
      <section id="route-legend" className="legend pane">
        <h3>Route risk</h3>
        {labels.map((label, i) => (
          <div key={label}>
            <i style={{ background: colors[i] }} />
            {label}
          </div>
        ))}
        {visible && (
          <footer>
            <b>{metrics[metric]}</b>
            <div className="gradient" />
            <span>0</span>
            <span className="float-right">{maximum[metric]}</span>
          </footer>
        )}
      </section>
    </>
  )
}

export function Forecast({
  map,
  data,
  weight,
  panel,
  toggle,
}: Controls & {
  map: GLMap
  data: HeatmapData
  weight: number
}) {
  const [hour, setHour] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [fast, setFast] = useState(false)
  const [metric, setMetric] = useState(0)
  const [visible, setVisible] = useState(true)
  const [opacity, setOpacity] = useState(72)
  useEffect(() => {
    if (!playing) return
    const timer = setInterval(
      () => setHour((h) => (h + 1) % 48),
      fast ? 125 : 250,
    )
    return () => clearInterval(timer)
  }, [playing, fast])
  useEffect(() => {
    update(
      map,
      'weather',
      data.points.map((p) => {
        const wind = p.wind_mph[hour]!,
          rain = p.rain_in_hr[hour]!,
          snow = p.snow_in_hr[hour]!
        const intensity = [
          evaluate(wind, rain, snow, weight).risk / 4,
          wind / 55,
          rain,
          snow / 3,
        ][metric]!
        return {
          type: 'Feature',
          geometry: { type: 'Point', coordinates: [p.lng, p.lat] },
          properties: { intensity: Math.min(1, intensity) },
        }
      }),
    )
  }, [map, data, weight, metric, hour])
  useEffect(() => {
    for (const id of heatLayers) {
      if (map.getLayer(id))
        map.setPaintProperty(id, 'heatmap-opacity', visible ? opacity / 100 : 0)
    }
  }, [visible, opacity, map])
  return (
    <>
      <Legend metric={metric} visible={visible} panel={panel} toggle={toggle} />
      <section className="dock pane" aria-label="Forecast playback">
        <div className="forecast-head">
          <strong>48-hour forecast</strong>
          <b>+{hour}h</b>
          <time>{timestamp(data.timestamps[hour]!, true)}</time>
        </div>
        <div className="playback">
          <button
            className="play"
            aria-label={playing ? 'Pause' : 'Play'}
            onClick={() => setPlaying(!playing)}
          >
            {playing ? (
              <Pause size={15} fill="currentColor" />
            ) : (
              <Play size={15} fill="currentColor" />
            )}
          </button>
          <input
            type="range"
            aria-label="Forecast hour"
            value={hour}
            min={0}
            max={47}
            style={{
              background:
                'linear-gradient(to right,var(--teal) ' +
                (hour / 47) * 100 +
                '%,#dfe6eb 0)',
            }}
            onChange={(e) => {
              setPlaying(false)
              setHour(+e.target.value)
            }}
          />
          <button
            className="speed"
            onClick={() => setFast(!fast)}
            aria-label="Playback speed"
          >
            {fast ? '2x' : '1x'}
          </button>
          <b className="hour">+{hour}h</b>
          <button
            className="forecast-settings"
            aria-label="Forecast settings"
            aria-expanded={panel === 'forecast'}
            onClick={() => toggle('forecast')}
          >
            {panel === 'forecast' ? (
              <X size={19} />
            ) : (
              <SlidersHorizontal size={19} />
            )}
          </button>
        </div>
        <div className="dock-bottom">
          <button
            className="heat-toggle"
            aria-label={visible ? 'Hide heatmap' : 'Show heatmap'}
            aria-pressed={visible}
            onClick={() => setVisible(!visible)}
          >
            {visible ? <Eye size={16} /> : <EyeOff size={16} />}Heatmap
          </button>
          <select
            aria-label="Heatmap metric"
            value={metric}
            onChange={(e) => {
              setMetric(+e.target.value)
              setVisible(true)
            }}
          >
            {metrics.map((m, i) => (
              <option key={m} value={i}>
                {m}
              </option>
            ))}
          </select>
          <label>
            Opacity
            <input
              aria-label="Opacity"
              type="range"
              min={0}
              max={100}
              disabled={!visible}
              value={opacity}
              onChange={(e) => setOpacity(+e.target.value)}
            />
            <span>{opacity}%</span>
          </label>
        </div>
      </section>
    </>
  )
}
