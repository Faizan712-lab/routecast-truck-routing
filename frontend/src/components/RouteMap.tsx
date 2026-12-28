import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import maplibregl, { type Map as GLMap, type MapMouseEvent } from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import { Maximize, Minus, Plus, Wind } from 'lucide-react'
import type {
  GeocodeResult,
  HeatmapData,
  RouteOption,
  Checkpoint,
} from '../types/routing'
import { miles, timestamp } from '../utils/format'
import {
  initialize,
  highlight,
  drawRoutes,
  endpoints,
  raster,
  update,
} from '../map/layers'
import { Badge } from './Results'
import { Forecast, Legend } from './Forecast'

interface Props {
  sheet: 'peek' | 'mid' | 'full'
  routes?: RouteOption[]
  heatmap?: HeatmapData
  selected: string
  select: (id: string) => void
  origin: GeocodeResult | null
  destination: GeocodeResult | null
  weight: number
}

function fit(
  map: GLMap,
  { routes, origin, destination }: Props,
  duration = 750,
) {
  const bounds = new maplibregl.LngLatBounds()
  if (routes) {
    for (const route of routes)
      for (const p of route.coordinates) bounds.extend(p)
  }
  for (const place of [origin, destination])
    if (place) bounds.extend([place.lng, place.lat])
  if (bounds.isEmpty()) return
  const { clientWidth: w, clientHeight: h } = map.getContainer()
  // Fit the snapped roads and the original labels inside the unobstructed area.
  const area = map.getContainer().parentElement!
  const legend = area.querySelector<HTMLElement>('.legend')
  const dock = area.querySelector<HTMLElement>('.dock')
  const safe = area.querySelector<HTMLElement>('.map-insets')
  if (safe?.offsetHeight) {
    const top = Math.max(
      safe.offsetTop,
      legend ? legend.offsetTop + legend.offsetHeight : 0,
    )
    const bottom = dock?.offsetHeight
      ? dock.offsetTop
      : safe.offsetTop + safe.offsetHeight
    // A full sheet leaves no usable map. Fit on the next snap instead.
    if (bottom - top < 72) return
    const side = Math.min(safe.offsetWidth * 0.24, 90)
    map.fitBounds(bounds, {
      padding: {
        top: top + 35,
        bottom: h - bottom + 25,
        left: safe.offsetLeft + side,
        right: w - safe.offsetLeft - safe.offsetWidth + side,
      },
      duration,
      maxZoom: 11,
    })
    return
  }
  const compact = window.matchMedia(
    '(max-width:980px),(max-height:635px)',
  ).matches
  const side = Math.min(w * 0.24, 90)
  const bottom = dock ? h - dock.offsetTop + 22 : 52
  const top =
    compact && legend ? legend.offsetTop + legend.offsetHeight + 55 : 78
  map.fitBounds(bounds, {
    padding: {
      left: compact ? side : side + 55,
      right: compact ? side : side + (legend?.offsetWidth ?? 136) + 30,
      top: Math.min(top, h * 0.35),
      bottom: Math.min(bottom, h * 0.52),
    },
    duration,
    maxZoom: 11,
  })
}

function Details({ name, p }: { name: string; p: Checkpoint }) {
  return (
    <div className="details">
      <h3>
        {name} · Mile {miles(p.distance_miles)}
      </h3>
      <Badge risk={p.risk} />
      <p className={p.load_escalated ? 'escalated' : ''}>
        {p.load_escalated && <Wind size={14} />}
        {p.primary_factor}
      </p>
      <dl>
        {[
          ['Local ETA', timestamp(p.eta)],
          ['UTC ETA', timestamp(p.eta, true)],
          ['Wind', p.wind_mph.toFixed(1) + ' mph'],
          ['Rain', p.rain_in_hr.toFixed(2) + ' in/hr'],
          ['Snow', p.snow_in_hr.toFixed(2) + ' in/hr'],
        ].map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      {p.forecast_clamped && <small>Nearest available forecast</small>}
    </div>
  )
}

export default function RouteMap(props: Props) {
  const { routes, heatmap, weight, selected, select, origin, destination } =
    props
  const root = useRef<HTMLDivElement>(null)
  const current = useRef(props)
  const [map, setMap] = useState<GLMap>()
  const [notice, setNotice] = useState('')
  const [panel, setPanel] = useState<'legend' | 'forecast' | null>(null)
  const controls = {
    panel,
    toggle: (name: 'legend' | 'forecast') => {
      popup?.instance.remove()
      setPanel(panel === name ? null : name)
    },
  }
  const [popup, setPopup] = useState<{
    route: string
    index: number
    node: HTMLDivElement
    instance: maplibregl.Popup
    analysis: HeatmapData
  }>()
  useEffect(() => {
    current.current = props
  })
  useEffect(() => {
    let gl: GLMap | undefined
    const frame = requestAnimationFrame(() => {
      try {
        const instance = new maplibregl.Map({
          container: root.current!,
          style: 'https://tiles.openfreemap.org/styles/positron',
          center: [-100, 40],
          zoom: 5,
          attributionControl: { compact: true },
          maxPitch: 0,
          dragRotate: false,
        })
        gl = instance
        let fallback = false,
          errors = 0
        function useRaster() {
          if (fallback) return
          fallback = true
          setMap(undefined)
          instance.setStyle(raster, { diff: false })
        }
        const timer = setTimeout(() => {
          if (!instance.getLayer('heat')) useRaster()
        }, 12000)
        instance.on('error', () => {
          if (!fallback && (!instance.getLayer('heat') || ++errors >= 3))
            useRaster()
          else if (fallback && ++errors > 5)
            setNotice('Basemap unavailable. Check your connection.')
        })
        instance.on('style.load', () => {
          clearTimeout(timer)
          initialize(instance)
          setMap(instance)
        })
        instance.on('remove', () => clearTimeout(timer))
        const canvas = instance.getContainer()
        const credits = canvas.querySelector<HTMLElement>(
          '.maplibregl-ctrl-bottom-right',
        )
        let settle: ReturnType<typeof setTimeout>
        const resize = new ResizeObserver((entries) => {
          if (credits) {
            canvas.parentElement?.style.setProperty(
              '--credits',
              credits.offsetHeight + 'px',
            )
          }
          if (
            !entries.some((entry) => entry.target === canvas) &&
            !window.matchMedia('(width < 1024px)').matches
          )
            return
          clearTimeout(settle)
          settle = setTimeout(() => {
            instance.resize()
            if (instance.getLayer('heat')) fit(instance, current.current, 0)
          }, 100)
        })
        resize.observe(canvas)
        if (credits) resize.observe(credits)
        instance.on('remove', () => {
          clearTimeout(settle)
          resize.disconnect()
        })
      } catch {
        setNotice(
          'Map unavailable. Enable WebGL in your browser to view routes.',
        )
      }
    })
    return () => {
      cancelAnimationFrame(frame)
      gl?.remove()
    }
  }, [])
  useEffect(() => {
    if (!panel) return
    const dismiss = (event: PointerEvent | KeyboardEvent) => {
      if (event instanceof KeyboardEvent) {
        if (event.key !== 'Escape') return
      } else if (
        event.target instanceof Element &&
        event.target.closest('.dock,.legend,.risk-toggle')
      )
        return
      setPanel(null)
    }
    document.addEventListener('pointerdown', dismiss)
    document.addEventListener('keydown', dismiss)
    return () => {
      document.removeEventListener('pointerdown', dismiss)
      document.removeEventListener('keydown', dismiss)
    }
  }, [panel])
  useEffect(() => {
    if (!map) return
    const click = (e: MapMouseEvent) => {
      if (!heatmap || !map.getLayer('hit')) return
      const [feature] = map.queryRenderedFeatures(e.point, {
        layers: ['active-points', 'points', 'hit'],
      })
      popup?.instance.remove()
      if (!feature) return
      const { route, index } = feature.properties
      select(route)
      if (feature.geometry.type !== 'Point') return
      const [x, y] = feature.geometry.coordinates
      const node = document.createElement('div')
      const instance = new maplibregl.Popup({
        offset: 12,
        closeOnClick: false,
        maxWidth: '280px',
      })
        .setLngLat([x!, y!])
        .setDOMContent(node)
        .addTo(map)
      instance.on('close', () =>
        setPopup((old) => (old?.instance === instance ? undefined : old)),
      )
      setPopup({ route, index, node, instance, analysis: heatmap })
    }
    const hover = (e: MapMouseEvent) => {
      if (map.getLayer('hit'))
        map.getCanvas().style.cursor = map.queryRenderedFeatures(e.point, {
          layers: ['hit', 'points', 'active-points'],
        }).length
          ? 'pointer'
          : ''
    }
    map.on('click', click)
    map.on('mousemove', hover)
    return () => {
      map.off('click', click)
      map.off('mousemove', hover)
    }
  }, [map, select, popup, heatmap])
  useEffect(() => {
    if (!map) return
    drawRoutes(map, routes ?? [])
    if (!routes) update(map, 'weather', [])
  }, [map, routes])
  useEffect(() => {
    if (map) highlight(map, selected)
  }, [map, selected])
  useEffect(() => {
    if (!map) return
    endpoints(map, [origin, destination], !heatmap)
    fit(map, current.current, heatmap ? 750 : 0)
  }, [map, heatmap, origin, destination])
  useEffect(() => {
    if (!map || !window.matchMedia('(width < 1024px)').matches) return
    const frame = requestAnimationFrame(() => fit(map, current.current, 250))
    return () => cancelAnimationFrame(frame)
  }, [map, props.sheet, panel])
  useLayoutEffect(() => {
    if (
      popup &&
      (popup.route !== selected || popup.analysis !== heatmap || !map)
    )
      popup.instance.remove()
  }, [popup, selected, heatmap, map])
  const route = routes?.find((r) => r.id === popup?.route)
  const point =
    popup && popup.analysis === heatmap && route?.checkpoints[popup.index]
  return (
    <section className="map-area" aria-label="Route map" data-panel={panel}>
      <div ref={root} className="map-canvas" />
      <div className="map-insets" aria-hidden="true" />
      {notice && (
        <p role="alert" className="map-error">
          {notice}
        </p>
      )}
      {map && (
        <div className="zoom pane">
          <button aria-label="Zoom in" onClick={() => map.zoomIn()}>
            <Plus size={19} />
          </button>
          <button aria-label="Zoom out" onClick={() => map.zoomOut()}>
            <Minus size={19} />
          </button>
          <button aria-label="Fit trip" onClick={() => fit(map, props)}>
            <Maximize size={16} />
          </button>
        </div>
      )}
      {map && heatmap ? (
        <Forecast map={map} data={heatmap} weight={weight} {...controls} />
      ) : (
        <Legend {...controls} />
      )}
      {popup &&
        point &&
        route &&
        createPortal(<Details p={point} name={route.name} />, popup.node)}
    </section>
  )
}
