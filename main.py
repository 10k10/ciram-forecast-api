"""
EPAGRI/CIRAM Forecast API

Exposes weather forecast data from EPAGRI/CIRAM (ciram.epagri.sc.gov.br)
as a clean JSON REST API. Supports all ~295 municipalities in Santa Catarina, Brazil.
"""

import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, HTTPException, Path, Query
from fastapi.middleware.cors import CORSMiddleware

from ciram import client as ciram
from ciram.models import (
    City,
    DailyForecast,
    DailyResponse,
    HourlyForecast,
    HourlyResponse,
)

_DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "wrf")
_http: httpx.AsyncClient


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _http
    _http = httpx.AsyncClient(
        headers={"User-Agent": "epagri-forecast/1.0"},
        follow_redirects=True,
    )
    yield
    await _http.aclose()


app = FastAPI(
    title="EPAGRI/CIRAM Forecast API",
    description=(
        "Unofficial REST API for weather forecasts published by EPAGRI/CIRAM "
        "(https://ciram.epagri.sc.gov.br) for municipalities in Santa Catarina, Brazil. "
        "Provides daily summaries (5 days) and hourly meteogram data (120 h) "
        "for GFS (28 km global) and WRF (3 km regional) models."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


# ── Endpoints ──────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {"status": "ok", "utc": datetime.now(timezone.utc).isoformat()}


@app.get("/cities", response_model=list[City])
async def list_cities():
    """List all ~295 Santa Catarina municipalities with their IBGE codes."""
    cities = await ciram.fetch_cities(_http)
    return [City(**c) for c in cities]


@app.get("/forecast/{city_id}/daily", response_model=DailyResponse)
async def daily_forecast(
    city_id: str = Path(..., description="IBGE municipality code (e.g. 4205407)"),
):
    """5-day daily forecast summary from the CIRAM JSON API."""
    try:
        days_raw = await ciram.fetch_daily(_http, city_id)
    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=e.response.status_code, detail=str(e))

    name = await ciram.city_name(_http, city_id)
    days = [DailyForecast(**d) for d in days_raw]
    return DailyResponse(
        city_id=city_id,
        city_name=name,
        updated_at=datetime.now(timezone.utc),
        daily=days,
    )


@app.get("/forecast/{city_id}/hourly", response_model=HourlyResponse)
async def hourly_forecast(
    city_id: str = Path(..., description="IBGE municipality code (e.g. 4205407)"),
    model: str = Query(
        default=_DEFAULT_MODEL,
        pattern="^(wrf|gfs)$",
        description="Forecast model: 'wrf' (3 km regional, default) or 'gfs' (28 km global)",
    ),
):
    """
    120-hour hourly forecast decoded from the CIRAM SVG meteogram.

    Includes: temperature, precipitation, wind speed (max + avg),
    atmospheric pressure, and cloud cover at 3 altitude bands.
    """
    try:
        points, run_dt = await ciram.fetch_hourly(_http, city_id, model)
    except httpx.HTTPStatusError as e:
        status = getattr(getattr(e, "response", None), "status_code", 502)
        raise HTTPException(status_code=status, detail=f"Could not fetch SVG for {city_id}/{model}")

    name = await ciram.city_name(_http, city_id)
    hourly = [
        HourlyForecast(
            datetime=pt.dt,
            temperature_c=pt.temperature_c,
            precipitation_mm=pt.precipitation_mm,
            wind_max_kmh=pt.wind_max_kmh,
            wind_avg_kmh=pt.wind_avg_kmh,
            pressure_hpa=pt.pressure_hpa,
            cloud_high_pct=pt.cloud_high_pct,
            cloud_mid_pct=pt.cloud_mid_pct,
            cloud_low_pct=pt.cloud_low_pct,
        )
        for pt in points
    ]
    return HourlyResponse(
        city_id=city_id,
        city_name=name,
        model=model,
        run_time=run_dt,
        updated_at=datetime.now(timezone.utc),
        hourly=hourly,
    )


@app.get("/forecast/{city_id}")
async def combined_forecast(
    city_id: str = Path(..., description="IBGE municipality code (e.g. 4205407)"),
    model: str = Query(default=_DEFAULT_MODEL, pattern="^(wrf|gfs)$"),
):
    """Combined daily + hourly forecast in a single response."""
    daily = await daily_forecast(city_id)
    hourly = await hourly_forecast(city_id, model)
    return {
        "city_id": city_id,
        "city_name": daily.city_name,
        "model": model,
        "run_time": hourly.run_time,
        "updated_at": hourly.updated_at,
        "daily": [d.model_dump() for d in daily.daily],
        "hourly": [h.model_dump() for h in hourly.hourly],
    }
