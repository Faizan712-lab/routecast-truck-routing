from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from math import isfinite

import httpx
from django.core.cache import cache

from .providers import INVALID_DATA, ProviderError, get_json, key

FIELDS = ("wind_speed_10m", "rain", "showers", "snowfall")
WIND = {"mph": 1, "mp/h": 1, "km/h": 0.621371, "kmh": 0.621371, "m/s": 2.23694}
PRECIP = {
    "inch": Decimal(1),
    "in": Decimal(1),
    "inches": Decimal(1),
    "mm": Decimal("25.4"),
    "cm": Decimal("2.54"),
}
Forecast = tuple[datetime, list[tuple[float, float, float]]]


def _normalize(data: dict) -> Forecast:
    units = data["hourly_units"]
    hourly = data["hourly"]
    wind_factor = WIND[units["wind_speed_10m"].strip().lower()]
    divisors = [PRECIP[units[k].strip().lower()] for k in FIELDS[1:]]
    slots = []
    for i, timestamp in enumerate(hourly["time"]):
        dt = datetime.fromisoformat(timestamp)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        if i == 0:
            start = dt
        elif (dt - start).total_seconds() != i * 3600:
            raise ValueError
        wind = float(hourly["wind_speed_10m"][i]) * wind_factor
        # Add the converted liquid components before rounding to binary floats.
        # For example, 2.54 mm + 0.381 cm must remain exactly at the 0.25 cutoff.
        rain, showers, snow = (
            Decimal(str(hourly[k][i])) / divisor
            for k, divisor in zip(FIELDS[1:], divisors, strict=True)
        )
        if not all(
            isfinite(v) and v >= 0 for v in (wind, rain, showers, snow, rain + showers)
        ):
            raise ValueError
        slots.append((wind, float(rain + showers), float(snow)))
    if not slots:
        raise ValueError
    return start, slots


def forecasts(points: list[dict]) -> list[Forecast]:
    """Cache each location from a batch so overlapping routes reuse forecasts."""
    locations = [(round(p["lat"], 2), round(p["lng"], 2)) for p in points]
    keys = {loc: key("weather", loc) for loc in locations}
    found = cache.get_many(keys.values())
    missing = [loc for loc, k in keys.items() if k not in found]
    if missing:
        with httpx.Client(timeout=httpx.Timeout(20, connect=6)) as client:
            for i in range(0, len(missing), 50):
                batch = missing[i : i + 50]
                params = {
                    "latitude": ",".join(f"{lat:.2f}" for lat, _ in batch),
                    "longitude": ",".join(f"{lng:.2f}" for _, lng in batch),
                    "hourly": ",".join(FIELDS),
                    "wind_speed_unit": "mph",
                    "precipitation_unit": "inch",
                    "timezone": "UTC",
                    "forecast_days": 7,
                }
                data = get_json(
                    client, "https://api.open-meteo.com/v1/forecast", params, retries=2
                )
                rows = data if isinstance(data, list) else [data]
                try:
                    fresh = {
                        keys[loc]: _normalize(row)
                        for loc, row in zip(batch, rows, strict=True)
                    }
                except (InvalidOperation, *INVALID_DATA) as exc:
                    raise ProviderError(
                        "Incomplete forecast or unsupported weather units."
                    ) from exc
                cache.set_many(fresh, 600)
                found.update(fresh)
    return [found[keys[loc]] for loc in locations]


def at_time(forecast: Forecast, eta: datetime) -> dict:
    start, slots = forecast
    hours = (eta - start).total_seconds() / 3600
    index = max(0, min(len(slots) - 1, int(hours + 0.5)))
    wind, rain, snow = slots[index]
    return {
        "wind_mph": wind,
        "rain_in_hr": rain,
        "snow_in_hr": snow,
        "forecast_clamped": not 0 <= hours <= len(slots) - 1,
    }
