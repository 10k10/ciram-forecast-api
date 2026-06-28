from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class City(BaseModel):
    id: str
    name: str


class DailyForecast(BaseModel):
    date: str
    condition: str
    icon_code: int
    temp_min_c: Optional[int] = None
    temp_max_c: Optional[int] = None
    temp_current_c: Optional[int] = None
    precipitation_mm: Optional[float] = None
    wind_direction_from: Optional[str] = None
    wind_direction_to: Optional[str] = None
    wind_max_kmh: Optional[int] = None
    wind_avg_kmh: Optional[int] = None


class DailyResponse(BaseModel):
    city_id: str
    city_name: str
    updated_at: datetime
    daily: list[DailyForecast]


class HourlyForecast(BaseModel):
    datetime: datetime
    temperature_c: Optional[float] = None
    precipitation_mm: Optional[float] = None
    wind_max_kmh: Optional[float] = None
    wind_avg_kmh: Optional[float] = None
    pressure_hpa: Optional[float] = None
    cloud_high_pct: Optional[int] = None
    cloud_mid_pct: Optional[int] = None
    cloud_low_pct: Optional[int] = None


class HourlyResponse(BaseModel):
    city_id: str
    city_name: str
    model: str
    run_time: datetime
    updated_at: datetime
    hourly: list[HourlyForecast]
