import type {
  Map as GLMap,
  GeoJSONSource,
  StyleSpecification,
  ExpressionSpecification,
} from 'maplibre-gl'
import type { Feature, FeatureCollection, LineString, Point } from 'geojson'
import type { RouteOption, Coordinates, GeocodeResult } from '../types/routing'
import { colors } from '../utils/risk'

export const raster: StyleSpecification = {
  version: 8,
  sources: {
    carto: {
      type: 'raster',
      tiles: [
        'https://a.basemaps.cartocdn.com/light_all/{z}/{x}/{y}@2x.png',
        'https://b.basemaps.cartocdn.com/light_all/{z}/{x}/{y}@2x.png',
      ],
      tileSize: 256,
      maxzoom: 19,
      attribution:
        '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> © <a href="https://carto.com/attributions">CARTO</a>',
    },
  },
  layers: [{ id: 'carto', source: 'carto', type: 'raster' }],
}
export function update(
  map: GLMap,
  id: string,
  features: FeatureCollection['features'],
) {
  map
    .getSource<GeoJSONSource>(id)
    ?.setData({ type: 'FeatureCollection', features })
}

export const heatLayers = ['heat', 'heat-high', 'heat-severe', 'heat-no-travel']

export function initialize(map: GLMap) {
  for (const layer of map.getStyle().layers) {
    if (layer.type === 'symbol' && layer.id.toLowerCase().includes('country'))
      map.setLayoutProperty(layer.id, 'visibility', 'none')
  }
  for (const id of ['weather', 'paths', 'stops', 'ends', 'preview'])
    map.addSource(id, {
      type: 'geojson',
      data: { type: 'FeatureCollection', features: [] },
    })
  // Density adds within a layer. Keep each tier separate so nearby Moderate
  // points cannot manufacture a Severe or No Travel region.
  heatLayers.forEach((id, i) =>
    map.addLayer({
      id,
      source: 'weather',
      type: 'heatmap',
      filter: [
        'all',
        ['>', ['get', 'intensity'], i / 4],
        ['<=', ['get', 'intensity'], (i + 1) / 4],
      ],
      paint: {
        'heatmap-weight': [
          'interpolate',
          ['linear'],
          ['get', 'intensity'],
          0,
          0,
          0.25,
          0.19,
          0.5,
          0.43,
          0.75,
          0.7,
          1,
          1,
        ],
        'heatmap-radius': [
          'interpolate',
          ['linear'],
          ['zoom'],
          4,
          30,
          6,
          65,
          8,
          124,
          14,
          220,
        ],
        'heatmap-intensity': [
          'interpolate',
          ['linear'],
          ['zoom'],
          4,
          1.3,
          6,
          2.05,
          8,
          2.65,
        ],
        'heatmap-color': [
          'interpolate',
          ['linear'],
          ['heatmap-density'],
          0,
          'rgba(255,255,255,0)',
          [0.16, 0.35, 0.55, 0.76][i]!,
          colors[i + 1]!,
        ],
        'heatmap-opacity': 0.72,
      },
    }),
  )
  map.addLayer({
    id: 'guide',
    source: 'preview',
    type: 'line',
    paint: {
      'line-color': '#536979',
      'line-width': 2,
      'line-dasharray': [3, 3],
      'line-opacity': 0.7,
    },
  })
  const layout = { 'line-cap': 'round', 'line-join': 'round' } as const
  map.addLayer({
    id: 'choices',
    type: 'line',
    source: 'paths',
    layout,
    paint: {
      'line-color': ['get', 'color'],
      'line-width': 4,
      'line-opacity': 0.54,
    },
  })
  map.addLayer({
    id: 'casing',
    type: 'line',
    source: 'paths',
    layout,
    paint: { 'line-color': '#fff', 'line-width': 10, 'line-opacity': 0.9 },
  })
  map.addLayer({
    id: 'active',
    type: 'line',
    source: 'paths',
    layout,
    paint: { 'line-color': ['get', 'color'], 'line-width': 6 },
  })
  map.addLayer({
    id: 'hit',
    type: 'line',
    source: 'paths',
    paint: { 'line-width': 18, 'line-opacity': 0 },
  })
  for (const id of ['points', 'active-points']) {
    const active = id === 'active-points'
    const radius: ExpressionSpecification = [
      'case',
      ['>=', ['get', 'risk'], 3],
      active ? 7 : 5,
      active ? 5 : 3.5,
    ]
    map.addLayer({
      id,
      type: 'circle',
      source: 'stops',
      paint: {
        'circle-color': ['get', 'color'],
        'circle-stroke-color': 'white',
        'circle-stroke-width': active ? 2 : 1.3,
        'circle-radius': radius,
        'circle-opacity': active ? 1 : 0.72,
      },
    })
  }
  map.addLayer({
    id: 'end-dot',
    type: 'circle',
    source: 'ends',
    filter: ['==', ['get', 'preview'], true],
    paint: {
      'circle-radius': 7,
      'circle-stroke-width': 3,
      'circle-stroke-color': 'white',
      'circle-color': '#153847',
    },
  })
  map.addLayer({
    id: 'end-label',
    type: 'symbol',
    source: 'ends',
    layout: {
      'icon-image': ['get', 'icon'],
      'icon-anchor': 'bottom',
      'icon-offset': [0, -11],
      'icon-allow-overlap': true,
    },
  })
}

function angle(a: Coordinates, b: Coordinates) {
  const rad = Math.PI / 180
  const h =
    Math.sin(((b[1] - a[1]) * rad) / 2) ** 2 +
    Math.cos(a[1] * rad) *
      Math.cos(b[1] * rad) *
      Math.sin(((b[0] - a[0]) * rad) / 2) ** 2
  return 2 * Math.asin(Math.sqrt(Math.min(1, h)))
}

// Match the sampler's cumulative great-circle distances. Preserve the road bends between checkpoints.
function split(route: RouteOption) {
  const line = route.coordinates
  const lengths = [0]
  for (let i = 1; i < line.length; i++)
    lengths.push(lengths[i - 1]! + angle(line[i - 1]!, line[i]!))
  let cursor = 1
  return route.checkpoints.slice(1).map((end, i) => {
    const start = route.checkpoints[i]!
    const coords: Coordinates[] = [[start.lng, start.lat]]
    const limit = (end.distance_miles / route.distance_miles) * lengths.at(-1)!
    while (cursor < line.length - 1 && lengths[cursor]! < limit)
      coords.push(line[cursor++]!)
    coords.push([end.lng, end.lat])
    return coords
  })
}
const geometry = new WeakMap<Coordinates[], Coordinates[][]>()
export function drawRoutes(map: GLMap, routes: RouteOption[]) {
  const paths: Feature<LineString>[] = []
  const stops: Feature<Point>[] = []
  for (const r of routes) {
    const parts = geometry.get(r.coordinates) ?? split(r)
    geometry.set(r.coordinates, parts)
    r.checkpoints.forEach((p, i) => {
      const properties = {
        route: r.id,
        index: i,
        risk: p.risk,
        color: colors[p.risk],
      }
      stops.push({
        type: 'Feature',
        geometry: { type: 'Point', coordinates: [p.lng, p.lat] },
        properties,
      })
      const coordinates = parts[i]
      if (coordinates)
        paths.push({
          type: 'Feature',
          geometry: { type: 'LineString', coordinates },
          properties,
        })
    })
  }
  update(map, 'paths', paths)
  update(map, 'stops', stops)
}

export function highlight(map: GLMap, id: string) {
  for (const layer of [
    'choices',
    'casing',
    'active',
    'points',
    'active-points',
  ]) {
    map.setFilter(layer, [
      layer === 'choices' || layer === 'points' ? '!=' : '==',
      ['get', 'route'],
      id,
    ])
  }
}

// Draw labels into the sprite atlas; no per-point DOM elements or remote fonts.
export function endpoints(
  map: GLMap,
  places: (GeocodeResult | null)[],
  preview: boolean,
) {
  const features: Feature<Point>[] = []
  places.forEach((p, i) => {
    if (!p) return
    const icon = 'city-' + i
    const canvas = document.createElement('canvas')
    const ctx = canvas.getContext('2d')!
    let title = p.label.split(',')[0]!.slice(0, 22)
    ctx.font = '600 26px Inter Variable, sans-serif'
    const maxWidth =
      Math.min(160, map.getContainer().clientWidth * 0.42) * 2 - 52
    if (ctx.measureText(title).width > maxWidth) {
      while (title.length && ctx.measureText(title + '…').width > maxWidth)
        title = title.slice(0, -1)
      title += '…'
    }
    canvas.width = Math.ceil(ctx.measureText(title).width) + 52
    canvas.height = 62
    ctx.font = '600 26px Inter Variable, sans-serif'
    ctx.fillStyle = '#122f40'
    ctx.beginPath()
    ctx.roundRect(0, 0, canvas.width, 62, 15)
    ctx.fill()
    ctx.fillStyle = '#fff'
    ctx.textBaseline = 'middle'
    ctx.fillText(title, 26, 32)
    if (map.hasImage(icon)) map.removeImage(icon)
    map.addImage(icon, ctx.getImageData(0, 0, canvas.width, 62), {
      pixelRatio: 2,
    })
    features.push({
      type: 'Feature',
      properties: { icon, preview },
      geometry: { type: 'Point', coordinates: [p.lng, p.lat] },
    })
  })
  update(map, 'ends', features)
  update(
    map,
    'preview',
    preview && features.length === 2
      ? [
          {
            type: 'Feature',
            properties: {},
            geometry: {
              type: 'LineString',
              coordinates: features.map((f) => f.geometry.coordinates),
            },
          },
        ]
      : [],
  )
}
