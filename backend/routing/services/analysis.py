from dataclasses import asdict
from datetime import datetime

from . import directions, weather
from .heatmap import build_heatmap
from .risk_engine import evaluate_checkpoint, rank_routes, summarize_route
from .sampler import sample_route
from .storm import Storm


def analyze_routes(
    origin: dict,
    destination: dict,
    departure_time: datetime,
    load_weight_lbs: float,
    sample_interval_miles: int,
    scenario: str = "live",
) -> dict:
    routes = directions.get_routes(origin, destination)
    tracks = [
        sample_route(
            r["coordinates"],
            r["distance_miles"],
            r["duration_seconds"],
            departure_time,
            sample_interval_miles,
            r["segments"],
        )
        for r in routes
    ]
    storm = Storm(tracks, departure_time) if scenario == "storm_demo" else None
    forecasts = iter(
        weather.forecasts([p for track in tracks for p in track]) if not storm else []
    )
    summaries = []
    results = {}
    for route, points in zip(routes, tracks, strict=True):
        risks = []
        for point in points:
            eta = point["eta"]
            values = (
                storm.at(point, eta) if storm else weather.at_time(next(forecasts), eta)
            )
            risk = evaluate_checkpoint(
                values["wind_mph"],
                values["rain_in_hr"],
                values["snow_in_hr"],
                load_weight_lbs,
                point["segment_miles"],
            )
            risks.append(risk)
            point.update(
                values,
                **asdict(risk),
                risk=risk.overall_risk,
                risk_label=risk.overall_risk.label,
                primary_factor=risk.primary_factor,
            )
        summary = summarize_route(route["id"], route["duration_seconds"], risks)
        summaries.append(summary)
        results[route["id"]] = {
            **route,
            "checkpoints": points,
            "summary": asdict(summary),
        }
    ranked, reason = rank_routes(summaries)
    heatmap = build_heatmap(routes, departure_time, load_weight_lbs, storm)
    clamped = heatmap.pop("forecast_clamped") or any(
        p["forecast_clamped"] for track in tracks for p in track
    )
    response = {
        "scenario": scenario,
        "routes": [results[s.route_id] for s in ranked],
        "recommended_route_id": ranked[0].route_id,
        "recommendation_reason": reason,
        "forecast_clamped": clamped,
        "heatmap": heatmap,
    }
    count = len(routes)
    if count < 3:
        description = (
            "1 distinct driving route is"
            if count == 1
            else "2 distinct driving routes are"
        )
        response["meta"] = {
            "route_notice": f"Only {description} available along this corridor due to road network constraints."
        }
    return response
