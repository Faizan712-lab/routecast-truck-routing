export type Coordinates = [longitude: number, latitude: number]

export interface GeocodeResult {
  label: string
  coordinates: Coordinates
}

export interface AnalyzeRouteRequest {
  origin: Coordinates
  destination: Coordinates
  departureTime: string
}

export interface AnalyzeRouteResponse {
  routes: RouteOption[]
}

export interface RouteOption {
  id: string
  geometry: Coordinates[]
  distanceMeters: number
  durationSeconds: number
  checkpoints: Checkpoint[]
  heatmap: HeatmapData
}

export interface Checkpoint {
  coordinates: Coordinates
  arrivalTime: string
  weatherSummary: string
}

export interface HeatmapData {
  points: Array<{ coordinates: Coordinates; intensity: number }>
}
