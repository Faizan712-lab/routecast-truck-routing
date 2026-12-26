from datetime import UTC, datetime, timedelta
from itertools import pairwise
from math import fsum, pi

import pytest

from routing.services.sampler import haversine, move, sample_route

START = datetime(2026, 1, 1, tzinfo=UTC)


def test_four_mile_trip_has_only_endpoints() -> None:
    a = [-105, 40]
    b = move(a, 0, 4)
    points = sample_route([a, b], 4, 480, START, 10)
    assert [p["distance_miles"] for p in points] == [0, 4]
    assert [p["segment_miles"] for p in points] == [4, 0]
    assert [p["eta"] for p in points] == [START, START + timedelta(minutes=8)]


@pytest.mark.parametrize("interval", [10, 25, 50])
@pytest.mark.parametrize("miles", [4, 100, 103.75])
def test_spacing_and_conservation(interval: int, miles: float) -> None:
    a = [179.8, 40]
    end = move(a, pi / 2, miles)
    points = sample_route([a, a, end], miles, 3600, START, interval)
    assert len(points) == len(range(0, int(miles + 0.99), interval)) + 1
    assert points[-1]["segment_miles"] == 0
    assert points[-1]["lng"] == end[0]
    assert fsum(p["segment_miles"] for p in points) == pytest.approx(miles)
    for p, q in pairwise(points):
        assert haversine([p["lng"], p["lat"]], [q["lng"], q["lat"]]) == pytest.approx(
            p["segment_miles"]
        )
        assert p["eta"] < q["eta"]
        assert p["eta"] == START + timedelta(seconds=p["distance_miles"] / miles * 3600)
    assert points[-1]["eta"] == START + timedelta(hours=1)


def test_bend_with_step_times() -> None:
    a = [-100, 40]
    b = move(a, 0, 50)
    c = move(b, pi / 2, 50)
    points = sample_route(
        [a, b, c],
        100,
        1000,
        START,
        25,
        [
            {"distance_miles": 50, "duration_seconds": 800},
            {"distance_miles": 50, "duration_seconds": 200},
        ],
    )
    assert [p["eta"] for p in points] == [
        START + timedelta(seconds=s) for s in (0, 400, 800, 900, 1000)
    ]
    assert [points[2]["lng"], points[2]["lat"]] == pytest.approx(b)


@pytest.mark.parametrize("interval", [0, 5, 15, 100])
def test_invalid_interval(interval: int) -> None:
    with pytest.raises(ValueError):
        sample_route([[0, 0], [1, 1]], 100, 1000, START, interval)
