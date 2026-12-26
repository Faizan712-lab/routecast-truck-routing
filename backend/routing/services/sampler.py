"""Great-circle interpolation in GeoJSON longitude, latitude order."""

from bisect import bisect_right
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from itertools import accumulate, pairwise
from math import asin, atan2, cos, degrees, isfinite, radians, sin, sqrt

Point = Sequence[float]
RADIUS = 3958.7613
METERS_PER_MILE = 1609.344


def haversine(a: Point, b: Point) -> float:
    lat1, lat2 = radians(a[1]), radians(b[1])
    h = (
        sin((lat2 - lat1) / 2) ** 2
        + cos(lat1) * cos(lat2) * sin(radians(b[0] - a[0]) / 2) ** 2
    )
    return 2 * RADIUS * asin(sqrt(min(1, h)))


def bearing(a: Point, b: Point) -> float:
    delta = radians(b[0] - a[0])
    x, y = radians(a[1]), radians(b[1])
    return atan2(sin(delta) * cos(y), cos(x) * sin(y) - sin(x) * cos(y) * cos(delta))


def move(a: Point, angle: float, miles: float) -> list[float]:
    lat = radians(a[1])
    d = miles / RADIUS
    end = asin(max(-1, min(1, sin(lat) * cos(d) + cos(lat) * sin(d) * cos(angle))))
    delta = atan2(sin(angle) * sin(d) * cos(lat), cos(d) - sin(lat) * sin(end))
    return [(a[0] + degrees(delta) + 180) % 360 - 180, degrees(end)]


def cumulative(line: Sequence[Point]) -> list[float]:
    return list(accumulate((haversine(a, b) for a, b in pairwise(line)), initial=0.0))


def interpolate(line: Sequence[Point], lengths: list[float], miles: float) -> Point:
    if miles <= 0:
        return line[0]
    if miles >= lengths[-1]:
        return line[-1]
    i = bisect_right(lengths, miles) - 1
    return move(line[i], bearing(line[i], line[i + 1]), miles - lengths[i])


def sample_route(
    coordinates: Sequence[Point],
    distance_miles: float,
    duration_seconds: float,
    departure_time: datetime,
    sample_interval_miles: int,
    segments: Sequence[dict] = (),
) -> list[dict]:
    if sample_interval_miles not in (10, 25, 50):
        raise ValueError("Interval must be 10, 25 or 50 miles.")
    if departure_time.utcoffset() is None:
        raise ValueError("Timezone required.")
    departure_time = departure_time.astimezone(UTC)
    lengths = cumulative(coordinates)
    if not (
        0 < distance_miles
        and isfinite(distance_miles)
        and lengths[-1] > 0
        and duration_seconds >= 0
        and isfinite(duration_seconds)
    ):
        raise ValueError("Invalid route geometry, distance or duration.")
    distances = list(accumulate((s["distance_miles"] for s in segments), initial=0.0))
    times = list(accumulate((s["duration_seconds"] for s in segments), initial=0.0))
    points = []
    miles = 0
    while miles < distance_miles:
        fraction = miles / distance_miles
        # Reconcile provider road mileage with the measured geometry length.
        lng, lat = interpolate(coordinates, lengths, fraction * lengths[-1])
        elapsed = fraction * duration_seconds
        if miles and distances[-1] and times[-1]:
            target = fraction * distances[-1]
            i = bisect_right(distances, target) - 1
            if i < len(segments):
                progress = (target - distances[i]) / (distances[i + 1] - distances[i])
                elapsed = (
                    (times[i] + progress * (times[i + 1] - times[i]))
                    / times[-1]
                    * duration_seconds
                )
        points.append(
            {
                "lng": lng,
                "lat": lat,
                "distance_miles": miles,
                "segment_miles": min(sample_interval_miles, distance_miles - miles),
                "eta": departure_time + timedelta(seconds=elapsed),
            }
        )
        miles += sample_interval_miles
    points.append(
        {
            "lng": coordinates[-1][0],
            "lat": coordinates[-1][1],
            "distance_miles": distance_miles,
            "segment_miles": 0,
            "eta": departure_time + timedelta(seconds=duration_seconds),
        }
    )
    return points
