"""Weather risk and route comparison using only the Python standard library."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import IntEnum
from math import floor, fsum, isfinite
from typing import NamedTuple


class RiskLevel(IntEnum):
    LOW = 0
    MODERATE = 1
    HIGH = 2
    SEVERE = 3
    NO_TRAVEL = 4

    @property
    def label(self) -> str:
        return self.name.replace("_", " ").title()


@dataclass(frozen=True, slots=True)
class CheckpointRisk:
    segment_miles: float
    wind_level: RiskLevel
    rain_level: RiskLevel
    snow_level: RiskLevel
    load_escalated: bool

    def __post_init__(self) -> None:
        _validate(segment_miles=self.segment_miles)

    @property
    def overall_risk(self) -> RiskLevel:
        return max(self.wind_level, self.rain_level, self.snow_level)

    @property
    def primary_factor(self) -> str:
        level = self.overall_risk
        if level == RiskLevel.LOW:
            return "No elevated weather hazards"
        hazards = {
            "Wind": self.wind_level,
            "Rain": self.rain_level,
            "Snow": self.snow_level,
        }
        names = ", ".join(name for name, risk in hazards.items() if risk == level)
        factor = f"{names} ({level.label})"
        if self.load_escalated:
            factor += f" — load weight escalated wind to {self.wind_level.label}"
        return factor


@dataclass(frozen=True, slots=True)
class RouteSummary:
    route_id: str
    duration_seconds: float
    avg_risk: float
    max_risk: RiskLevel
    no_travel_miles: float
    severe_miles: float
    high_miles: float
    moderate_miles: float
    low_miles: float

    def __post_init__(self) -> None:
        _validate(
            duration_seconds=self.duration_seconds,
            avg_risk=self.avg_risk,
            no_travel_miles=self.no_travel_miles,
            severe_miles=self.severe_miles,
            high_miles=self.high_miles,
            moderate_miles=self.moderate_miles,
            low_miles=self.low_miles,
        )

    @property
    def ranking_key(self) -> tuple[float, float, float, float, float]:
        return (
            self.no_travel_miles,
            self.severe_miles,
            self.high_miles,
            round(self.avg_risk, 4),
            self.duration_seconds,
        )


class Ranking(NamedTuple):
    ranked_routes: list[RouteSummary]
    recommendation_reason: str


def _validate(**values: float) -> None:
    for name, value in values.items():
        if not isfinite(value) or value < 0:
            raise ValueError(f"{name} must be finite and non-negative")


def wind_risk(wind_mph: float, load_weight_lbs: float) -> tuple[RiskLevel, bool]:
    """Return wind severity and whether load weight raised it by one tier."""
    _validate(wind_mph=wind_mph, load_weight_lbs=load_weight_lbs)
    if wind_mph >= 55:
        return RiskLevel.NO_TRAVEL, False
    if wind_mph >= 45:
        if load_weight_lbs > 30_000:
            return RiskLevel.NO_TRAVEL, True
        return RiskLevel.SEVERE, False
    if wind_mph >= 35:
        if load_weight_lbs > 40_000:
            return RiskLevel.SEVERE, True
        return RiskLevel.HIGH, False
    if wind_mph >= 25:
        return RiskLevel.MODERATE, False
    return RiskLevel.LOW, False


def rain_risk(rain_in_hr: float) -> RiskLevel:
    _validate(rain_in_hr=rain_in_hr)
    if rain_in_hr < 0.10:
        return RiskLevel.LOW
    if rain_in_hr <= 0.25:
        return RiskLevel.MODERATE
    if rain_in_hr <= 0.50:
        return RiskLevel.HIGH
    if rain_in_hr <= 1.00:
        return RiskLevel.SEVERE
    return RiskLevel.NO_TRAVEL


def snow_risk(snow_in_hr: float) -> RiskLevel:
    _validate(snow_in_hr=snow_in_hr)
    if snow_in_hr < 0.5:
        return RiskLevel.LOW
    if snow_in_hr <= 1.0:
        return RiskLevel.MODERATE
    if snow_in_hr <= 2.0:
        return RiskLevel.HIGH
    if snow_in_hr <= 3.0:
        return RiskLevel.SEVERE
    return RiskLevel.NO_TRAVEL


def evaluate_checkpoint(
    wind_mph: float,
    rain_in_hr: float,
    snow_in_hr: float,
    load_weight_lbs: float,
    segment_miles: float,
) -> CheckpointRisk:
    wind, escalated = wind_risk(wind_mph, load_weight_lbs)
    return CheckpointRisk(
        segment_miles, wind, rain_risk(rain_in_hr), snow_risk(snow_in_hr), escalated
    )


def summarize_route(
    route_id: str, duration_seconds: float, checkpoints: Iterable[CheckpointRisk]
) -> RouteSummary:
    """Include point hazards in max_risk even when their segment has zero length."""
    segments: dict[RiskLevel, list[float]] = {level: [] for level in RiskLevel}
    for point in checkpoints:
        segments[point.overall_risk].append(point.segment_miles)

    miles = {level: fsum(values) for level, values in segments.items()}
    total = fsum(miles.values())
    if total == 0:
        raise ValueError("A route must have positive total segment miles")
    weighted = fsum(level * distance for level, distance in miles.items())
    return RouteSummary(
        route_id=route_id,
        duration_seconds=duration_seconds,
        avg_risk=weighted / total,
        max_risk=max(level for level in RiskLevel if segments[level]),
        no_travel_miles=miles[RiskLevel.NO_TRAVEL],
        severe_miles=miles[RiskLevel.SEVERE],
        high_miles=miles[RiskLevel.HIGH],
        moderate_miles=miles[RiskLevel.MODERATE],
        low_miles=miles[RiskLevel.LOW],
    )


def _label(route_id: str) -> str:
    prefix, _, number = route_id.partition("-")
    return f"Route {number}" if prefix == "route" and number.isdigit() else route_id


def _duration(seconds: float, precise: bool = False) -> str:
    minutes = floor(seconds / 60) if precise else floor(seconds / 60 + 0.5)
    hours, minutes_part = divmod(minutes, 60)
    label = f"{hours}h {minutes_part:02d}m"
    return f"{label} {seconds % 60:g}s" if precise else label


def rank_routes(routes: Iterable[RouteSummary]) -> Ranking:
    """Compare the first two sorted routes using the same key as the sort."""
    ranked = sorted(routes, key=lambda route: route.ranking_key)
    if not ranked:
        raise ValueError("At least one route is required")

    winner = ranked[0]
    warning = ""
    if winner.no_travel_miles > 0:
        warning = "Safety warning! All routes include No Travel miles. Do not travel. "

    name = _label(winner.route_id)
    if len(ranked) == 1:
        return Ranking(ranked, warning + f"{name} is the only route.")

    runner_up = ranked[1]
    other = _label(runner_up.route_id)
    criteria = (
        "fewer No Travel miles",
        "fewer Severe miles",
        "fewer High miles",
        "lower average risk",
        "a shorter drive",
    )
    for criterion, first, second in zip(
        criteria, winner.ranking_key, runner_up.ranking_key, strict=True
    ):
        if first != second:
            if criterion == criteria[-1]:
                precise = _duration(first) == _duration(second)
                comparison = (
                    f"{_duration(first, precise)} vs {_duration(second, precise)}"
                )
            else:
                comparison = f"{first:g} vs {second:g}"
            reason = f"{name} ranks ahead of {other} with {criterion} ({comparison})."
            return Ranking(ranked, warning + reason)

    return Ranking(
        ranked,
        warning + f"{name} and {other} tie on all criteria. Input order retained.",
    )
