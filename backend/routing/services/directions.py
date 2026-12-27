import json
import re
from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise, takewhile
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


class _Spur(ValueError):
    pass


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
    return data["routes"]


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
                "GET", url, params=params, timeout=min(2.5, remaining)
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
        if turns:
            return all(haversine(end, turn) <= 0.25 for turn in turns)
        points = iter(line) if index == 0 else reversed(line)
        local = list(takewhile(lambda p: haversine(end, p) <= 0.25, points))
        return _has_spur(local, cumulative(local))
    except INVALID_DATA:
        return False


def _candidates(raw: list, rejected: list | None = None) -> list[_Candidate]:
    result = []
    for candidate in raw:
        try:
            route, midpoint = _normalize(candidate)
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


def _snap_retry(
    client: httpx.Client, path: list[Point], ends: dict[int, list], deadline: float
) -> list[_Candidate]:
    """Two distinct roads per affected endpoint, sharing one time budget."""
    deadline = min(deadline, monotonic() + 7)
    for index, rejected in ends.items():
        x, y = path[index]
        url = f"{OSRM}/nearest/v1/driving/{x:.6f},{y:.6f}"
        try:
            data = _fetch(client, url, {"number": 5}, deadline)
        except NoDrivingRouteError:
            continue
        if not isinstance(data.get("waypoints"), list):
            raise ProviderError("Invalid nearest response.", 500)
        seen = {(round(x, 6), round(y, 6))}
        for route in rejected:
            lon, lat = route["geometry"]["coordinates"][index]
            seen.add((round(lon, 6), round(lat, 6)))
        attempts = 0
        for waypoint in data["waypoints"][:5]:
            try:
                lon, lat = waypoint["location"]
                point = (round(lon, 6), round(lat, 6))
                if not (-180 <= lon <= 180 and -90 <= lat <= 90):
                    continue
                if point in seen or haversine(path[index], point) > 1:
                    continue
            except INVALID_DATA:
                continue
            seen.add(point)
            trial = path.copy()
            trial[index] = point
            attempts += 1
            try:
                candidates = _candidates(_request(client, trial, "", deadline))
                if candidates:
                    return candidates
            except NoDrivingRouteError:
                pass
            if attempts == 2:
                break
    raise NoDrivingRouteError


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
        if not raw or len(rejected) != len(raw):
            return candidates, False
        ends = {
            i: rejected for i in (0, -1) if all(_endpoint_spur(r, i) for r in rejected)
        }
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
    deadline = monotonic() + 15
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
                        candidates, snapped = _primary_osrm(client, path, deadline)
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
