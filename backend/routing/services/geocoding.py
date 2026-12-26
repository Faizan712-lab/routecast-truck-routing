import httpx
from django.conf import settings
from django.core.cache import cache

from .providers import INVALID_DATA, ProviderError, get_json, key


def _place(label: str, lat: float, lng: float) -> dict:
    lat, lng = float(lat), float(lng)
    if not label.strip() or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ValueError
    return {"label": label.strip(), "lat": lat, "lng": lng}


def _photon(feature: dict) -> dict:
    props = feature["properties"]
    parts = [props.get(k) for k in ("name", "street", "city", "state", "country")]
    label = ", ".join(dict.fromkeys(filter(None, parts)))
    lng, lat = feature["geometry"]["coordinates"]
    return _place(label, lat, lng)


def geocode(query: str) -> list[dict]:
    query = " ".join(query.split())
    cache_key = key("geocode", query.casefold())
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    params = {"q": query, "limit": 5}
    with httpx.Client(
        timeout=4, headers={"User-Agent": "WeatherAwareTruckRouting/1.0"}
    ) as client:
        try:
            data = get_json(client, "https://photon.komoot.io/api/", params)
            results = [_photon(feature) for feature in data["features"][:5]]
        except (ProviderError, *INVALID_DATA):
            if not settings.NOMINATIM_SEARCH_URL:
                raise ProviderError("Geocoding temporarily unavailable.", 503)
            try:
                data = get_json(
                    client,
                    settings.NOMINATIM_SEARCH_URL,
                    {**params, "format": "jsonv2"},
                )
                results = [
                    _place(p["display_name"], p["lat"], p["lon"]) for p in data[:5]
                ]
            except INVALID_DATA as exc:
                raise ProviderError("Invalid geocoding response.") from exc
    cache.set(cache_key, results, 3600)
    return results
