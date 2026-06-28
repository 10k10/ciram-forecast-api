"""
Async HTTP client for EPAGRI/CIRAM data sources.

Fetches and caches:
  - Municipality list (JSON, 24h TTL)
  - Daily 5-day forecast (JSON, 1h TTL)
  - Hourly meteogram SVG (1h TTL)

SVG run-time discovery mirrors the widget's JS logic:
  try today 12Z → today 00Z → yesterday 12Z → … (up to 10 attempts = 5 days back)
"""

import re
from datetime import datetime, timezone
from typing import Optional

import httpx
from cachetools import TTLCache

from .svg_parser import HourlyPoint, parse as parse_svg

_BASE = "https://ciram.epagri.sc.gov.br"
_API = f"{_BASE}/api/prevmuni-server/resources/listaJson"
_SVG_BASE = f"{_BASE}/meteogramas/figs"

_CITY_CACHE: TTLCache = TTLCache(maxsize=1, ttl=86400)
_DAILY_CACHE: TTLCache = TTLCache(maxsize=500, ttl=3600)
_SVG_CACHE: TTLCache = TTLCache(maxsize=1000, ttl=3600)


async def _get(client: httpx.AsyncClient, url: str) -> httpx.Response:
    r = await client.get(url, timeout=15)
    r.raise_for_status()
    return r


# ── City list ──────────────────────────────────────────────────────────────────

async def fetch_cities(client: httpx.AsyncClient) -> list[dict]:
    if "cities" in _CITY_CACHE:
        return _CITY_CACHE["cities"]
    r = await _get(client, f"{_API}/muni")
    data = r.json()
    cities = [{"id": str(c["cdCidade"]), "name": c["nmCidade"]} for c in data]
    cities.sort(key=lambda c: c["name"])
    _CITY_CACHE["cities"] = cities
    return cities


async def city_name(client: httpx.AsyncClient, city_id: str) -> str:
    cities = await fetch_cities(client)
    for c in cities:
        if c["id"] == city_id:
            return c["name"]
    return city_id


# ── Daily forecast ─────────────────────────────────────────────────────────────

def _parse_int(s: Optional[str]) -> Optional[int]:
    if not s:
        return None
    m = re.search(r"-?\d+", s)
    return int(m.group()) if m else None


def _parse_float(s: Optional[str]) -> Optional[float]:
    if not s:
        return None
    m = re.search(r"[\d.]+", s)
    return float(m.group()) if m else None


def _parse_date(s: str) -> str:
    try:
        d, mo, y = s.split("/")
        return f"{y}-{mo}-{d}"
    except Exception:
        return s


async def fetch_daily(client: httpx.AsyncClient, city_id: str) -> list[dict]:
    key = f"daily:{city_id}"
    if key in _DAILY_CACHE:
        return _DAILY_CACHE[key]

    r = await _get(client, f"{_API}/prevMuniDia?cdCidade={city_id}")
    raw = r.json()

    days = []
    for item in raw:
        wind_dir = item.get("dirVento", "")
        parts = wind_dir.split("/") if wind_dir else []
        days.append({
            "date": _parse_date(item.get("dtPrevisao", "")),
            "condition": item.get("descCondicao", "").strip(),
            "icon_code": int(item.get("cdIcone", 0) or 0),
            "temp_min_c": _parse_int(item.get("tempMin")),
            "temp_max_c": _parse_int(item.get("tempMax")),
            "temp_current_c": _parse_int(item.get("tempAtual")),
            "precipitation_mm": _parse_float(item.get("mmChuva")),
            "wind_direction_from": parts[0] if parts else None,
            "wind_direction_to": parts[1] if len(parts) > 1 else None,
            "wind_max_kmh": _parse_int(item.get("velVentoMax")),
            "wind_avg_kmh": _parse_int(item.get("velVentoMed")),
        })

    _DAILY_CACHE[key] = days
    return days


# ── SVG meteogram ──────────────────────────────────────────────────────────────

def _candidate_runs(now: datetime) -> list[tuple[str, datetime]]:
    """
    Yield (folder_name, run_datetime) candidates, newest first.
    CIRAM publishes 00Z and 12Z runs.  We try up to 10 slots (5 days back).
    """
    base = now.replace(minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
    hour = base.hour
    # Snap to latest 12Z or 00Z that has passed
    if hour >= 12:
        start_h = 12
    else:
        start_h = 0
    candidates = []
    pivot = base.replace(hour=start_h)
    for _ in range(10):
        folder = pivot.strftime("%Y%m%d%H")
        candidates.append((folder, pivot))
        pivot = pivot.replace(hour=0) if pivot.hour == 12 else (
            pivot - __import__("datetime").timedelta(hours=12)
        )
    return candidates


async def fetch_hourly(
    client: httpx.AsyncClient,
    city_id: str,
    model: str = "wrf",
) -> tuple[list[HourlyPoint], datetime]:
    """
    Return (hourly_points, run_datetime).
    Tries candidate SVG URLs newest-first until one succeeds.
    Raises httpx.HTTPStatusError if none found.
    """
    now = datetime.now(timezone.utc)
    candidates = _candidate_runs(now)

    for folder, run_dt in candidates:
        url = f"{_SVG_BASE}/{model}/{folder}/{city_id}.svg"
        cache_key = url
        if cache_key in _SVG_CACHE:
            return _SVG_CACHE[cache_key], run_dt

        try:
            r = await _get(client, url)
            points = parse_svg(r.content, run_dt.replace(tzinfo=None))
            if points:
                _SVG_CACHE[cache_key] = points
                return points, run_dt
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                continue
            raise

    raise httpx.HTTPStatusError(
        f"No SVG found for city {city_id} model {model}",
        request=None,  # type: ignore[arg-type]
        response=None,  # type: ignore[arg-type]
    )
