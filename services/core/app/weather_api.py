"""天气同步 API：Open-Meteo 当前天气（无需 key），无城市时用 IP 粗定位。

前端只调本机 /weather；后端去请求外部 API 并整理成统一结构。只发送城市/坐标，
不携带聊天内容或密钥。Open-Meteo 数据许可：CC BY 4.0（界面标注来源链接）。
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import httpx2
from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
IP_LOCATION_URL = "https://ipwho.is/"

#: WMO weather code → (condition, 中文标签)。condition 给前端做雨/雪/云等视觉反馈。
_WMO_CODES: dict[int, tuple[str, str]] = {
    0: ("clear", "晴"),
    1: ("clear", "晴间少云"),
    2: ("partly_cloudy", "多云"),
    3: ("overcast", "阴"),
    45: ("fog", "雾"),
    48: ("fog", "雾凇"),
    51: ("drizzle", "毛毛雨"),
    53: ("drizzle", "毛毛雨"),
    55: ("drizzle", "浓毛毛雨"),
    56: ("drizzle", "冻毛毛雨"),
    57: ("drizzle", "冻毛毛雨"),
    61: ("rain", "小雨"),
    63: ("rain", "中雨"),
    65: ("rain", "大雨"),
    66: ("rain", "冻雨"),
    67: ("rain", "冻雨"),
    71: ("snow", "小雪"),
    73: ("snow", "中雪"),
    75: ("snow", "大雪"),
    77: ("snow", "雪粒"),
    80: ("rain", "阵雨"),
    81: ("rain", "阵雨"),
    82: ("rain", "强阵雨"),
    85: ("snow", "阵雪"),
    86: ("snow", "阵雪"),
    95: ("thunder", "雷暴"),
    96: ("thunder", "雷暴伴冰雹"),
    99: ("thunder", "强雷暴伴冰雹"),
}


class WeatherLookupError(ValueError):
    """城市/位置找不到，或天气服务返回不可用数据。"""


def weather_condition(code: int) -> tuple[str, str]:
    return _WMO_CODES.get(code, ("unknown", "天气未知"))


def _get_json(url: str, params: dict[str, Any] | None = None) -> Any:
    """独立的 HTTP 入口（单测可 monkeypatch）。"""
    client = httpx2.Client(timeout=15.0)
    try:
        response = client.get(url, params=params)
        response.raise_for_status()
        return response.json()
    finally:
        client.close()


def _geocode(city: str) -> dict[str, Any]:
    data = _get_json(GEOCODING_URL, {"name": city, "count": 1, "language": "zh", "format": "json"})
    results = data.get("results") if isinstance(data, dict) else None
    if not results:
        raise WeatherLookupError("找不到这个城市，换一个名字试试")
    first = results[0]
    return {
        "city": str(first.get("name") or city),
        "region": str(first.get("admin1") or ""),
        "country": str(first.get("country") or ""),
        "latitude": float(first["latitude"]),
        "longitude": float(first["longitude"]),
        "locationSource": "city",
    }


def _locate_by_ip() -> dict[str, Any]:
    data = _get_json(IP_LOCATION_URL)
    if not isinstance(data, dict) or data.get("success") is False:
        raise WeatherLookupError("自动定位失败，请在设置里填写城市")
    latitude = data.get("latitude")
    longitude = data.get("longitude")
    if not isinstance(latitude, (int, float)) or not isinstance(longitude, (int, float)):
        raise WeatherLookupError("自动定位失败，请在设置里填写城市")
    raw_city = str(data.get("city") or data.get("region") or "当前位置")
    # ipwho.is 的城市名常是英文（Wuhan）；用中文 geocoding 尽量本地化成「武汉」并拿到更准坐标。
    try:
        localized = _geocode(raw_city)
        localized["locationSource"] = "ip"
        return localized
    except (WeatherLookupError, httpx2.HTTPError, KeyError, TypeError, ValueError):
        return {
            "city": raw_city,
            "region": str(data.get("region") or ""),
            "country": str(data.get("country") or ""),
            "latitude": float(latitude),
            "longitude": float(longitude),
            "locationSource": "ip",
        }


def _fetch_current(latitude: float, longitude: float) -> dict[str, Any]:
    data = _get_json(
        FORECAST_URL,
        {
            "latitude": latitude,
            "longitude": longitude,
            "current": "temperature_2m,weather_code,is_day,cloud_cover,precipitation",
            "timezone": "auto",
        },
    )
    current = data.get("current") if isinstance(data, dict) else None
    if not isinstance(current, dict):
        raise WeatherLookupError("天气服务返回格式不正确")
    code = int(current.get("weather_code", -1))
    condition, label = weather_condition(code)
    return {
        "temperatureC": current.get("temperature_2m"),
        "weatherCode": code,
        "condition": condition,
        "label": label,
        "isDay": bool(current.get("is_day", 0)),
        "cloudCover": current.get("cloud_cover"),
        "precipitation": current.get("precipitation"),
    }


def fetch_weather(
    *,
    city: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
) -> dict[str, Any]:
    """查当前天气：经纬度优先；否则城市 geocoding；两者皆无则 IP 粗定位。"""
    if latitude is not None or longitude is not None:
        if latitude is None or longitude is None:
            raise WeatherLookupError("经纬度需要同时提供")
        place: dict[str, Any] = {
            "city": city or "当前位置",
            "region": "",
            "country": "",
            "latitude": float(latitude),
            "longitude": float(longitude),
            "locationSource": "coords",
        }
    elif city is not None and city.strip():
        place = _geocode(city.strip())
    else:
        place = _locate_by_ip()

    observation = _fetch_current(place["latitude"], place["longitude"])
    return {
        **place,
        **observation,
        "fetchedAt": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": "open-meteo",
    }


def register_weather_routes(app: FastAPI) -> None:
    @app.get("/weather")
    def weather(
        city: str | None = Query(default=None, min_length=1, max_length=64),
        latitude: float | None = Query(default=None, ge=-90, le=90),
        longitude: float | None = Query(default=None, ge=-180, le=180),
    ) -> Any:
        try:
            return fetch_weather(city=city, latitude=latitude, longitude=longitude)
        except WeatherLookupError as exc:
            return JSONResponse(
                status_code=404, content={"code": "location_not_found", "message": str(exc)}
            )
        except Exception:
            logger.exception("天气查询失败")
            return JSONResponse(
                status_code=502,
                content={"code": "weather_unavailable", "message": "天气服务暂时不可用"},
            )
