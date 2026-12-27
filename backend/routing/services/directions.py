import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from itertools import islice, pairwise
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


def _spurs(line: list[Point], lengths: list[float]) -> Iterator[tuple[float, float]]:
    """Yield start/end mileage for each reversal or retraced loop."""
    visited = {(round(line[0][0], 5), round(line[0][1], 5)): 0.0}
    previous = None
    for i, (a, b) in enumerate(pairwise(line), 1):
        if a == b:
            continue
        # Rejoining the same junction after a substantial detour is a loop.
        junction = (round(b[0], 5), round(b[1], 5))
        if junction in visited and lengths[i] - visited[junction] > 0.1:
            yield visited[junction], lengths[i]
        visited[junction] = lengths[i]
        heading = bearing(a, b)
        if previous is not None and cos(heading - previous) < -0.99:
            yield lengths[i - 1], lengths[i - 1]
        previous = heading


def _summary(legs: list[dict]) -> str:
    names = []
    for leg in legs:
        for part in (leg.get("summary") or "").split(","):
            name = re.sub(r"^(I|US) (\d+)", r"\1-\2", part.strip())
            if name and name not in names:
                names.append(name)
    return " / ".join(names)


class _Spur(ValueError):
    pass


def _normalize(raw: dict, *, allow_endpoint: bool = False) -> tuple[dict, Point]:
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
    doubles_back = any(_spurs(line, lengths)) or any(
        step.get("maneuver", {}).get("modifier") == "uturn"
        for leg in legs
        for step in (leg.get("steps") or [])
    )
    if doubles_back and not (
        allow_endpoint and any(_endpoint_spur(raw, i) for i in (0, -1))
    ):
        raise _Spur("Route doubles back")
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


class _NoMatch(NoDrivingRouteError):
    """Explicit provider NoRoute or NoSegment."""


OSRM = "https://router.project-osrm.org"
MAX_SNAP_MILES = 3000 / METERS_PER_MILE
FALLBACK_SECONDS = 15.0


def _request(
    client: httpx.Client, points: list[Point], token: str, deadline: float | None = None
) -> list:
    path = ";".join(f"{x:.6f},{y:.6f}" for x, y in points)
    params = {"overview": "full", "geometries": "geojson", "steps": "true"}
    if token:
        url = "https://api.mapbox.com/directions/v5/mapbox/driving/" + path
        params.update(alternatives="true", access_token=token)
    else:
        url = f"{OSRM}/route/v1/driving/{path}"
        params["alternatives"] = "3"
        # On intercontinental trips the public router can silently move a
        # missing endpoint thousands of miles onto a different continent.
        if haversine(points[0], points[-1]) > 5000:
            params["radiuses"] = "100000;" + "unlimited;" * (len(points) - 2) + "100000"
    data = _fetch(client, url, params, deadline)
    if not isinstance(data.get("routes"), list):
        raise ProviderError("Invalid directions response.", 500)
    if not token and len(points) == 2:
        try:
            for i, waypoint in enumerate(data.get("waypoints") or []):
                if (
                    not 0 <= waypoint.get("distance", 0) <= METERS_PER_MILE
                    or haversine(points[i], waypoint.get("location", points[i])) > 1
                ):
                    raise NoDrivingRouteError
        except INVALID_DATA as exc:
            raise ProviderError("Invalid directions response.", 500) from exc
        if data["routes"]:
            return _nearby_routes(data["routes"], points, 1.0)
    return data["routes"]


def _nearby_routes(routes: list, points: list[Point], limit: float) -> list:
    """Verify actual road endpoints even if the provider omits snap distances."""
    nearby = []
    for route in routes:
        try:
            line = route["geometry"]["coordinates"]
            if all(haversine(points[i], line[i]) <= limit for i in (0, -1)):
                nearby.append(route)
        except INVALID_DATA:
            continue
    if not nearby:
        raise NoDrivingRouteError
    return nearby


def _fetch(
    client: httpx.Client, url: str, params: dict, deadline: float | None
) -> dict:
    unavailable = "Unable to connect to the routing provider. Please try again later."
    try:
        if deadline is None:
            response = client.get(url, params=params)
            body = response.content
        else:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise NoDrivingRouteError
            # HTTPX read timeouts reset on each chunk of a large geometry.
            with client.stream(
                "GET", url, params=params, timeout=min(6.0, remaining)
            ) as response:
                body = bytearray()
                for chunk in response.iter_bytes():
                    if monotonic() >= deadline:
                        raise NoDrivingRouteError
                    body.extend(chunk)
    except httpx.RequestError as exc:
        raise ProviderError(unavailable, 503) from exc
    try:
        data = json.loads(body)
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    code, message = data.get("code"), str(data.get("message", "")).lower()
    if response.status_code >= 500 or response.status_code in (408, 429):
        raise ProviderError(unavailable, 503)
    if code in ("NoRoute", "NoSegment"):
        raise _NoMatch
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


def _endpoint_spur(raw: dict, index: int) -> bool:
    """Classify a rejected route without relaxing the original spur filter."""
    line = raw["geometry"]["coordinates"]
    end = line[index]
    try:
        turns = [
            step["maneuver"]["location"]
            for leg in raw.get("legs", [])
            for step in leg.get("steps") or []
            if step.get("maneuver", {}).get("modifier") == "uturn"
        ]
        lengths = cumulative(line)
        spans = list(_spurs(line, lengths))
        return (
            bool(turns or spans)
            and all(haversine(end, turn) <= 0.25 for turn in turns)
            and all(
                (stop if index == 0 else lengths[-1] - start) <= 0.25
                for start, stop in spans
            )
        )
    except INVALID_DATA:
        return False


def _candidates(
    raw: list, rejected: list | None = None, *, allow_endpoint: bool = False
) -> list[_Candidate]:
    result = []
    for candidate in raw:
        try:
            route, midpoint = _normalize(candidate, allow_endpoint=allow_endpoint)
            summary = _summary(candidate.get("legs", []))
        except _Spur:
            if rejected is not None:
                rejected.append(candidate)
            continue
        except INVALID_DATA:
            continue
        # Ignore shared endpoints and compare the interior road geometry.
        footprint = {(round(x, 5), round(y, 5)) for x, y in route["coordinates"][1:-1]}
        result.append(_Candidate(route, midpoint, footprint, summary))
    return result


def _nearest(client: httpx.Client, center: Point, deadline: float) -> list[Point]:
    url = f"{OSRM}/nearest/v1/driving/{center[0]:.6f},{center[1]:.6f}"
    try:
        data = _fetch(client, url, {"number": 5}, deadline)
    except NoDrivingRouteError:
        return []
    if not isinstance(data.get("waypoints"), list):
        raise ProviderError("Invalid nearest response.", 500)
    points: list[Point] = []
    for waypoint in data["waypoints"][:5]:
        try:
            lon, lat = waypoint["location"]
            point = (round(lon, 6), round(lat, 6))
            if (
                -180 <= lon <= 180
                and -90 <= lat <= 90
                and haversine(center, point) <= 1
                and point not in points
            ):
                points.append(point)
        except INVALID_DATA:
            continue
    return points


def _snap_points(
    client: httpx.Client, path: list[Point], index: int, rejected: list, deadline: float
) -> Iterator[Point]:
    origin, other = path[index], path[-1 if index == 0 else 0]
    used = [origin, *(r["geometry"]["coordinates"][index] for r in rejected)]
    seen = {(round(x, 6), round(y, 6)) for x, y in used}
    nearby = _nearest(client, origin, deadline)
    local = [p for p in nearby if p not in seen]
    yield from local[:2]
    # Probe beyond a junction only after its local road choices fail.
    if (
        not nearby
        or haversine(origin, other) < 4
        or any(haversine(origin, p) > 0.25 for p in nearby)
    ):
        return
    seen.update(nearby)
    heading = bearing(origin, other)
    for angle in (0, pi / 2, -pi / 2):
        center = move(origin, heading + angle, 2000 / METERS_PER_MILE)
        for point in _nearest(client, center, deadline):
            if point not in seen and 0.75 < haversine(origin, point) <= MAX_SNAP_MILES:
                seen.add(point)
                yield point
                break


def _snap_retry(
    client: httpx.Client, path: list[Point], ends: dict[int, list], deadline: float
) -> list[_Candidate]:
    """Try at most four routes. Never use a waypoint detour as a last resort."""
    deadline = min(deadline, monotonic() + FALLBACK_SECONDS)
    reserve = [route for routes in ends.values() for route in routes]
    try:
        for index, rejected in ends.items():
            points = _snap_points(client, path, index, rejected, deadline)
            for point in islice(points, 4 // len(ends)):
                trial = path.copy()
                trial[index] = point
                try:
                    raw = _request(client, trial, "", deadline)
                    nearby = _nearby_routes(raw, path, MAX_SNAP_MILES)
                except NoDrivingRouteError:
                    continue
                candidates = _candidates(nearby, reserve if rejected else None)
                if candidates:
                    return candidates
    except ProviderError as exc:
        if not reserve or exc.status != 503:
            raise
    # Recheck every maneuver and loop before accepting a short endpoint reversal.
    eligible = _candidates(reserve, allow_endpoint=True)
    if not eligible:
        raise NoDrivingRouteError
    return [
        min(
            eligible,
            key=lambda c: (c.route["duration_seconds"], c.route["distance_miles"]),
        )
    ]


def _primary_osrm(
    client: httpx.Client, path: list[Point], deadline: float
) -> tuple[list[_Candidate], bool]:
    try:
        raw = _request(client, path, "")
    except _NoMatch:
        ends = {0: [], -1: []}
    else:
        rejected: list[dict] = []
        candidates = _candidates(raw, rejected)
        if candidates or not rejected:
            return candidates, False
        # A separate invalid alternative must not veto an endpoint-only route.
        ends = {}
        for route in rejected:
            for index in (0, -1):
                if _endpoint_spur(route, index):
                    ends.setdefault(index, []).append(route)
                    break
        if not ends:
            return candidates, False
    return _snap_retry(client, path, ends, deadline), True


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
    started = monotonic()
    deadline = started + 15
    snapped = False
    with httpx.Client(
        timeout=12, headers={"User-Agent": "WeatherAwareTruckRouting/1.0"}
    ) as client:
        for path in paths:
            if (
                snapped
                or len(accepted) == 3
                or (len(path) > 2 and monotonic() >= deadline)
            ):
                break
            for credential in [token, ""] if token else [""]:
                try:
                    if credential:
                        candidates = _candidates(_request(client, path, credential))
                    elif len(path) == 2:
                        candidates, snapped = _primary_osrm(client, path, started + 24)
                    else:
                        candidates = _candidates(_request(client, path, "", deadline))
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
