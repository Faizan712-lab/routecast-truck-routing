"""Synthetic moving fronts for the demo. Never used for live forecasts."""

from dataclasses import dataclass
from datetime import datetime
from math import cos, exp, hypot, radians


@dataclass(frozen=True)
class Cell:
    x: float
    y: float
    hour: float
    radius: float
    wind: float
    snow: float

    def intensity(self, x: float, y: float, hour: float) -> float:
        age = hour - self.hour
        # Eastward movement with a slight northerly component.
        d = hypot(x - self.x - 13 * age, y - self.y - 5 * age)
        return exp(-0.5 * ((d / self.radius) ** 2 + (age / 4) ** 2))


class Storm:
    """Anchor cells to the trip, then evaluate one shared field at any location."""

    def __init__(self, routes: list[list[dict]], departure: datetime):
        self.departure = departure
        self.origin = routes[0][0]
        self.scale = 69 * cos(radians(self.origin["lat"]))
        self.cells: list[Cell] = []
        self.anchors: list[dict] = []
        tracks = [[self.position(p, p["eta"]) for p in route] for route in routes]
        # A narrow gust core, a broader windy snow band, and a calmer snowy detour.
        # Storms are independent of load. Only the risk engine sees the weight.
        profiles = [[(52, 1.3)], [(43, 2.3)] * 2 + [(43, 1.2)] * 4, [(29, 2.2)] * 4]
        for i, track in enumerate(tracks):
            others = [
                point for j, other in enumerate(tracks) if j != i for point in other
            ]
            candidates = track[1:-1] or track[:1]

            def clearance(
                point: tuple[float, float, float], nearby: list = others
            ) -> float:
                x, y, t = point
                if not nearby:
                    return float("inf")
                return min(
                    hypot(x - u - 13 * (t - s), y - v - 5 * (t - s))
                    for u, v, s in nearby
                )

            center = max(range(len(candidates)), key=lambda k: clearance(candidates[k]))
            indices = sorted(range(len(candidates)), key=lambda k: abs(k - center))
            for k, (wind, snow) in zip(indices, profiles[i]):
                point = candidates[k]
                radius = max(2, min(24, clearance(point) * 0.4, track[-1][2] * 1.8))
                self.cells.append(Cell(*point, radius, wind, snow))
                anchor = routes[i][k + 1 if len(track) > 2 else 0]
                self.anchors.append({"lat": anchor["lat"], "lng": anchor["lng"]})
        self.dx, self.dy, _ = tracks[0][-1]
        self.length_squared = max(1, self.dx**2 + self.dy**2)

    def position(self, point: dict, when: datetime) -> tuple[float, float, float]:
        x = ((point["lng"] - self.origin["lng"] + 180) % 360 - 180) * self.scale
        y = (point["lat"] - self.origin["lat"]) * 69
        return x, y, (when - self.departure).total_seconds() / 3600

    def at(self, point: dict, when: datetime) -> dict:
        x, y, h = self.position(point, when)
        # Project onto the trip axis so fronts also move on north/south corridors.
        along = (x * self.dx + y * self.dy) / self.length_squared
        # An existing squall departs ahead of the truck; a second front follows.
        squall = exp(-(((along - 0.42 - 0.065 * h) / 0.16) ** 2) - (h / 5) ** 2)
        front = exp(-(((along - 0.022 * (h - 6)) / 0.15) ** 2))
        wind = 14 + max(37 * squall, 29 * front)
        rain, snow = 0.42 * front, 1.6 * squall
        for cell in self.cells:
            strength = cell.intensity(x, y, h)
            wind = max(wind, 14 + (cell.wind - 14) * strength)
            snow = max(snow, cell.snow * strength)
            rain = max(rain, 0.17 * strength)
        return {
            "wind_mph": wind,
            "rain_in_hr": rain,
            "snow_in_hr": snow,
            "forecast_clamped": False,
        }
