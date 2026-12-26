import itertools
from datetime import datetime, timedelta
from math import ceil, cos, hypot, radians, sqrt

from . import weather
from .risk_engine import evaluate_checkpoint
from .storm import Storm


def corridor_grid(routes: list[dict]) -> list[dict]:
    """Rasterize the corridor in local miles, sampling lines at most 3 mi apart."""
    lines = [r["coordinates"] for r in routes]
    base = lines[0][0][0]
    latitudes = [lat for line in lines for _, lat in line]
    scale = max(0.1, 69 * cos(radians((min(latitudes) + max(latitudes)) / 2)))
    projected = [
        [(((lng - base + 180) % 360 - 180) * scale, lat * 69) for lng, lat in line]
        for line in lines
    ]
    xs = [x for line in projected for x, _ in line]
    left, right = min(xs) - 30, max(xs) + 30
    bottom, top = min(latitudes) * 69 - 30, max(latitudes) * 69 + 30
    width, height = right - left, top - bottom
    # Limit spacing for diagonal corridors, where most of the box is empty.
    spacing = min(32, sqrt(width * height / 115))
    nx, ny = ceil(width / spacing), ceil(height / spacing)
    dx, dy = width / nx, height / ny
    cells = set()
    for line in projected:
        for (x, y), (u, v) in itertools.pairwise(line):
            n = max(1, ceil(hypot(u - x, v - y) / 3))
            for k in range(n + 1):
                cells.add((round(x + (u - x) * k / n), round(y + (v - y) * k / n)))
    # Visit only grid cells near a line, even for large bounding boxes.
    nearby = set()
    for u, v in cells:
        for i in range(
            max(0, int((u - left - 35) / dx)), min(nx, int((u - left + 35) / dx) + 1)
        ):
            for j in range(
                max(0, int((v - bottom - 35) / dy)),
                min(ny, int((v - bottom + 35) / dy) + 1),
            ):
                if (left + (i + 0.5) * dx - u) ** 2 + (
                    bottom + (j + 0.5) * dy - v
                ) ** 2 <= 35**2:
                    nearby.add((i, j))
    points = []
    for i, j in sorted(nearby):
        x = left + (i + 0.5) * dx
        y = bottom + (j + 0.5) * dy
        if abs(y) <= 90 * 69:
            points.append({"lng": (base + x / scale + 180) % 360 - 180, "lat": y / 69})
    if len(points) > 80:
        points = [points[i * len(points) // 80] for i in range(80)]
    return points


def build_heatmap(
    routes: list[dict],
    departure_time: datetime,
    load_weight_lbs: float,
    storm: Storm | None = None,
) -> dict:
    points = corridor_grid(routes)
    if storm:
        for anchor in storm.anchors:
            if anchor in points:
                continue
            if len(points) >= 80:
                nearest = min(
                    points,
                    key=lambda p: hypot(
                        p["lat"] - anchor["lat"], p["lng"] - anchor["lng"]
                    ),
                )
                points.remove(nearest)
            points.append(anchor.copy())
    times = [departure_time + timedelta(hours=h) for h in range(48)]
    forecasts = weather.forecasts(points) if storm is None else []
    clamped = False
    for i, p in enumerate(points):
        for field in ("wind_mph", "rain_in_hr", "snow_in_hr", "risk"):
            p[field] = []
        for when in times:
            values = storm.at(p, when) if storm else weather.at_time(forecasts[i], when)
            clamped |= values.pop("forecast_clamped")
            result = evaluate_checkpoint(
                **values, load_weight_lbs=load_weight_lbs, segment_miles=0
            )
            p["risk"].append(result.overall_risk)
            for field, value in values.items():
                p[field].append(value)
    return {
        "hours": list(range(48)),
        "timestamps": times,
        "points": points,
        "forecast_clamped": clamped,
    }
