export type Coordinates = [longitude: number, latitude: number]
export type Scenario = 'live' | 'storm_demo'
export type RiskLevel = 0 | 1 | 2 | 3 | 4
export type RiskLabel = 'Low' | 'Moderate' | 'High' | 'Severe' | 'No Travel'

interface Location {
  lat: number
  lng: number
}

export interface GeocodeResult extends Location {
  label: string
}

export interface AnalyzeRouteRequest {
  origin: GeocodeResult
  destination: GeocodeResult
  departure_time: string
  load_weight_lbs: number
  sample_interval_miles: 10 | 25 | 50
  scenario?: Scenario
}

export interface AnalyzeRouteResponse {
  scenario: Scenario
  routes:
    | [RouteOption]
    | [RouteOption, RouteOption]
    | [RouteOption, RouteOption, RouteOption]
  meta?: { route_notice?: string }
  recommended_route_id: string
  recommendation_reason: string
  forecast_clamped: boolean
  heatmap: HeatmapData
}

export interface RouteSegment {
  distance_miles: number
  duration_seconds: number
}

export interface RouteOption extends RouteSegment {
  id: string
  name: string
  coordinates: Coordinates[]
  segments: RouteSegment[]
  checkpoints: Checkpoint[]
  summary: RouteSummary
}

export interface RouteSummary {
  route_id: string
  duration_seconds: number
  avg_risk: number
  max_risk: RiskLevel
  no_travel_miles: number
  severe_miles: number
  high_miles: number
  moderate_miles: number
  low_miles: number
}

export interface Checkpoint extends Location {
  distance_miles: number
  segment_miles: number
  eta: string
  wind_mph: number
  rain_in_hr: number
  snow_in_hr: number
  forecast_clamped: boolean
  wind_level: RiskLevel
  rain_level: RiskLevel
  snow_level: RiskLevel
  load_escalated: boolean
  risk: RiskLevel
  risk_label: RiskLabel
  primary_factor: string
}

export interface HeatmapPoint extends Location {
  risk: RiskLevel[]
  wind_mph: number[]
  rain_in_hr: number[]
  snow_in_hr: number[]
}

export interface HeatmapData {
  hours: number[]
  timestamps: string[]
  points: HeatmapPoint[]
}
