"""天气接口：WMO 映射、城市/经纬度/IP 定位、统一响应与错误码（mock 掉网络）。"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import weather_api


def _forecast() -> dict[str, Any]:
    return {
        "current": {
            "temperature_2m": 12.3,
            "weather_code": 61,
            "is_day": 1,
            "cloud_cover": 90,
            "precipitation": 1.2,
        }
    }


def test_weather_condition_mapping() -> None:
    assert weather_api.weather_condition(0) == ("clear", "晴")
    assert weather_api.weather_condition(3) == ("overcast", "阴")
    assert weather_api.weather_condition(51)[0] == "drizzle"
    assert weather_api.weather_condition(65)[0] == "rain"
    assert weather_api.weather_condition(75)[0] == "snow"
    assert weather_api.weather_condition(95)[0] == "thunder"
    assert weather_api.weather_condition(12345) == ("unknown", "天气未知")


def test_city_geocoding_then_forecast(monkeypatch: Any) -> None:
    calls: list[tuple[str, Any]] = []

    def fake_get_json(url: str, params: Any = None) -> Any:
        calls.append((url, params))
        if url == weather_api.GEOCODING_URL:
            return {
                "results": [
                    {
                        "name": "上海",
                        "admin1": "上海市",
                        "country": "中国",
                        "latitude": 31.22,
                        "longitude": 121.46,
                    }
                ]
            }
        if url == weather_api.FORECAST_URL:
            return _forecast()
        raise AssertionError(url)

    monkeypatch.setattr(weather_api, "_get_json", fake_get_json)
    result = weather_api.fetch_weather(city="上海")
    assert result["city"] == "上海"
    assert result["region"] == "上海市"
    assert result["locationSource"] == "city"
    assert result["temperatureC"] == 12.3
    assert result["condition"] == "rain" and result["label"] == "小雨"
    assert result["isDay"] is True
    assert result["source"] == "open-meteo"
    assert result["fetchedAt"].endswith("+00:00")
    assert calls[0][0] == weather_api.GEOCODING_URL
    assert calls[1][0] == weather_api.FORECAST_URL
    assert calls[1][1]["current"].startswith("temperature_2m,weather_code")


def test_ip_location_localizes_city_name(monkeypatch: Any) -> None:
    def fake_get_json(url: str, params: Any = None) -> Any:
        if url == weather_api.IP_LOCATION_URL:
            return {
                "success": True,
                "city": "Wuhan",
                "region": "Hubei Sheng",
                "country": "China",
                "latitude": 30.58,
                "longitude": 114.26,
            }
        if url == weather_api.GEOCODING_URL:
            assert params["name"] == "Wuhan"
            return {
                "results": [
                    {
                        "name": "武汉",
                        "admin1": "湖北",
                        "country": "中国",
                        "latitude": 30.58333,
                        "longitude": 114.26667,
                    }
                ]
            }
        if url == weather_api.FORECAST_URL:
            return _forecast()
        raise AssertionError(url)

    monkeypatch.setattr(weather_api, "_get_json", fake_get_json)
    result = weather_api.fetch_weather()
    assert result["city"] == "武汉"
    assert result["locationSource"] == "ip"
    assert result["latitude"] == 30.58333


def test_weather_route_returns_unified_payload(monkeypatch: Any) -> None:
    def fake_get_json(url: str, params: Any = None) -> Any:
        if url == weather_api.GEOCODING_URL:
            return {
                "results": [
                    {
                        "name": "上海",
                        "admin1": "上海市",
                        "country": "中国",
                        "latitude": 31.22,
                        "longitude": 121.46,
                    }
                ]
            }
        if url == weather_api.FORECAST_URL:
            return _forecast()
        raise AssertionError(url)

    monkeypatch.setattr(weather_api, "_get_json", fake_get_json)
    app = FastAPI()
    weather_api.register_weather_routes(app)
    with TestClient(app) as client:
        response = client.get("/weather", params={"city": "上海"})
    assert response.status_code == 200
    body = response.json()
    assert body["city"] == "上海"
    assert body["condition"] == "rain"
    assert body["temperatureC"] == 12.3


def test_weather_route_unknown_city_is_404(monkeypatch: Any) -> None:
    monkeypatch.setattr(weather_api, "_get_json", lambda url, params=None: {"results": []})
    app = FastAPI()
    weather_api.register_weather_routes(app)
    with TestClient(app) as client:
        response = client.get("/weather", params={"city": "不存在的城市"})
    assert response.status_code == 404
    assert response.json()["code"] == "location_not_found"


def test_weather_route_network_error_is_502(monkeypatch: Any) -> None:
    def fail(url: str, params: Any = None) -> Any:
        raise RuntimeError("network down")

    monkeypatch.setattr(weather_api, "_get_json", fail)
    app = FastAPI()
    weather_api.register_weather_routes(app)
    with TestClient(app) as client:
        response = client.get("/weather")
    assert response.status_code == 502
    assert response.json()["code"] == "weather_unavailable"
