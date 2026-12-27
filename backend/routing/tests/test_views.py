from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from django.core.cache import cache
from django.test import Client, override_settings

from routing.services import directions, weather
from routing.services.providers import ProviderError
from routing.services.risk_engine import RiskLevel, evaluate_checkpoint

START = datetime(2026, 1, 1, tzinfo=UTC)
BODY = {
    "origin": {"lat": 40, "lng": -105, "label": "Denver"},
    "destination": {"lat": 41, "lng": -96, "label": "Omaha"},
    "load_weight_lbs": 42000,
    "departure_time": START.isoformat(),
    "sample_interval_miles": 25,
}
URL = "/api/routes/analyze/"


@pytest.fixture(autouse=True)
def prepare_services(settings: Any, tmp_path: Path) -> None:
    settings.STATIC_ROOT = tmp_path
    cache.clear()


def response(data: object, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status, json=data, request=httpx.Request("GET", "https://example.com")
    )


def route(lat: float) -> dict:
    return {
        "distance": 870000,
        "duration": 33000,
        "legs": [{"steps": [{"distance": 870000, "duration": 33000}]}],
        "geometry": {
            "type": "LineString",
            "coordinates": [[-105, 40], [-100, lat], [-96, 41]],
        },
    }


def forecast() -> dict:
    return {
        "hourly_units": {
            "wind_speed_10m": "km/h",
            "rain": "mm",
            "showers": "inch",
            "snowfall": "cm",
        },
        "hourly": {
            "time": ["2026-01-01T00:00", "2026-01-01T01:00"],
            "wind_speed_10m": [10, 20],
            "rain": [25.4, 0],
            "showers": [0.3, 0],
            "snowfall": [2.54, 0],
        },
    }


def fake_get(url: str, params: dict) -> httpx.Response:
    if "open-meteo" in url:
        n = len(params["latitude"].split(","))
        assert (
            1 <= n <= 50
            and params["forecast_days"] == 7
            and params["timezone"] == "UTC"
        )
        return response([forecast()] * n if n > 1 else forecast())
    return response({"routes": [route(40), route(42), route(39)]})


@pytest.mark.parametrize("scenario", ["live", "storm_demo"])
@override_settings(MAPBOX_ACCESS_TOKEN="")
def test_analyze(client: Client, scenario: str) -> None:
    with patch.object(httpx.Client, "get", side_effect=fake_get) as get:
        body = BODY if scenario == "live" else {**BODY, "scenario": scenario}
        r = client.post(URL, body, content_type="application/json")
        assert r.status_code == 200
        data = r.json()
        assert data["scenario"] == scenario
        assert data["forecast_clamped"] == (scenario == "live")
        assert data["recommended_route_id"] == data["routes"][0]["id"]
        assert len(data["routes"]) == 3
        assert data["routes"][0]["checkpoints"][0]["eta"] == "2026-01-01T00:00:00Z"
        assert data["heatmap"]["hours"] == list(range(48))
        assert len(data["heatmap"]["timestamps"]) == 48
        assert 1 <= len(data["heatmap"]["points"]) <= 80
        for p in data["heatmap"]["points"]:
            for field in ("wind_mph", "rain_in_hr", "snow_in_hr", "risk"):
                assert len(p[field]) == 48
        if scenario == "storm_demo":
            assert get.call_count == 1
            assert max(max(p["risk"]) for p in data["heatmap"]["points"]) == 4
            assert any(len(set(p["risk"])) > 1 for p in data["heatmap"]["points"])
            for load, expected in [
                (30000, "route-1"),
                (30001, "route-2"),
                (40000, "route-2"),
                (40001, "route-3"),
            ]:
                result = client.post(
                    URL,
                    {**body, "load_weight_lbs": load},
                    content_type="application/json",
                )
                assert result.json()["recommended_route_id"] == expected
            assert get.call_count == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("load_weight_lbs", -1),
        ("load_weight_lbs", 120001),
        ("load_weight_lbs", "nan"),
        ("sample_interval_miles", 12),
        ("departure_time", "invalid"),
        ("scenario", "fake"),
        ("origin", {**BODY["origin"], "lat": 91}),
        ("destination", BODY["origin"]),
        ("destination", {**BODY["origin"], "lat": 40.007}),
        ("origin", {}),
        ("destination", {**BODY["destination"], "lng": 181}),
    ],
)
def test_validation(client: Client, field: str, value: object) -> None:
    with patch.object(httpx.Client, "get", side_effect=AssertionError):
        r = client.post(URL, {**BODY, field: value}, content_type="application/json")
        assert r.status_code == 400 and field in r.json()


@pytest.mark.parametrize(
    "bad_line",
    [
        [[-105, 40], [-100, 40], [-100, 41], [-100, 40], [-96, 41]],
        [[-105, 40], [-100, 40], [-100, 41], [-99.999, 40], [-96, 41]],
        [
            [-105, 40],
            [-100, 40],
            [-100, 41],
            [-99, 41],
            [-99, 40],
            [-100, 40],
            [-96, 41],
        ],
    ],
)
def test_reject_waypoint_spurs(bad_line: list) -> None:
    candidate = route(40)
    candidate["geometry"]["coordinates"] = bad_line
    with pytest.raises(ValueError, match="doubles back"):
        directions._normalize(candidate)


@override_settings(MAPBOX_ACCESS_TOKEN="")
def test_skip_narrow_variants_and_name_highways() -> None:
    base = route(40)
    base["legs"][0]["summary"] = "I 76 E, I 80 E, I 80 E"
    base["geometry"]["coordinates"] = [[-105 + i, 40] for i in range(10)]
    duplicate = route(40)
    duplicate["geometry"]["coordinates"] = [*base["geometry"]["coordinates"]]
    duplicate["geometry"]["coordinates"][5] = [-100, 41]
    reverse = route(40)
    reverse["legs"][0]["steps"][0]["maneuver"] = {"modifier": "uturn"}
    with patch.object(
        directions,
        "_request",
        side_effect=[[base], [duplicate], [reverse], [route(42)], [route(39)]],
    ) as request:
        routes = directions.get_routes(BODY["origin"], BODY["destination"])
    assert request.call_count == 5
    assert [r["name"] for r in routes] == [
        "Route 1 · I-76 E / I-80 E",
        "Route 2",
        "Route 3",
    ]


@pytest.mark.parametrize(
    "distance,hours,offset,point_clamped",
    [
        (1601, 32, 0, False),
        (1650, 40, 130, True),
        (100, 2, 144, False),
    ],
)
def test_forecast_window(
    client: Client, distance: int, hours: int, offset: int, point_clamped: bool
) -> None:
    routes = [
        {
            "id": f"route-{i}",
            "name": f"Route {i}",
            "coordinates": [[-105, 40], [-95, 41 + i], [-76, 41]],
            "distance_miles": distance,
            "duration_seconds": hours * 3600,
            "segments": [],
        }
        for i in range(1, 4)
    ]

    def seven_days(points: list) -> list:
        return [(START, [(12.0, 0.0, 0.0)] * 168)] * len(points)

    body = {**BODY, "departure_time": (START + timedelta(hours=offset)).isoformat()}
    with (
        patch.object(directions, "get_routes", return_value=routes),
        patch.object(weather, "forecasts", side_effect=seven_days),
    ):
        response_data = client.post(URL, body, content_type="application/json").json()
    assert response_data["forecast_clamped"] == (offset + 47 > 167)
    for r in response_data["routes"]:
        assert not r["checkpoints"][0]["forecast_clamped"]
        assert r["checkpoints"][-1]["forecast_clamped"] is point_clamped


def test_mixed_units_do_not_cross_risk_thresholds() -> None:
    raw = forecast()
    raw["hourly_units"].update(showers="cm", snowfall="mm")
    raw["hourly"].update(
        wind_speed_10m=[55, 57],
        rain=[2.54, 2.54],
        showers=[0.381, 0.382],
        snowfall=[25.4, 25.41],
    )
    with patch.object(httpx.Client, "get", return_value=response(raw)):
        series = weather.forecasts([BODY["origin"]])[0]
    assert series[1][0] == pytest.approx((55 * 0.621371, 0.25, 1))
    for values, expected in zip(
        series[1], [RiskLevel.MODERATE, RiskLevel.HIGH], strict=True
    ):
        p = evaluate_checkpoint(*values, 0, 1)
        assert p.wind_level == p.rain_level == p.snow_level == expected


@override_settings(MAPBOX_ACCESS_TOKEN="test")
def test_fallback_waypoints_and_cache(client: Client) -> None:
    replies = [
        response({}, 401),
        response({"routes": [route(40), route(40.001)]}),
        response({"routes": [route(42)]}),
        response({"routes": [route(39)]}),
    ]
    with patch.object(httpx.Client, "get", side_effect=replies) as get:
        for _ in range(2):
            r = client.post(
                URL, {**BODY, "scenario": "storm_demo"}, content_type="application/json"
            )
            assert r.status_code == 200
        assert get.call_count == 4
        assert get.call_args_list[0].kwargs["params"]["alternatives"] == "true"
        assert get.call_args_list[1].kwargs["params"]["alternatives"] == "3"
        assert get.call_args_list[2].args[0].count(";") == 2


@pytest.mark.parametrize(
    "token,status,payload",
    [
        ("", 400, {"code": "NoRoute"}),
        ("test", 200, {"code": "NoRoute", "message": "No route found"}),
        ("test", 400, {"code": "NoSegment"}),
        ("", 200, {"code": "Ok", "routes": []}),
        ("", 400, {"message": "No route found between points"}),
    ],
)
def test_disconnected_locations(
    client: Client, settings: Any, token: str, status: int, payload: dict
) -> None:
    settings.MAPBOX_ACCESS_TOKEN = token
    with patch.object(
        httpx.Client, "get", return_value=response(payload, status)
    ) as get:
        r = client.post(URL, BODY, content_type="application/json")
    assert r.status_code == 422
    assert r.json() == {
        "detail": "No driving route is available between these locations. They may be separated by water, an international border, or an unconnected road network."
    }
    if not token and payload.get("code") == "NoRoute":
        assert get.call_count == 3
        assert all("/nearest/" in c.args[0] for c in get.call_args_list[1:])
    else:
        assert get.call_count == 1
    assert ("mapbox" in get.call_args.args[0]) == bool(token)


@override_settings(MAPBOX_ACCESS_TOKEN="")
@pytest.mark.parametrize("code", ["NoRoute", "NoSegment"])
def test_snap_origin_after_osrm_failure(code: str) -> None:
    nearest = [
        {"location": p}
        for p in ([-105, 40], [-104.99, 40], [-104.9900001, 40], [-104.98, 40])
    ]
    reverse = route(40)
    reverse["legs"][0]["steps"][0]["maneuver"] = {"modifier": "uturn"}
    replies = [
        response({"code": code}, 400),
        response({"code": "Ok", "waypoints": nearest}),
        response({"routes": [reverse]}),
        response({"routes": [route(40)]}),
        response({"routes": [route(42), route(39)]}),
    ]
    with patch.object(httpx.Client, "get", side_effect=replies) as get:
        routes = directions.get_routes(BODY["origin"], BODY["destination"])
    assert len(routes) == 3
    calls = get.call_args_list
    assert len(calls) == 5
    assert calls[0].kwargs["params"]["radiuses"] == "50000;50000"
    assert calls[4].kwargs["params"]["radiuses"] == "50000;unlimited;50000"
    assert calls[1].args[0].endswith("/nearest/v1/driving/-105.000000,40.000000")
    assert calls[1].kwargs["params"] == {"number": 5}
    assert calls[2].args[0].endswith("-104.990000,40.000000;-96.000000,41.000000")
    assert calls[3].args[0].endswith("-104.980000,40.000000;-96.000000,41.000000")
    assert "/driving/-104.980000,40.000000;" in calls[4].args[0]
    assert calls[4].args[0].count(";") == 2


@override_settings(MAPBOX_ACCESS_TOKEN="")
@pytest.mark.parametrize("index", [0, -1])
def test_retry_only_the_endpoint_with_a_uturn(index: int) -> None:
    rejected = route(40)
    point = rejected["geometry"]["coordinates"][index]
    rejected["legs"][0]["steps"][0]["maneuver"] = {
        "modifier": "uturn",
        "location": [point[0] + 0.001, point[1]],
    }
    replies = [
        response({"code": "Ok", "routes": [rejected]}),
        response(
            {
                "waypoints": [
                    {"location": [-9.497727, 38.78069]},
                    {"location": [point[0] + 0.002, point[1]]},
                ]
            }
        ),
        fake_get("", {}),
    ]
    with patch.object(httpx.Client, "get", side_effect=replies) as get:
        routes = directions.get_routes(BODY["origin"], BODY["destination"])
    assert len(routes) == 3
    assert (
        get.call_args_list[1]
        .args[0]
        .endswith(f"/nearest/v1/driving/{point[0]:.6f},{point[1]:.6f}")
    )
    assert f"{point[0] + 0.002:.6f},{point[1]:.6f}" in get.call_args.args[0]


@override_settings(MAPBOX_ACCESS_TOKEN="")
@pytest.mark.parametrize("valid", [False, True])
def test_no_snap_for_interior_turn_or_valid_alternative(valid: bool) -> None:
    rejected = route(40)
    rejected["legs"][0]["steps"][0]["maneuver"] = {
        "modifier": "uturn",
        "location": [-105, 40] if valid else [-100, 40],
    }
    primary = [rejected, route(42)] if valid else [rejected]
    with patch.object(
        httpx.Client,
        "get",
        side_effect=[response({"routes": primary}), fake_get("", {})],
    ) as get:
        routes = directions.get_routes(BODY["origin"], BODY["destination"])
    assert len(routes) == 3
    assert get.call_args.args[0].count(";") == 2


@override_settings(MAPBOX_ACCESS_TOKEN="")
@pytest.mark.parametrize("connected", [True, False])
def test_snap_destination_and_bound_disconnected_retries(
    client: Client, connected: bool
) -> None:
    def fetch(url: str, params: dict) -> httpx.Response:
        if "/nearest/" in url:
            lon, lat = (-105, 40) if "-105." in url else (-96, 41)
            return response(
                {"waypoints": [{"location": [lon, lat + i / 100]} for i in range(1, 6)]}
            )
        if connected and url.endswith(";-96.000000,41.010000"):
            return fake_get(url, params)
        return response({"code": "NoRoute"}, 400)

    with patch.object(httpx.Client, "get", side_effect=fetch) as get:
        r = client.post(
            URL, {**BODY, "scenario": "storm_demo"}, content_type="application/json"
        )
    assert r.status_code == (200 if connected else 422)
    assert get.call_count == (6 if connected else 7)


@override_settings(MAPBOX_ACCESS_TOKEN="")
@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadTimeout("timeout"),
        httpx.ConnectError("DNS"),
        response({}, 503),
        response({}, 429),
    ],
)
def test_upstream_errors(client: Client, failure: Exception | httpx.Response) -> None:
    with patch.object(httpx.Client, "get", side_effect=[failure]):
        r = client.post(URL, BODY, content_type="application/json")
    assert r.status_code == 503
    assert r.json()["detail"].startswith("Unable to connect to the routing provider")


@override_settings(MAPBOX_ACCESS_TOKEN="")
@pytest.mark.parametrize("count", [1, 2])
@pytest.mark.parametrize("scenario", ["live", "storm_demo"])
def test_bottleneck(client: Client, count: int, scenario: str) -> None:
    def fetch(url: str, params: dict) -> httpx.Response:
        assert "/nearest/" not in url
        if "open-meteo" in url:
            return fake_get(url, params)
        if url.count(";") == 2:
            return response({"code": "NoSegment"}, 400)
        return response({"code": "Ok", "routes": [route(40), route(42)][:count]})

    with patch.object(httpx.Client, "get", side_effect=fetch):
        r = client.post(
            URL, {**BODY, "scenario": scenario}, content_type="application/json"
        )
    assert r.status_code == 200
    data = r.json()
    assert len(data["routes"]) == count
    assert data["meta"]["route_notice"].startswith(
        f"Only {count} distinct driving route"
    )
    assert data["recommended_route_id"] == data["routes"][0]["id"]
    assert data["heatmap"]["hours"] == list(range(48))
    assert data["heatmap"]["points"]
    assert all(
        route["checkpoints"] and "avg_risk" in route["summary"]
        for route in data["routes"]
    )
    if count == 1:
        assert "Route 1 is the only route." in data["recommendation_reason"]


@override_settings(MAPBOX_ACCESS_TOKEN="")
@pytest.mark.parametrize("latitude,expected", [(40.02, 1), (40.4, 2)])
def test_overlap_second_pass(latitude: float, expected: int) -> None:
    first = route(40)
    first["geometry"]["coordinates"] = [[-105 + i, 40] for i in range(12)]
    other = route(40)
    other["geometry"]["coordinates"] = first["geometry"]["coordinates"].copy()
    other["geometry"]["coordinates"][2:4] = [[-103, latitude], [-102, latitude]]
    with patch.object(directions, "_request", return_value=[first, other]) as request:
        routes = directions.get_routes(BODY["origin"], BODY["destination"])
    assert len(routes) == expected
    assert request.call_count > 3


@override_settings(NOMINATIM_SEARCH_URL="https://example.org/search")
@pytest.mark.parametrize("fallback", [True, False])
def test_geocode(client: Client, fallback: bool) -> None:
    photon = {
        "features": [
            {"properties": {"name": "Denver"}, "geometry": {"coordinates": [-105, 40]}}
        ]
    }
    replies = (
        [
            httpx.ReadTimeout("timeout"),
            response([{"display_name": "Denver", "lat": "40", "lon": "-105"}]),
        ]
        if fallback
        else [response(photon)]
    )
    with patch.object(httpx.Client, "get", side_effect=replies) as get:
        assert client.get("/api/geocode/?q=").status_code == 400
        for _ in range(2):
            assert client.get("/api/geocode/?q=Denver").json() == [
                {"label": "Denver", "lat": 40, "lng": -105}
            ]
        assert get.call_count == len(replies)
        assert get.call_args_list[0].kwargs["params"]["limit"] == 5


def test_weather_batch_units_cache_and_clamp() -> None:
    points = [{"lat": i + 0.001, "lng": 30.0} for i in range(51)]
    with patch.object(httpx.Client, "get", side_effect=fake_get) as get:
        series = weather.forecasts(points)
        assert get.call_count == 2 and len(series) == 51
        assert weather.forecasts([{"lat": 0.002, "lng": 30.0}]) == series[:1]
        assert get.call_count == 2
    first = weather.at_time(series[0], START + timedelta(minutes=29))
    assert first["wind_mph"] == pytest.approx(6.21371)
    assert first["rain_in_hr"] == pytest.approx(1.3)
    assert first["snow_in_hr"] == pytest.approx(1)
    assert weather.at_time(series[0], START + timedelta(minutes=31))[
        "wind_mph"
    ] == pytest.approx(12.42742)
    assert weather.at_time(series[0], START + timedelta(days=9))["forecast_clamped"]


def test_weather_retries_and_bad_units() -> None:
    data = forecast()
    data["hourly_units"]["wind_speed_10m"] = "m/s"
    with (
        patch("routing.services.providers.time.sleep"),
        patch.object(
            httpx.Client, "get", side_effect=[response({}, 503), response(data)]
        ),
    ):
        series = weather.forecasts([{"lat": 1, "lng": 2}])
        assert series[0][1][0][0] == pytest.approx(22.3694)
    data["hourly_units"]["rain"] = "unknown"
    with (
        patch.object(httpx.Client, "get", return_value=response(data)),
        pytest.raises(ProviderError),
    ):
        weather.forecasts([{"lat": 2, "lng": 2}])
