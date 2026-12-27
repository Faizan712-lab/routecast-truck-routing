import re
from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise
from math import cos, isfinite, pi
from time import monotonic

import httpx
from django.conf import settings
from django.core.cache import cache

from .providers import INVALID_DATA, ProviderError, key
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


class NoDrivingRouteError(Exception):
    def __init__(self) -> None:
        super().__init__(
            "No driving route is available between these locations. They may be separated "
            "by water, an international border, or an unconnected road network."
        )


class _NoRoadMatch(NoDrivingRouteError):
    """Explicit NoRoute or NoSegment, distinct from an empty result."""


OSRM = "https://router.project-osrm.org"
# The public router can otherwise snap an unsupported city to another continent.
MAX_SNAP_METERS = 50_000


def _coordinate(point: Point) -> str:
    return f"{point[0]:.6f},{point[1]:.6f}"


def _fetch(client: httpx.Client, url: str, params: dict) -> dict:
    unavailable = "Unable to connect to the routing provider. Please try again later."
    try:
        response = client.get(url, params=params)
    except httpx.RequestError as exc:
        raise ProviderError(unavailable, 503) from exc
    try:
        data = response.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    code, message = data.get("code"), str(data.get("message", "")).lower()
    if response.status_code >= 500 or response.status_code in (408, 429):
        raise ProviderError(unavailable, 503)
    if code in ("NoRoute", "NoSegment"):
        raise _NoRoadMatch
    if (code == "Ok" and data.get("routes") == []) or (
        not code
        and message.startswith(
            ("no route", "no segment", "could not find a matching segment")
        )
    ):
        raise NoDrivingRouteError
    if not response.is_success:
        raise ProviderError("The routing provider rejected the request.", 400)
    return data


def _request(client: httpx.Client, points: list[Point], token: str) -> list:
    path = ";".join(map(_coordinate, points))
    params = {"overview": "full", "geometries": "geojson", "steps": "true"}
    if token:
        url = "https://api.mapbox.com/directions/v5/mapbox/driving/" + path
        params.update(alternatives="true", access_token=token)
    else:
        url = f"{OSRM}/route/v1/driving/{path}"
        params["alternatives"] = "3"
        radius = str(MAX_SNAP_METERS)
        params["radiuses"] = ";".join(
            radius if i in (0, len(points) - 1) else "unlimited"
            for i in range(len(points))
        )
    data = _fetch(client, url, params)
    if not isinstance(data.get("routes"), list):
        raise ProviderError("Invalid directions response.", 500)
    return data["routes"]


def _nearest(client: httpx.Client, point: Point) -> list[Point]:
    url = f"{OSRM}/nearest/v1/driving/{_coordinate(point)}"
    try:
        data = _fetch(client, url, {"number": 5})
    except NoDrivingRouteError:
        return []
    if not isinstance(data.get("waypoints"), list):
        raise ProviderError("Invalid nearest response.", 500)
    seen = {_coordinate(point)}
    result = []
    for waypoint in data["waypoints"][:5]:
        try:
            x, y = waypoint["location"]
            if not (-180 <= x <= 180 and -90 <= y <= 90):
                continue
            if haversine(point, (x, y)) * METERS_PER_MILE > MAX_SNAP_METERS:
                continue
        except INVALID_DATA:
            continue
        coordinate = _coordinate((x, y))
        if coordinate not in seen:
            seen.add(coordinate)
            result.append((x, y))
    return result


@dataclass
class _Candidate:
    route: dict
    midpoint: Point
    footprint: set[tuple[float, float]]
    summary: str

    @cached_property
    def samples(self) -> list[Point]:
        line = self.route["coordinates"]
        lengths = cumulative(line)
        points = [interpolate(line, lengths, i) for i in range(int(lengths[-1]) + 1)]
        return [*points, line[-1]]

    def distinct_from(self, old: "_Candidate", relaxed: bool) -> bool:
        distance = old.route["distance_miles"]
        similar = haversine(self.midpoint, old.midpoint) < max(
            1, distance * 0.015
        ) and abs(self.route["distance_miles"] - distance) < max(0.5, distance * 0.02)
        shared = len(self.footprint & old.footprint) / max(1, len(self.footprint))
        if not similar and shared <= 0.70:
            return True
        if not relaxed or shared > 0.85:
            return False
        # Bound the distance to the nearest road segment with a one-mile
        # reference sample and half a mile of allowance between samples.
        return any(
            all(haversine(p, q) >= 15.5 for q in old.samples) for p in self.samples
        )


def _candidates(raw: list) -> list[_Candidate]:
    result = []
    for candidate in raw:
        try:
            route, midpoint = _normalize(candidate)
            summary = _summary(candidate.get("legs", []))
        except INVALID_DATA:
            continue
        # Ignore shared endpoints and compare the interior road geometry.
        footprint = {(round(x, 5), round(y, 5)) for x, y in route["coordinates"][1:-1]}
        result.append(_Candidate(route, midpoint, footprint, summary))
    return result


def _endpoint_turn(raw: dict, index: int) -> bool:
    """Only retry explicit U-turns within a quarter mile of the snapped end."""
    try:
        endpoint = raw["geometry"]["coordinates"][index]
        turns = [
            step["maneuver"]["location"]
            for leg in raw["legs"]
            for step in leg.get("steps") or []
            if step.get("maneuver", {}).get("modifier") == "uturn"
        ]
        return bool(turns) and all(haversine(p, endpoint) <= 0.25 for p in turns)
    except INVALID_DATA:
        return False


def _snap_retry(
    client: httpx.Client,
    path: list[Point],
    deadline: float,
    indices: tuple[int, ...],
    rejected: tuple[str, ...] = (),
) -> tuple[list[Point], list[_Candidate]]:
    """Try at most two distinct roads per endpoint, never a cross product."""
    deadline = min(deadline, monotonic() + 10)
    for index in indices:
        if monotonic() >= deadline:
            break
        nearby = _nearest(client, path[index])
        for point in [p for p in nearby if _coordinate(p) not in rejected][:2]:
            if monotonic() >= deadline:
                raise NoDrivingRouteError
            trial = path.copy()
            trial[index] = point
            try:
                candidates = _candidates(_request(client, trial, ""))
            except NoDrivingRouteError:
                continue
            if candidates:
                return trial, candidates
    raise NoDrivingRouteError


def _primary_osrm(
    client: httpx.Client, path: list[Point], deadline: float
) -> tuple[list[Point], list[_Candidate]]:
    try:
        raw = _request(client, path, "")
    except _NoRoadMatch:
        return _snap_retry(client, path, deadline, (0, -1))
    candidates = _candidates(raw)
    if raw and not candidates:
        for index in (0, -1):
            if all(_endpoint_turn(route, index) for route in raw):
                rejected = tuple(
                    _coordinate(route["geometry"]["coordinates"][index])
                    for route in raw
                )
                return _snap_retry(client, path, deadline, (index,), rejected)
    return path, candidates


def get_routes(origin: dict, destination: dict) -> list[dict]:
    a, b = [[p["lng"], p["lat"]] for p in (origin, destination)]
    token = settings.MAPBOX_ACCESS_TOKEN
    cache_key = key("directions-v3", (a, b, bool(token)))
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    miles = haversine(a, b)
    paths = [[a, b]]
    for fraction, offset in (
        (0.35, 0.18),
        (0.65, -0.18),
        (0.25, -0.14),
        (0.35, 0.12),
        (0.25, 0.05),
        (0.35, -0.06),
        (0.25, -0.04),
        (0.35, -0.28),
        (0.65, 0.28),
        (0.5, -0.38),
        (0.5, 0.38),
        (0.65, -0.12),
    ):
        center = move(a, bearing(a, b), miles * fraction)
        waypoint = move(
            center,
            bearing(center, b) + (pi / 2 if offset > 0 else -pi / 2),
            min(220, miles * abs(offset)),
        )
        paths.append([a, waypoint, b])
    accepted: list[_Candidate] = []
    deferred: list[_Candidate] = []
    # Leave time for the forecast batches within the web worker's timeout.
    deadline = monotonic() + 30
    with httpx.Client(
        timeout=12, headers={"User-Agent": "WeatherAwareTruckRouting/1.0"}
    ) as client:
        for path in paths:
            if len(accepted) == 3 or (accepted and monotonic() >= deadline):
                break
            for credential in [token, ""] if token else [""]:
                try:
                    if not credential and len(path) == 2:
                        endpoints, candidates = _primary_osrm(client, path, deadline)
                        for alternate in paths[1:]:
                            alternate[0], alternate[-1] = endpoints
                    else:
                        candidates = _candidates(_request(client, path, credential))
                except NoDrivingRouteError:
                    if len(path) == 2:
                        raise
                    break  # Only this waypoint is unreachable.
                except ProviderError as exc:
                    if credential:
                        token = ""
                        continue
                    if len(path) == 2:
                        raise
                    if exc.status == 503:
                        if not accepted:
                            raise
                        return _finish(accepted, deferred)
                    break
                before = len(accepted)
                for item in candidates:
                    if all(item.distinct_from(old, False) for old in accepted):
                        accepted.append(item)
                        if len(accepted) == 3:
                            break
                    else:
                        deferred.append(item)
                if len(accepted) > before:
                    break
    routes = _finish(accepted, deferred)
    cache.set(cache_key, routes, 900)
    return routes


def _finish(accepted: list[_Candidate], deferred: list[_Candidate]) -> list[dict]:
    if not accepted:
        raise NoDrivingRouteError
    for item in deferred:
        if len(accepted) == 3:
            break
        if all(item.distinct_from(old, True) for old in accepted):
            accepted.append(item)
    routes = []
    for number, item in enumerate(accepted, 1):
        name = f"Route {number}"
        if item.summary:
            name += f" · {item.summary}"
        routes.append({**item.route, "id": f"route-{number}", "name": name})
    return routes
