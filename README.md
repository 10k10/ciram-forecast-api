# epagri-forecast

Unofficial REST API that exposes weather forecast data from
[EPAGRI/CIRAM](https://ciram.epagri.sc.gov.br) — the official meteorological
service of Santa Catarina state, Brazil — as clean JSON endpoints.

**What you get:**
- **Daily summary** (5 days): condition, min/max temperature, rainfall, wind direction & speed
- **Hourly meteogram** (120 hours): temperature, precipitation, wind (max + avg), atmospheric pressure, cloud cover at 3 altitude bands (high / mid / low)
- **Two forecast models**: WRF 3 km (regional, SC-specific, recommended) and GFS 28 km (global)
- **~295 municipalities** across Santa Catarina

All data is fetched on demand from CIRAM's public servers and cached locally (1 hour for forecasts, 24 hours for the city list).

---

## Quick start

### Docker (recommended)

```bash
git clone https://github.com/yourusername/epagri-forecast.git
cd epagri-forecast
cp .env.example .env
docker compose up -d
```

The API will be available at `http://localhost:8000`.

### Python (local)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload
```

---

## API reference

Interactive docs: `http://localhost:8000/docs`

### `GET /cities`

Returns all ~295 Santa Catarina municipalities with their IBGE codes.

```json
[
  { "id": "4205407", "name": "Florianópolis" },
  { "id": "4202404", "name": "Blumenau" },
  ...
]
```

Use these `id` values in the forecast endpoints below.

---

### `GET /forecast/{city_id}/daily`

5-day daily forecast from the CIRAM JSON API.

```
GET /forecast/4205407/daily
```

```json
{
  "city_id": "4205407",
  "city_name": "Florianópolis",
  "updated_at": "2026-06-28T14:00:00Z",
  "daily": [
    {
      "date": "2026-06-28",
      "condition": "Parcialmente nublado",
      "icon_code": 3,
      "temp_min_c": 16,
      "temp_max_c": 22,
      "temp_current_c": 19,
      "precipitation_mm": 0.0,
      "wind_direction_from": "N",
      "wind_direction_to": "NNW",
      "wind_max_kmh": 29,
      "wind_avg_kmh": 14
    },
    ...
  ]
}
```

---

### `GET /forecast/{city_id}/hourly?model=wrf`

120-hour hourly forecast decoded from the CIRAM SVG meteogram chart.

**Query parameters:**

| Parameter | Values | Default | Description |
|-----------|--------|---------|-------------|
| `model` | `wrf`, `gfs` | `wrf` | Forecast model |

```
GET /forecast/4205407/hourly?model=wrf
```

```json
{
  "city_id": "4205407",
  "city_name": "Florianópolis",
  "model": "wrf",
  "run_time": "2026-06-28T12:00:00Z",
  "updated_at": "2026-06-28T14:00:00Z",
  "hourly": [
    {
      "datetime": "2026-06-28T12:00:00",
      "temperature_c": 18.4,
      "precipitation_mm": 0.0,
      "wind_max_kmh": 24.1,
      "wind_avg_kmh": 12.3,
      "pressure_hpa": 1022.5,
      "cloud_high_pct": 10,
      "cloud_mid_pct": 30,
      "cloud_low_pct": 5
    },
    ...
  ]
}
```

---

### `GET /forecast/{city_id}?model=wrf`

Combined daily + hourly in one call. Same parameters as `/hourly`.

---

### `GET /health`

```json
{ "status": "ok", "utc": "2026-06-28T14:00:00Z" }
```

---

## Home Assistant integration

You can pull any field from this API into Home Assistant using
[REST sensors](https://www.home-assistant.io/integrations/rest/).

### Example: current temperature + hourly forecast sensor

Add to your `configuration.yaml`:

```yaml
rest:
  - resource: http://192.168.1.100:8000/forecast/4205407/hourly
    scan_interval: 3600  # refresh every hour
    sensor:
      - name: "CIRAM Temperature"
        value_template: "{{ value_json.hourly[0].temperature_c }}"
        unit_of_measurement: "°C"
        device_class: temperature

      - name: "CIRAM Precipitation Next Hour"
        value_template: "{{ value_json.hourly[0].precipitation_mm }}"
        unit_of_measurement: "mm"

      - name: "CIRAM Wind Max"
        value_template: "{{ value_json.hourly[0].wind_max_kmh }}"
        unit_of_measurement: "km/h"
        device_class: wind_speed

      - name: "CIRAM Pressure"
        value_template: "{{ value_json.hourly[0].pressure_hpa }}"
        unit_of_measurement: "hPa"
        device_class: pressure

      - name: "CIRAM Cloud Low"
        value_template: "{{ value_json.hourly[0].cloud_low_pct }}"
        unit_of_measurement: "%"
```

### Example: daily forecast sensor

```yaml
rest:
  - resource: http://192.168.1.100:8000/forecast/4205407/daily
    scan_interval: 3600
    sensor:
      - name: "CIRAM Today Condition"
        value_template: "{{ value_json.daily[0].condition }}"

      - name: "CIRAM Today Max Temp"
        value_template: "{{ value_json.daily[0].temp_max_c }}"
        unit_of_measurement: "°C"
        device_class: temperature

      - name: "CIRAM Today Rain"
        value_template: "{{ value_json.daily[0].precipitation_mm }}"
        unit_of_measurement: "mm"
```

Replace `192.168.1.100` with the IP/hostname of the machine running this service.
Replace `4205407` (Florianópolis) with your city's IBGE code from `GET /cities`.

### Tip: run as HA add-on

If you run Home Assistant OS, you can install this as a local add-on by placing
the project in your `/addons/` folder and adding an `config.yaml` — see the
[HA local add-on docs](https://developers.home-assistant.io/docs/add-ons/tutorial/).

---

## How it works

CIRAM publishes two data sources:

1. **JSON API** — a hidden REST endpoint in the Angular webapp returns a
   5-day daily summary for any municipality (condition text, icon code, temperatures,
   rainfall, wind direction and speed).

2. **SVG meteograms** — Matplotlib-generated SVG charts updated twice daily
   (00 UTC and 12 UTC runs). The SVG is fully machine-readable:
   - Text is encoded as DejaVuSans font glyph paths (`<use href="#DejaVuSans-XX">`)
     which are decoded to recover tick label values.
   - Axis tick positions give linear pixel→data mappings for each subplot.
   - Data lines (`line2d_*`), bar patches (`patch_*`), and filled areas
     (`PolyCollection_*`) are parsed to extract all 5 variables at hourly resolution.

The service tries the latest model run (today 12Z → today 00Z → yesterday 12Z →
…) and caches successful responses for 1 hour.

---

## Configuration

Copy `.env.example` to `.env` and adjust:

```env
PORT=8000
DEFAULT_MODEL=wrf   # wrf (3 km, recommended) or gfs (28 km)
REQUEST_TIMEOUT=15  # seconds
```

---

## Limitations

- **Santa Catarina only**: CIRAM covers only SC municipalities.
- **SVG accuracy**: temperatures ±0.5 °C, precipitation ±0.2 mm, wind ±0.5 km/h —
  limited by pixel resolution in the source charts.
- **Unofficial**: This project reverse-engineers public data and may break if
  CIRAM changes their website structure.
- **Not affiliated** with EPAGRI or CIRAM.

---

## Attribution

Data provided by **EPAGRI/CIRAM** — Centro de Informações de Recursos Ambientais
e de Hidrometeorologia de Santa Catarina.
Website: https://ciram.epagri.sc.gov.br
