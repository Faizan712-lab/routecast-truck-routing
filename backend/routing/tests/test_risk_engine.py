from collections.abc import Callable
from math import inf, nan, nextafter

import pytest

from routing.services.risk_engine import (
    RiskLevel,
    RouteSummary,
    evaluate_checkpoint,
    rain_risk,
    rank_routes,
    snow_risk,
    summarize_route,
    wind_risk,
)

LOW, MODERATE, HIGH, SEVERE, NO_TRAVEL = RiskLevel


def test_levels_and_labels() -> None:
    assert [level.value for level in RiskLevel] == [0, 1, 2, 3, 4]
    assert [level.label for level in RiskLevel] == [
        "Low",
        "Moderate",
        "High",
        "Severe",
        "No Travel",
    ]


@pytest.mark.parametrize(
    "mph, expected",
    [
        (0, LOW),
        (24.9, LOW),
        (25, MODERATE),
        (34.6, MODERATE),
        (34.9, MODERATE),
        (35, HIGH),
        (44.9, HIGH),
        (45, SEVERE),
        (54.9, SEVERE),
        (55, NO_TRAVEL),
        (90, NO_TRAVEL),
    ],
)
def test_wind(mph: float, expected: RiskLevel) -> None:
    assert wind_risk(mph, 1) == (expected, False)


@pytest.mark.parametrize(
    "mph, load, level, escalated",
    [
        (34.99, 50_000, MODERATE, False),
        (35, 40_000, HIGH, False),
        (35, 40_001, SEVERE, True),
        (44.99, 40_000, HIGH, False),
        (44.99, 40_001, SEVERE, True),
        (45, 30_000, SEVERE, False),
        (45, 30_001, NO_TRAVEL, True),
        (54.99, 30_000, SEVERE, False),
        (54.99, 30_001, NO_TRAVEL, True),
        (55, 0, NO_TRAVEL, False),
        (55, 50_000, NO_TRAVEL, False),
    ],
)
def test_load_rules(mph: float, load: float, level: RiskLevel, escalated: bool) -> None:
    point = evaluate_checkpoint(mph, 0, 0, load, 1)
    assert point.wind_level == point.overall_risk == level
    assert point.load_escalated is escalated
    assert ("load weight" in point.primary_factor) is escalated


@pytest.mark.parametrize(
    "classify, boundary, below, at, above",
    [
        (rain_risk, 0.10, LOW, MODERATE, MODERATE),
        (rain_risk, 0.25, MODERATE, MODERATE, HIGH),
        (rain_risk, 0.50, HIGH, HIGH, SEVERE),
        (rain_risk, 1.00, SEVERE, SEVERE, NO_TRAVEL),
        (snow_risk, 0.5, LOW, MODERATE, MODERATE),
        (snow_risk, 1.0, MODERATE, MODERATE, HIGH),
        (snow_risk, 2.0, HIGH, HIGH, SEVERE),
        (snow_risk, 3.0, SEVERE, SEVERE, NO_TRAVEL),
    ],
)
def test_precipitation_boundaries(
    classify: Callable[[float], RiskLevel],
    boundary: float,
    below: RiskLevel,
    at: RiskLevel,
    above: RiskLevel,
) -> None:
    assert classify(nextafter(boundary, -inf)) == below
    assert classify(boundary) == at
    assert classify(nextafter(boundary, inf)) == above


@pytest.mark.parametrize(
    "wind, rain, snow, load, level, factor",
    [
        (0, 0, 0, 0, LOW, "No elevated weather hazards"),
        (35, 0.1, 0, 0, HIGH, "Wind (High)"),
        (30, 0.6, 1.2, 0, SEVERE, "Rain (Severe)"),
        (45, 0.5, 3.1, 0, NO_TRAVEL, "Snow (No Travel)"),
        (0, 0.4, 2, 0, HIGH, "Rain, Snow (High)"),
        (55, 2, 4, 0, NO_TRAVEL, "Wind, Rain, Snow (No Travel)"),
        (
            35,
            1,
            0,
            40_001,
            SEVERE,
            "Wind, Rain (Severe) — load weight escalated wind to Severe",
        ),
        (
            35,
            2,
            0,
            40_001,
            NO_TRAVEL,
            "Rain (No Travel) — load weight escalated wind to Severe",
        ),
    ],
)
def test_primary_factor(
    wind: float, rain: float, snow: float, load: float, level: RiskLevel, factor: str
) -> None:
    point = evaluate_checkpoint(wind, rain, snow, load, 1)
    assert point.overall_risk == level
    assert point.primary_factor == factor


@pytest.mark.parametrize(
    "field",
    ["wind_mph", "rain_in_hr", "snow_in_hr", "load_weight_lbs", "segment_miles"],
)
@pytest.mark.parametrize("invalid", [-0.01, inf, nan])
def test_invalid_input(field: str, invalid: float) -> None:
    inputs: dict[str, float] = {
        "wind_mph": 0,
        "rain_in_hr": 0,
        "snow_in_hr": 0,
        "load_weight_lbs": 0,
        "segment_miles": 1,
    }
    inputs[field] = invalid
    with pytest.raises(ValueError, match=field):
        evaluate_checkpoint(**inputs)


def route(name: str, seconds: float, miles: tuple[float, ...]) -> RouteSummary:
    """Distances in descending severity order, starting with No Travel."""
    return summarize_route(
        name,
        seconds,
        (
            evaluate_checkpoint(wind, 0, 0, 0, distance)
            for wind, distance in zip((55, 45, 35, 25, 0), miles, strict=True)
            if distance
        ),
    )


def test_summary() -> None:
    summary = route("A", 100, (0.5, 1, 2, 3, 13.5))
    assert summary.max_risk == NO_TRAVEL
    assert summary.avg_risk == pytest.approx(12 / 20)
    assert summary.no_travel_miles == 0.5
    assert summary.severe_miles == 1
    assert summary.high_miles == 2
    assert summary.moderate_miles == 3
    assert summary.low_miles == 13.5


def test_repeated_tier_and_zero_length_point() -> None:
    summary = summarize_route(
        "A",
        20,
        [
            evaluate_checkpoint(55, 0, 0, 0, 0),
            evaluate_checkpoint(0, 0.5, 0, 0, 0.25),
            evaluate_checkpoint(0, 0, 2, 0, 0.5),
        ],
    )
    assert summary.high_miles == 0.75
    assert summary.no_travel_miles == 0
    assert summary.max_risk == NO_TRAVEL
    assert summary.avg_risk == 2


@pytest.mark.parametrize("count", [0, 1])
def test_no_distance(count: int) -> None:
    with pytest.raises(ValueError, match="positive total"):
        summarize_route("A", 0, [evaluate_checkpoint(0, 0, 0, 0, 0)] * count)


@pytest.mark.parametrize(
    "first, second, criterion",
    [
        ((0, 99, 1, 0, 0), (0.01, 0, 0, 0, 100), "fewer No Travel miles"),
        ((0, 0, 90, 0, 0), (0, 1, 0, 0, 99), "fewer Severe miles"),
        ((0, 0, 0, 90, 0), (0, 0, 1, 0, 99), "fewer High miles"),
        ((0, 0, 0, 1, 9), (0, 0, 0, 2, 8), "lower average risk"),
    ],
)
def test_ranking_priority(
    first: tuple[float, ...], second: tuple[float, ...], criterion: str
) -> None:
    winner = route("A", 200, first)
    runner = route("B", 100, second)
    last = route("C", 1, (1, 0, 0, 0, 0))
    ranked, reason = rank_routes([last, runner, winner])
    assert ranked == [winner, runner, last]
    assert "A ranks ahead of B" in reason
    assert criterion in reason
    assert "warning" not in reason


def test_fourth_decimal_precedes_duration() -> None:
    safer = route("A", 200, (0, 0, 0, 1, 9999))
    faster = route("B", 100, (0, 0, 0, 2, 9998))
    ranked, reason = rank_routes([faster, safer])
    assert ranked == [safer, faster]
    assert "lower average risk" in reason


def test_duration_breaks_rounded_average_tie() -> None:
    faster = route("A", 99, (0, 0, 0, 1, 99999))
    slower = route("B", 100, (0, 0, 0, 0, 100000))
    assert faster.avg_risk > slower.avg_risk
    ranked, reason = rank_routes([slower, faster])
    assert ranked == [faster, slower]
    assert "a shorter drive (0h 01m 39s vs 0h 01m 40s)" in reason


def test_driver_facing_recommendation() -> None:
    first = route("route-1", 33261, (0, 0, 0, 0, 1))
    second = route("route-2", 38008.8, (0, 0, 0, 0, 1))
    assert rank_routes([second, first]).recommendation_reason == (
        "Route 1 ranks ahead of Route 2 with a shorter drive (9h 14m vs 10h 33m)."
    )


def test_all_no_travel() -> None:
    a = route("A", 200, (1, 50, 0, 0, 0))
    b = route("B", 100, (2, 0, 0, 0, 0))
    ranked, reason = rank_routes([b, a])
    assert ranked == [a, b]
    assert "All routes include No Travel miles. Do not travel." in reason
    assert "fewer No Travel miles" in reason


def test_equal_and_single_routes() -> None:
    a = route("A", 10, (1, 0, 0, 0, 0))
    b = route("B", 10, (1, 0, 0, 0, 0))
    ranked, reason = rank_routes([b, a])
    assert ranked == [b, a]
    assert "tie on all criteria" in reason
    assert "Do not travel" in rank_routes([a]).recommendation_reason
    with pytest.raises(ValueError):
        rank_routes([])
