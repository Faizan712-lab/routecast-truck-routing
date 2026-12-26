import re
from itertools import pairwise
from math import cos, isfinite, pi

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


def _has_spur(line: list[Point], lengths: list[float]) -> bool:
    """Detect reversals and loops even when a via stop splits the maneuver."""
    visited = {(round(line[0][0], 5), round(line[0][1], 5)): 0.0}
    previous = None
    for i, (a, b) in enumerate(pairwise(line), 1):
        if a == b:
            continue
        # Rejoining the same junction after a substantial detour is a loop.
        junction = (round(b[0], 5), round(b[1], 5))
        if junction in visited and lengths[i] - visited[junction] > 0.1:
            return True
        visited[junction] = lengths[i]
        heading = bearing(a, b)
        if previous is not None and cos(heading - previous) < -0.99:
            return True
        previous = heading
    return False


def _summary(legs: list[dict]) -> str:
    names = []
    for leg in legs:
        for part in (leg.get("summary") or "").split(","):
            name = re.sub(r"^(I|US) (\d+)", r"\1-\2", part.strip())
            if name and name not in names:
                names.append(name)
    return " / ".join(names)


def _normalize(raw: dict) -> tuple[dict, Point]:
    timing = _timing(raw)
    geometry = raw["geometry"]
    if geometry["type"] != "LineString" or not all(timing.values()):
        raise ValueError
    line = geometry["coordinates"]
    if any(not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in line):
        raise ValueError
    legs = raw.get("legs", [])
    lengths = cumulative(line)
    if not lengths[-1]:
        raise ValueError
    if _has_spur(line, lengths) or any(
        step.get("maneuver", {}).get("modifier") == "uturn"
        for leg in legs
        for step in (leg.get("steps") or [])
    ):
        raise ValueError("Route doubles back")
    segments = []
    for leg in legs:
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
    cache_key = key("directions-v2", (a, b, bool(token)))
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    miles = haversine(a, b)
    paths = [[a, b]]
    for fraction, offset in (
        (0.35, 0.18),
        (0.65, -0.18),
        (0.35, -0.28),
        (0.65, 0.28),
        (0.5, -0.38),
        (0.5, 0.38),
        (0.65, -0.12),
        (0.35, 0.12),
    ):
        center = move(a, bearing(a, b), miles * fraction)
        waypoint = move(
            center,
            bearing(center, b) + (pi / 2 if offset > 0 else -pi / 2),
            min(220, miles * abs(offset)),
        )
        paths.append([a, waypoint, b])
    routes: list[dict] = []
    midpoints: list[Point] = []
    footprints: list[set[tuple[float, float]]] = []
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
                        summary = _summary(candidate.get("legs", []))
                    except INVALID_DATA:
                        continue
                    if any(
                        haversine(midpoint, mid) < max(1, old["distance_miles"] * 0.015)
                        and abs(route["distance_miles"] - old["distance_miles"])
                        < max(0.5, old["distance_miles"] * 0.02)
                        for old, mid in zip(routes, midpoints, strict=True)
                    ):
                        continue
                    # Ignore shared endpoints and compare the interior road geometry.
                    footprint = {
                        (round(x, 5), round(y, 5))
                        for x, y in route["coordinates"][1:-1]
                    }
                    if footprint and any(
                        len(old & footprint) > 0.70 * len(footprint)
                        for old in footprints
                    ):
                        continue
                    number = len(routes) + 1
                    name = f"Route {number}"
                    if summary:
                        name += f" · {summary}"
                    routes.append({**route, "id": f"route-{number}", "name": name})
                    footprints.append(footprint)
                    midpoints.append(midpoint)
                    if number == 3:
                        cache.set(cache_key, routes, 900)
                        return routes
                if len(routes) > before:
                    break
            if not routes and failure.status == 503:
                break
    raise failure
