"""
Parse EPAGRI/CIRAM Matplotlib SVG meteogram charts into structured hourly data.

The SVG contains 5 stacked subplots (axes_1..5):
  axes_1 – Temperature (°C)
  axes_2 – Cloud cover: Altas / Medias / Baixas (high/mid/low, 0-100%)
  axes_3 – Precipitation (mm/h)
  axes_4 – Wind speed: max and average (km/h)
  axes_5 – Atmospheric pressure (hPa)

Text labels are stored as DejaVuSans glyph paths referenced by
<use href="#DejaVuSans-XX"> where XX is the Unicode codepoint in hex.
Decoding those gives us axis tick values so we can build pixel→data mappers.
"""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

_SVG = "http://www.w3.org/2000/svg"
_XL = "http://www.w3.org/1999/xlink"

_t = lambda n: f"{{{_SVG}}}{n}"
_xl = lambda n: f"{{{_XL}}}{n}"


# ── Low-level helpers ──────────────────────────────────────────────────────────

def _pts(d: str) -> list[tuple[float, float]]:
    return [(float(x), float(y)) for x, y in re.findall(r"([-\d.]+)\s+([-\d.]+)", d)]


def _decode_glyphs(el) -> str:
    """Reconstruct text from DejaVuSans <use href="#DejaVuSans-XX"> glyph refs."""
    chars = []
    for use in el.iter(_t("use")):
        href = use.get(_xl("href")) or use.get("href", "")
        m = re.match(r"#DejaVuSans-([0-9a-fA-F]+)", href)
        if m:
            chars.append((float(use.get("x", 0)), chr(int(m.group(1), 16))))
    return "".join(c for _, c in sorted(chars))


def _ytick_scale(axes_el) -> list[tuple[float, float]]:
    """Return [(svg_y, data_value), ...] from the y-axis tick marks."""
    ticks = []
    for g in axes_el.iter(_t("g")):
        if not g.get("id", "").startswith("ytick_"):
            continue
        svg_y = None
        for child in g:
            if child.get("id", "").startswith("line2d_"):
                p = child.find(_t("path"))
                if p is not None:
                    pts = _pts(p.get("d", ""))
                    if pts:
                        svg_y = pts[0][1]
                break
        label = ""
        for child in g:
            if child.get("id", "").startswith("text_"):
                label = _decode_glyphs(child).strip()
                break
        if svg_y is not None and label:
            try:
                ticks.append((svg_y, float(label)))
            except ValueError:
                pass
    return sorted(ticks)


def _linear_mapper(ticks: list[tuple[float, float]]):
    """Build a linear function svg_y → data_value from two or more tick pairs."""
    if len(ticks) < 2:
        return None
    (y0, v0), (y1, v1) = ticks[0], ticks[-1]
    slope = (v1 - v0) / (y1 - y0)
    return lambda sy: v0 + (sy - y0) * slope


def _axis_member_ids(axes_el) -> set[str]:
    """IDs of all groups that belong to axis tick/label or legend sub-trees."""
    ids: set[str] = set()
    for g in axes_el:
        gid = g.get("id", "")
        if "matplotlib.axis" in gid or "legend" in gid:
            for sub in g.iter(_t("g")):
                ids.add(sub.get("id", ""))
    return ids


def _data_lines(axes_el, exclude_ids: set[str], min_pts: int = 60) -> list[list[tuple[float, float]]]:
    """Return path point-lists for all line2d direct children not in exclude_ids."""
    lines = []
    for child in axes_el:
        gid = child.get("id", "")
        if not gid.startswith("line2d_") or gid in exclude_ids:
            continue
        p = child.find(_t("path"))
        if p is not None:
            pts = _pts(p.get("d", ""))
            if len(pts) >= min_pts:
                lines.append(pts)
    return lines


# ── Public API ─────────────────────────────────────────────────────────────────

@dataclass
class HourlyPoint:
    dt: datetime
    temperature_c: Optional[float] = None
    precipitation_mm: Optional[float] = None
    wind_max_kmh: Optional[float] = None
    wind_avg_kmh: Optional[float] = None
    pressure_hpa: Optional[float] = None
    cloud_high_pct: Optional[int] = None
    cloud_mid_pct: Optional[int] = None
    cloud_low_pct: Optional[int] = None


def parse(svg_bytes: bytes, run_dt: datetime) -> list[HourlyPoint]:
    """
    Parse a CIRAM SVG meteogram and return a list of HourlyPoint.

    Args:
        svg_bytes: Raw SVG file content.
        run_dt:    Model run start time (UTC), taken from the folder name in the URL.
    """
    root = ET.fromstring(svg_bytes)

    axes = {i: root.find(f".//{_t('g')}[@id='axes_{i}']") for i in range(1, 6)}
    axes = {k: v for k, v in axes.items() if v is not None}

    ax1 = axes.get(1)
    if ax1 is None:
        return []

    # ── X-axis: build time mapper from the temperature line x-positions ───────
    excl1 = _axis_member_ids(ax1)
    temp_lines = _data_lines(ax1, excl1, min_pts=60)
    if not temp_lines:
        return []
    ref_pts = max(temp_lines, key=len)
    x0, xN = ref_pts[0][0], ref_pts[-1][0]
    n_steps = len(ref_pts) - 1  # usually 120 (hours)

    def x_to_dt(svg_x: float) -> datetime:
        hours = (svg_x - x0) / (xN - x0) * n_steps
        return run_dt + timedelta(hours=round(hours))

    # ── Temperature (axes_1) ──────────────────────────────────────────────────
    map_temp = _linear_mapper(_ytick_scale(ax1))
    temp_series: list[tuple[datetime, float]] = []
    if map_temp:
        for x, y in ref_pts:
            temp_series.append((x_to_dt(x), round(map_temp(y), 1)))

    # ── Precipitation bars (axes_3) ───────────────────────────────────────────
    precip_by_idx: dict[int, float] = {}
    ax3 = axes.get(3)
    if ax3 is not None:
        map_pr = _linear_mapper(_ytick_scale(ax3))
        if map_pr:
            for child in ax3:
                if not child.get("id", "").startswith("patch_"):
                    continue
                p = child.find(f".//{_t('path')}")
                if p is None:
                    continue
                style = p.get("style", "")
                if "fill:none" in style or "#b3b3cc" in style or "fill" not in style:
                    continue
                pts = _pts(p.get("d", ""))
                if len(pts) < 4:
                    continue
                xs = [q[0] for q in pts]
                ys = [q[1] for q in pts]
                x_ctr = (min(xs) + max(xs)) / 2
                val = max(0.0, round(map_pr(min(ys)), 2))
                idx = round((x_ctr - x0) / (xN - x0) * n_steps)
                idx = max(0, min(n_steps, idx))
                # Keep max in case two patches occupy the same slot (fill + outline)
                if precip_by_idx.get(idx, 0.0) < val:
                    precip_by_idx[idx] = val

    # ── Wind speed (axes_4) ───────────────────────────────────────────────────
    wind_max: list[tuple[datetime, float]] = []
    wind_avg: list[tuple[datetime, float]] = []
    ax4 = axes.get(4)
    if ax4 is not None:
        map_w = _linear_mapper(_ytick_scale(ax4))
        if map_w:
            excl4 = _axis_member_ids(ax4)
            wlines = _data_lines(ax4, excl4, min_pts=60)
            if len(wlines) >= 2:
                def _mean(pts):
                    return sum(map_w(p[1]) for p in pts) / len(pts)
                wlines.sort(key=_mean, reverse=True)
                wind_max = [(x_to_dt(x), round(map_w(y), 1)) for x, y in wlines[0]]
                wind_avg = [(x_to_dt(x), round(map_w(y), 1)) for x, y in wlines[1]]
            elif len(wlines) == 1:
                wind_max = [(x_to_dt(x), round(map_w(y), 1)) for x, y in wlines[0]]

    # ── Pressure (axes_5) ─────────────────────────────────────────────────────
    pressure: list[tuple[datetime, float]] = []
    ax5 = axes.get(5)
    if ax5 is not None:
        map_p = _linear_mapper(_ytick_scale(ax5))
        if map_p:
            excl5 = _axis_member_ids(ax5)
            plines = _data_lines(ax5, excl5, min_pts=60)
            if plines:
                pts = max(plines, key=len)
                pressure = [(x_to_dt(x), round(map_p(y), 1)) for x, y in pts]

    # ── Cloud cover (axes_2) ──────────────────────────────────────────────────
    cloud: dict[str, list[tuple[datetime, int]]] = {"high": [], "mid": [], "low": []}
    ax2 = axes.get(2)
    if ax2 is not None:
        _extract_clouds(ax2, x0, xN, n_steps, run_dt, x_to_dt, cloud)

    # ── Merge into HourlyPoint list ───────────────────────────────────────────
    result: list[HourlyPoint] = []
    for i, (dt, temp) in enumerate(temp_series):
        pt = HourlyPoint(
            dt=dt,
            temperature_c=temp,
            precipitation_mm=round(precip_by_idx.get(i, 0.0), 2),
            wind_max_kmh=wind_max[i][1] if i < len(wind_max) else None,
            wind_avg_kmh=wind_avg[i][1] if i < len(wind_avg) else None,
            pressure_hpa=pressure[i][1] if i < len(pressure) else None,
            cloud_high_pct=cloud["high"][i][1] if i < len(cloud["high"]) else None,
            cloud_mid_pct=cloud["mid"][i][1] if i < len(cloud["mid"]) else None,
            cloud_low_pct=cloud["low"][i][1] if i < len(cloud["low"]) else None,
        )
        result.append(pt)
    return result


def _extract_clouds(ax2, x0, xN, n_steps, run_dt, x_to_dt, cloud):
    """
    CIRAM's cloud-cover subplot (axes_2) cannot currently be decoded into real
    percentages — left as a documented no-op (cloud stays empty, all
    cloud_*_pct come back None) rather than emitting confidently-wrong values.

    What's there: three PolyCollection ribbons (one per altitude band: Altas
    #bfbfbf, Medias #999999, Baixas #737373), each a closed polygon whose
    *centerline* sits at a perfectly constant y (one fixed y per band, matching
    that band's category-tick row) and whose *width* varies over time. So the
    value is genuinely encoded by ribbon width, not position — the original
    "top boundary vs. flat 0% baseline" model this function used to implement
    was wrong on top of that.

    Why width can't be trusted either: the subplot has no numeric y-axis at
    all (only the "Altas/Medias/Baixas" category labels) — no 0%/100%
    reference exists anywhere in the SVG to calibrate width against. And each
    band's ribbon deterministically tapers to a zero-width point at the edge
    of its own (often <120h) data horizon — a rendering fade, not real "0%
    cloud" — which any per-run min/max normalization (what this function
    used to do) mistakes for data, always reading ~100% mid-window and ~0%
    at the edge regardless of the true sky. That's what caused the "Previsto"
    forecast line to crash implausibly low relative to real generation on
    2026-08-04 after a change here started letting that data through — see
    the epagri-forecast git history for that attempt if revisiting this.

    Revisit only if a real calibration source shows up (e.g. CIRAM exposes a
    numeric cloud % somewhere else) — don't re-derive 0%/100% from a single
    run's own rendered extent again.
    """
    return
