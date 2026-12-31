"""Small, bounded Open-Meteo route-corridor weather client.

Open-Meteo values are model-based estimates/forecasts, not local rain gauges or
official warnings. Only route geometry explicitly submitted by the user is
sampled; coordinates are not persisted in this module.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timedelta, timezone
import math
import threading
import time
from typing import Any

import requests
from shapely.geometry import Point

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_ATTRIBUTION = "Weather data by Open-Meteo.com (CC BY 4.0)"
MAX_ROUTE_SAMPLES = 12
CACHE_TTL_SECONDS = 600
CACHE_MAX_ENTRIES = 96
_cache: OrderedDict[tuple[tuple[float, float], ...], tuple[float, dict[str, Any]]] = OrderedDict()
_cache_lock = threading.Lock()


def _haversine(a: tuple[float, float], b: tuple[float, float]) -> float:
    lon1, lat1 = map(math.radians, a)
    lon2, lat2 = map(math.radians, b)
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 6_371_008.8 * 2 * math.asin(min(1.0, math.sqrt(h)))


def _interpolate_line(coords: list[tuple[float, float]], distance: float, lengths: list[float]) -> tuple[float, float]:
    left = max(0.0, distance)
    for index, length in enumerate(lengths):
        if left <= length or index == len(lengths) - 1:
            fraction = min(1.0, left / length) if length > 0 else 0.0
            lon1, lat1 = coords[index]
            lon2, lat2 = coords[index + 1]
            return lon1 + (lon2 - lon1) * fraction, lat1 + (lat2 - lat1) * fraction
        left -= length
    return coords[-1]


def sample_route_geometry(geometry: dict[str, Any], maximum: int = MAX_ROUTE_SAMPLES) -> list[tuple[float, float]]:
    """Sample evenly over each connected route line, including both ends."""
    if maximum < 2:
        raise ValueError("At least two weather sample points are required.")
    kind = geometry.get("type")
    raw_lines = [geometry.get("coordinates")] if kind == "LineString" else geometry.get("coordinates", []) if kind == "MultiLineString" else []
    if sum(len(line) for line in raw_lines if isinstance(line, list)) > 25_000:
        raise ValueError("Route geometry has too many coordinates for a weather request.")
    lines: list[list[tuple[float, float]]] = []
    for raw in raw_lines:
        if not isinstance(raw, list) or len(raw) < 2:
            continue
        coords = []
        for value in raw:
            if not isinstance(value, (list, tuple)) or len(value) < 2:
                continue
            lon, lat = float(value[0]), float(value[1])
            if not math.isfinite(lon) or not math.isfinite(lat) or not (-180 <= lon <= 180 and -90 <= lat <= 90):
                raise ValueError("Route geometry has invalid coordinates.")
            coords.append((lon, lat))
        if len(coords) >= 2:
            lines.append(coords)
    if not lines:
        raise ValueError("A LineString route geometry is required.")

    lengths_by_line = [[_haversine(a, b) for a, b in zip(coords, coords[1:])] for coords in lines]
    totals = [sum(lengths) for lengths in lengths_by_line]
    total = sum(totals)
    if not math.isfinite(total) or total <= 0 or total > 1_200_000:
        raise ValueError("Route geometry must be between 0 and 1,200 km.")
    count = min(maximum, max(3, math.ceil(total / 10_000) + 1))
    targets = [total * i / (count - 1) for i in range(count)]
    samples: list[tuple[float, float]] = []
    for target in targets:
        remaining = target
        for line_index, line_total in enumerate(totals):
            if remaining <= line_total or line_index == len(totals) - 1:
                samples.append(_interpolate_line(lines[line_index], min(remaining, line_total), lengths_by_line[line_index]))
                break
            remaining -= line_total
    return samples


def _wmo_description(code: int | None) -> str:
    if code is None:
        return "Weather condition unavailable"
    if code == 0:
        return "Clear"
    if code in (1, 2, 3):
        return "Mainly clear to overcast"
    if code in (45, 48):
        return "Fog"
    if code in (51, 53, 55, 56, 57):
        return "Drizzle"
    if code in (61, 63, 65, 66, 67, 80, 81, 82):
        return "Rain or rain showers"
    if code in (71, 73, 75, 77, 85, 86):
        return "Snow or snow showers"
    if code in (95, 96, 99):
        return "Thunderstorm"
    return f"Weather code {code}"


def _hourly_summary(payload: dict[str, Any], now: datetime) -> dict[str, Any]:
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    precipitation = hourly.get("precipitation") or []
    visibility = hourly.get("visibility") or []
    rain = hourly.get("rain") or []
    parsed: list[tuple[datetime, float | None, float | None, float | None]] = []
    for index, stamp in enumerate(times):
        try:
            at = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            at = at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at.astimezone(timezone.utc)
        except (ValueError, TypeError):
            continue
        def numeric(items: list[Any]) -> float | None:
            if index >= len(items) or items[index] is None:
                return None
            try:
                result = float(items[index])
                return result if math.isfinite(result) else None
            except (ValueError, TypeError):
                return None
        parsed.append((at, numeric(precipitation), numeric(rain), numeric(visibility)))

    def period(start: datetime, end: datetime) -> tuple[float | None, float | None, float | None]:
        rows = [row for row in parsed if start <= row[0] < end]
        values = [row[1] for row in rows if row[1] is not None]
        rain_values = [row[2] for row in rows if row[2] is not None]
        visibility_values = [row[3] for row in rows if row[3] is not None]
        return (sum(values) if values else None, max(rain_values) if rain_values else None,
                min(visibility_values) if visibility_values else None)

    p24, p24_intensity, v24 = period(now - timedelta(hours=24), now)
    p72, _, _ = period(now - timedelta(hours=72), now)
    forecast24, forecast_intensity, fv24 = period(now, now + timedelta(hours=24))
    return {
        "previous_24h_precipitation_mm": p24,
        "previous_24h_peak_hourly_rain_mm": p24_intensity,
        "previous_72h_precipitation_mm": p72,
        "next_24h_forecast_precipitation_mm": forecast24,
        "next_24h_peak_hourly_rain_mm": forecast_intensity,
        "minimum_visibility_previous_24h_m": v24,
        "minimum_visibility_next_24h_m": fv24,
        "hourly_coverage_count": len(parsed),
    }


def _single_point_summary(payload: dict[str, Any], now: datetime) -> dict[str, Any]:
    current = payload.get("current") or {}
    try:
        code = int(current.get("weather_code")) if current.get("weather_code") is not None else None
    except (ValueError, TypeError):
        code = None
    current_visibility = None
    visibility_time = None
    try:
        current_at = datetime.fromisoformat(str(current.get("time", "")).replace("Z", "+00:00"))
        current_at = current_at.replace(tzinfo=timezone.utc) if current_at.tzinfo is None else current_at.astimezone(timezone.utc)
        minute_data = payload.get("minutely_15") or {}
        for stamp, value in zip(minute_data.get("time") or [], minute_data.get("visibility") or []):
            sample_at = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            sample_at = sample_at.replace(tzinfo=timezone.utc) if sample_at.tzinfo is None else sample_at.astimezone(timezone.utc)
            if sample_at <= current_at and value is not None:
                number = float(value)
                if math.isfinite(number):
                    current_visibility, visibility_time = number, sample_at.isoformat().replace("+00:00", "Z")
    except (ValueError, TypeError):
        current_visibility, visibility_time = None, None
    result = {
        "current_time": current.get("time"),
        "temperature_c": current.get("temperature_2m"),
        "current_precipitation_last_15min_mm": current.get("precipitation"),
        "current_rain_last_15min_mm": current.get("rain"),
        "visibility_m": current_visibility,
        "visibility_time": visibility_time,
        "wind_speed_kmh": current.get("wind_speed_10m"),
        "weather_code": code,
        "condition": _wmo_description(code),
    }
    result.update(_hourly_summary(payload, now))
    return result


def _fetch(points: list[tuple[float, float]], now: datetime) -> dict[str, Any]:
    key = tuple((round(lon, 2), round(lat, 2)) for lon, lat in points)
    stamp = time.monotonic()
    with _cache_lock:
        found = _cache.get(key)
        if found and stamp - found[0] < CACHE_TTL_SECONDS:
            _cache.move_to_end(key)
            result = dict(found[1])
            result["cache_hit"] = True
            result["stale_after_minutes"] = CACHE_TTL_SECONDS / 60
            return result
        if found:
            del _cache[key]

    params = {
        "latitude": ",".join(f"{lat:.4f}" for _, lat in points),
        "longitude": ",".join(f"{lon:.4f}" for lon, _ in points),
        "current": "temperature_2m,precipitation,rain,weather_code,wind_speed_10m",
        "minutely_15": "visibility",
        "hourly": "precipitation,rain,visibility,weather_code",
        "past_days": 3,
        "forecast_days": 2,
        "past_minutely_15": 8,
        "forecast_minutely_15": 4,
        "timezone": "UTC",
    }
    response = requests.get(OPEN_METEO_URL, params=params, timeout=(3.05, 12))
    response.raise_for_status()
    payload = response.json()
    rows = payload if isinstance(payload, list) else [payload]
    if len(rows) != len(points) or not rows:
        raise RuntimeError("Weather provider returned an incomplete route sample response.")
    samples = []
    for point, row in zip(points, rows):
        item = {"latitude": point[1], "longitude": point[0]}
        item.update(_single_point_summary(row, now))
        samples.append(item)

    def average(key_name: str) -> float | None:
        vals = [float(item[key_name]) for item in samples if isinstance(item.get(key_name), (int, float)) and math.isfinite(float(item[key_name]))]
        return sum(vals) / len(vals) if vals else None
    def maximum(key_name: str) -> float | None:
        vals = [float(item[key_name]) for item in samples if isinstance(item.get(key_name), (int, float)) and math.isfinite(float(item[key_name]))]
        return max(vals) if vals else None
    def minimum(key_name: str) -> float | None:
        vals = [float(item[key_name]) for item in samples if isinstance(item.get(key_name), (int, float)) and math.isfinite(float(item[key_name]))]
        return min(vals) if vals else None
    times = [item["current_time"] for item in samples if item.get("current_time")]
    result = {
        "available": bool(samples),
        "provider": "Open-Meteo forecast API; model-based estimates and forecasts, not station observations",
        "attribution": OPEN_METEO_ATTRIBUTION,
        "fetched_at_utc": now.isoformat().replace("+00:00", "Z"),
        "provider_time_utc": max(times) if times else None,
        "cache_hit": False,
        "stale_after_minutes": CACHE_TTL_SECONDS / 60,
        "sample_count": len(samples),
        "sample_spacing_km_approx": round((sum(_haversine(a, b) for a, b in zip(points, points[1:])) / max(1, len(points) - 1)) / 1000, 1),
        "current_temperature_c_mean": average("temperature_c"),
        "current_precipitation_last_15min_mm_mean": average("current_precipitation_last_15min_mm"),
        "current_rain_last_15min_mm_max": maximum("current_rain_last_15min_mm"),
        "current_modelled_visibility_m_min": minimum("visibility_m"),
        "minimum_visibility_previous_24h_m": minimum("minimum_visibility_previous_24h_m"),
        "minimum_visibility_next_24h_m": minimum("minimum_visibility_next_24h_m"),
        "previous_24h_precipitation_mm_mean": average("previous_24h_precipitation_mm"),
        "previous_24h_precipitation_mm_max": maximum("previous_24h_precipitation_mm"),
        "previous_24h_peak_hourly_rain_mm_max": maximum("previous_24h_peak_hourly_rain_mm"),
        "previous_72h_precipitation_mm_mean": average("previous_72h_precipitation_mm"),
        "previous_72h_precipitation_mm_max": maximum("previous_72h_precipitation_mm"),
        "next_24h_forecast_precipitation_mm_mean": average("next_24h_forecast_precipitation_mm"),
        "next_24h_forecast_precipitation_mm_max": maximum("next_24h_forecast_precipitation_mm"),
        "next_24h_peak_hourly_rain_mm_max": maximum("next_24h_peak_hourly_rain_mm"),
        "weather_conditions": sorted({item["condition"] for item in samples if item.get("condition")}),
        "samples": samples,
        "limitations": [
            "Route weather is sampled at a maximum of 12 evenly spaced corridor points; local convective variation between points may be missed.",
            "Values are model-based estimates/forecasts, not on-road rain-gauge observations or official warnings.",
            "Open-Meteo does not provide the official IMD district warning feed in this endpoint.",
            "This information is not used as a landslide alert or a verified road-closure report.",
        ],
    }
    with _cache_lock:
        _cache[key] = (stamp, result)
        _cache.move_to_end(key)
        while len(_cache) > CACHE_MAX_ENTRIES:
            _cache.popitem(last=False)
    return result


def fetch_route_weather(geometry: dict[str, Any], *, state_geometry=None, now: datetime | None = None) -> dict[str, Any]:
    points = sample_route_geometry(geometry)
    if state_geometry is not None and any(not state_geometry.covers(Point(lon, lat)) for lon, lat in points):
        raise ValueError("All route weather samples must be inside the state boundary.")
    return _fetch(points, now or datetime.now(timezone.utc))


def fetch_routes_weather(routes: list[dict[str, Any]], *, state_geometry=None, now: datetime | None = None) -> dict[str, Any]:
    """Compare weather along at most three already-calculated route geometries."""
    if not 1 <= len(routes) <= 3:
        raise ValueError("Provide between one and three calculated route options.")
    checked = []
    for route in routes:
        route_id = str(route.get("id", ""))[:40]
        if not route_id:
            raise ValueError("Each route option must have an ID.")
        checked.append({
            "route_id": route_id,
            "route_label": str(route.get("label", route_id))[:100],
            "weather": fetch_route_weather(route.get("geometry") or {}, state_geometry=state_geometry, now=now),
        })
    comparable = [row for row in checked if row["weather"].get("next_24h_forecast_precipitation_mm_mean") is not None]
    if len(comparable) < 2:
        comparison = {"available": False, "message": "Weather comparison needs forecast data for at least two calculated routes."}
    else:
        ordered = sorted(comparable, key=lambda row: float(row["weather"]["next_24h_forecast_precipitation_mm_mean"]))
        comparison = {
            "available": True,
            "lowest_forecast_precipitation_route_id": ordered[0]["route_id"],
            "lowest_forecast_precipitation_mm_mean": ordered[0]["weather"]["next_24h_forecast_precipitation_mm_mean"],
            "highest_forecast_precipitation_route_id": ordered[-1]["route_id"],
            "highest_forecast_precipitation_mm_mean": ordered[-1]["weather"]["next_24h_forecast_precipitation_mm_mean"],
            "note": "Comparison is limited to the route geometries already calculated; no weather-weighted graph search or safety recommendation is performed.",
        }
    return {
        "available": bool(checked),
        "provider": "Open-Meteo forecast API; model-based estimates and forecasts, not station observations",
        "attribution": OPEN_METEO_ATTRIBUTION,
        "routes": checked,
        "comparison": comparison,
        "operational_hazards": {"official_landslide_alert_feed": "unavailable_not_integrated", "verified_road_closures": "unavailable_not_integrated"},
    }
