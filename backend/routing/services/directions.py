from math import isfinite, pi

import httpx
from django.conf import settings
from django.core.cache import cache

from .providers import INVALID_DATA, ProviderError, get_json, key
from .sampler import (
    METERS_PER_MILE,
    Point,
    bearing,
    cumulative,
    haversine,
    interpolate,
    move,
)


def _timing(item: dict) -> dict:
    miles = float(item["distance"]) / METERS_PER_MILE
    seconds = float(item["duration"])
    if not (isfinite(miles) and isfinite(seconds) and miles >= 0 and seconds >= 0):
        raise ValueError
    return {"distance_miles": miles, "duration_seconds": seconds}


def _normalize(raw: dict) -> tuple[dict, Point]:
    timing = _timing(raw)
    geometry = raw["geometry"]
    if geometry["type"] != "LineString" or not all(timing.values()):
        raise ValueError
    line = geometry["coordinates"]
    if any(not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in line):
        raise ValueError
    lengths = cumulative(line)
    if not lengths[-1]:
        raise ValueError
    segments = []
    for leg in raw.get("legs", []):
        try:
            segments.extend([_timing(s) for s in leg.get("steps") or [leg]])
        except INVALID_DATA:
            try:
                segments.append(_timing(leg))
            except INVALID_DATA:
                segments = []
                break
    route = {**timing, "coordinates": line, "segments": segments}
    return route, interpolate(line, lengths, lengths[-1] / 2)


def _request(client: httpx.Client, points: list[Point], token: str) -> list:
    path = ";".join(f"{x:.6f},{y:.6f}" for x, y in points)
    params = {"overview": "full", "geometries": "geojson", "steps": "true"}
    if token:
        url = "https://api.mapbox.com/directions/v5/mapbox/driving/" + path
        params.update(alternatives="true", access_token=token)
    else:
        url = "https://router.project-osrm.org/route/v1/driving/" + path
        params["alternatives"] = "3"
    data = get_json(client, url, params)
    if not isinstance(data, dict) or not isinstance(data.get("routes"), list):
        raise ProviderError("Invalid directions response.")
    return data["routes"]


def get_routes(origin: dict, destination: dict) -> list[dict]:
    a, b = [[p["lng"], p["lat"]] for p in (origin, destination)]
    token = settings.MAPBOX_ACCESS_TOKEN
    cache_key = key("directions", (a, b, bool(token)))
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    miles = haversine(a, b)
    center = move(a, bearing(a, b), miles / 2)
    offset = max(15, min(60, miles * 0.12))
    paths = [[a, b]]
    for scale in (1, 0.7, 1.4):
        for sign in (-1, 1):
            waypoint = move(
                center,
                bearing(center, b) + sign * pi / 2,
                max(15, min(60, offset * scale)),
            )
            path = [a, waypoint, b]
            if path not in paths:
                paths.append(path)
    routes: list[dict] = []
    midpoints: list[Point] = []
    failure = ProviderError("Could not find three distinct driving routes.")
    with httpx.Client(
        timeout=12, headers={"User-Agent": "WeatherAwareTruckRouting/1.0"}
    ) as client:
        for path in paths:
            for credential in [token, ""] if token else [""]:
                try:
                    candidates = _request(client, path, credential)
                except ProviderError as exc:
                    failure = exc
                    continue
                before = len(routes)
                for candidate in candidates:
                    try:
                        route, midpoint = _normalize(candidate)
                    except INVALID_DATA:
                        continue
                    if any(
                        haversine(midpoint, mid) < max(1, old["distance_miles"] * 0.015)
                        and abs(route["distance_miles"] - old["distance_miles"])
                        < max(0.5, old["distance_miles"] * 0.02)
                        for old, mid in zip(routes, midpoints, strict=True)
                    ):
                        continue
                    number = len(routes) + 1
                    routes.append(
                        {**route, "id": f"route-{number}", "name": f"Route {number}"}
                    )
                    midpoints.append(midpoint)
                    if number == 3:
                        cache.set(cache_key, routes, 900)
                        return routes
                if len(routes) > before:
                    break
            if not routes and failure.status == 503:
                break
    raise failure
