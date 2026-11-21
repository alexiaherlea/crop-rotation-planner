"""Agroclimatic profile and classification of a point (regional calibration, Milestone 2).

Descriptive only. The profile is attached to the environment by the pipeline but no crop
rule reads it yet: calendars, scores, ranking, confidence and money estimates are
unchanged. It is the input that Milestone 3 will use to correct the regional calendars
(method summary: `docs/agriculture.md`, "Agroclimatic profile").

What it computes, from the same daily series the evaluator replays:

* yearly indicators (growing-period length and thermal sum above 5 °C, degree days, spring
  and autumn temperature-threshold dates, frost dates, heat days, water balance) over usable
  calendar years, summarised as median / 20th / 80th percentile;
* the same temperature indicators moved from the NASA POWER grid-cell elevation to the
  field's SRTM elevation with a lapse rate, as a central value and an uncertainty range;
* descriptors, each labelled with its basis:
    - `established_threshold`: EU Regulation 1305/2013 Annex III criteria (low temperature,
      dryness, steep slope) and the UNEP aridity classes. They describe environmental
      conditions; they do not validate crop calendars or crop suitability.
    - `model_assumption`: comparison with the climate range of the current southern rule
      zones (the provisional baseline calendars), margins and data rules.
* a status: `classified`, `transitional` (near a threshold or an envelope edge),
  `uncertain` (point elevation unknown, or the elevation range changes a thermal
  descriptor) or `unclassified` (not enough usable years). Nothing is inferred for an
  unclassified point.

Every parameter lives in `rules/agroclimate.json`; the baseline envelope in
`rules/agroclimate_baseline_ro.json` is built offline by `tools/build_agroclimate_ro.py`.
"""

from __future__ import annotations

import json
import math
from calendar import isleap
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from .rules import _read as _read_rules
from .weather import _pick, _svp, extraterrestrial_radiation, hargreaves, penman_monteith

RULES_DIR = Path(__file__).resolve().parent / "rules"
CONFIG_PATH = RULES_DIR / "agroclimate.json"
BASELINE_PATH = RULES_DIR / "agroclimate_baseline_ro.json"

CLASSIFIED, TRANSITIONAL, UNCERTAIN, UNCLASSIFIED = "classified", "transitional", "uncertain", "unclassified"
ESTABLISHED, ASSUMPTION = "established_threshold", "model_assumption"

# Indicators that depend on temperature (moved by the lapse-rate offset).
TEMPERATURE_INDICATORS = (
    "lgp_t5_days",
    "thermal_sum_t5",
    "gdd10_apr_sep",
    "spring_t5_doy",
    "spring_t8_doy",
    "spring_t10_doy",
    "autumn_t10_doy",
    "autumn_t5_doy",
    "last_spring_frost_doy",
    "last_spring_frost_m2_doy",
    "first_autumn_frost_doy",
    "frost_free_days",
    "winter_min_tmin_c",
    "days_tmin_le_m15",
    "hot_days_ge32_jja",
    "mean_t_apr_sep_c",
)
WATER_INDICATORS = ("precip_mm", "et0_mm", "water_balance_apr_sep_mm", "precip_sep_aug_mm")
UNITS = {
    "lgp_t5_days": "days",
    "thermal_sum_t5": "°C·day",
    "gdd10_apr_sep": "°C·day",
    "spring_t5_doy": "day of year",
    "spring_t8_doy": "day of year",
    "spring_t10_doy": "day of year",
    "autumn_t10_doy": "day of year",
    "autumn_t5_doy": "day of year",
    "last_spring_frost_doy": "day of year",
    "last_spring_frost_m2_doy": "day of year",
    "first_autumn_frost_doy": "day of year",
    "frost_free_days": "days",
    "winter_min_tmin_c": "°C",
    "days_tmin_le_m15": "days",
    "hot_days_ge32_jja": "days",
    "mean_t_apr_sep_c": "°C",
    "precip_mm": "mm per year",
    "et0_mm": "mm per year",
    "water_balance_apr_sep_mm": "mm",
    "precip_sep_aug_mm": "mm per agricultural year",
}


@lru_cache(maxsize=1)
def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_baseline() -> dict | None:
    if not BASELINE_PATH.exists():
        return None
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- daily series


class Series:
    """Contiguous daily series with raw validity flags and gap-filled values."""

    def __init__(self, start: date, tmin, tmax, tmean, precip, et0, valid_t, valid_p):
        self.start = start
        self.tmin, self.tmax, self.tmean = tmin, tmax, tmean
        self.precip, self.et0 = precip, et0
        self.valid_t, self.valid_p = valid_t, valid_p

    def __len__(self) -> int:
        return len(self.tmin)

    @property
    def end(self) -> date:
        return self.start + timedelta(days=len(self) - 1)

    def index(self, day: date) -> int:
        return (day - self.start).days


def _cell_elevation(environment: dict) -> float | None:
    static = environment.get("static") if isinstance(environment.get("static"), dict) else {}
    value = static.get("elevation_m")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _point_elevation(environment: dict) -> float | None:
    static = environment.get("static") if isinstance(environment.get("static"), dict) else {}
    value = static.get("point_elevation_m")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def parse_series(environment: dict, latitude: float) -> Series | None:
    """Daily series from `environment["daily"]` (cleaned or raw NASA POWER shape).

    Missing temperatures are carried forward (or back at the start) and missing rain is 0,
    the same rule the evaluator uses; the raw validity flags decide which years are usable.
    """
    raw = environment.get("daily") if isinstance(environment, dict) else None
    if not isinstance(raw, list) or not raw:
        return None
    by_day: dict[date, dict] = {}
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        try:
            by_day[date.fromisoformat(str(entry.get("date")))] = entry
        except ValueError:
            continue
    if not by_day:
        return None
    start, end = min(by_day), max(by_day)
    elevation = _cell_elevation(environment) or 0.0
    rows = []
    day = start
    while day <= end:
        entry = by_day.get(day, {})
        tmin, tmax = _pick(entry, "tmin"), _pick(entry, "tmax")
        tmean = _pick(entry, "tmean")
        if tmean is None and tmin is not None and tmax is not None:
            tmean = (tmin + tmax) / 2
        precip = _pick(entry, "precip")
        et0 = _pick(entry, "et0")
        if et0 is None and tmin is not None and tmax is not None and tmean is not None:
            ra = extraterrestrial_radiation(latitude, day.timetuple().tm_yday)
            rh, wind, solar, dew = (_pick(entry, k) for k in ("rh", "wind", "solar", "dewpoint"))
            ea = _svp(dew) if dew is not None else (
                rh / 100 * (_svp(tmax) + _svp(tmin)) / 2 if rh is not None else None
            )
            if ea is not None and wind is not None and solar is not None:
                et0 = penman_monteith(tmin, tmax, tmean, ea, wind, solar, ra, elevation)
            else:
                et0 = hargreaves(tmin, tmax, tmean, ra)
        rows.append((tmin, tmax, tmean, precip, et0))
        day += timedelta(days=1)
    valid_t = [r[0] is not None and r[1] is not None and r[2] is not None for r in rows]
    valid_p = [r[3] is not None for r in rows]
    if not any(valid_t):
        return None
    first = next(r for r, ok in zip(rows, valid_t) if ok)
    last = (first[0], first[1], first[2], first[4])
    tmin_s, tmax_s, tmean_s, precip_s, et0_s = [], [], [], [], []
    for (tmin, tmax, tmean, precip, et0), ok in zip(rows, valid_t):
        if ok:
            last = (tmin, tmax, tmean, et0 if et0 is not None else last[3])
        tmin_s.append(last[0])
        tmax_s.append(last[1])
        tmean_s.append(last[2])
        et0_s.append(et0 if ok and et0 is not None else last[3])
        precip_s.append(max(0.0, precip) if precip is not None else 0.0)
    return Series(start, tmin_s, tmax_s, tmean_s, precip_s, et0_s, valid_t, valid_p)


def usable_years(series: Series, config: dict | None = None) -> tuple[list[int], list[dict]]:
    """Complete calendar years with enough observed days; and the excluded years with reasons."""
    config = config or load_config()
    minimum = config["data_requirements"]["min_valid_day_fraction"]["value"]
    usable, excluded = [], []
    for year in range(series.start.year, series.end.year + 1):
        first, last = date(year, 1, 1), date(year, 12, 31)
        if first < series.start or last > series.end:
            excluded.append({"year": year, "reason": "partial year in the record"})
            continue
        a, b = series.index(first), series.index(last) + 1
        n = b - a
        t_share = sum(series.valid_t[a:b]) / n
        p_share = sum(series.valid_p[a:b]) / n
        if t_share < minimum or p_share < minimum:
            excluded.append(
                {
                    "year": year,
                    "reason": f"too many missing days (temperature {t_share:.1%}, precipitation {p_share:.1%} observed)",
                }
            )
            continue
        usable.append(year)
    return usable, excluded


# ---------------------------------------------------------------- yearly indicators


def _month_day(year: int, text: str) -> date:
    month, day = (int(part) for part in text.split("-"))
    return date(year, month, day)


def year_indicators(series: Series, year: int, offset_c: float = 0.0, config: dict | None = None) -> dict:
    """Indicators for one usable calendar year; temperatures shifted by `offset_c`."""
    config = config or load_config()
    settings = config["indicator_settings"]
    window = settings["running_mean_days"]["value"]
    cap = settings["gdd10_cap_c"]["value"]
    hot = settings["hot_day_tmax_c"]["value"]
    severe = settings["severe_frost_tmin_c"]["value"]
    first = date(year, 1, 1)
    a = series.index(first)
    n = 366 if isleap(year) else 365
    tmin = [t + offset_c for t in series.tmin[a : a + n]]
    tmax = [t + offset_c for t in series.tmax[a : a + n]]
    tmean = [t + offset_c for t in series.tmean[a : a + n]]
    precip = series.precip[a : a + n]
    et0 = series.et0[a : a + n]

    def doy(day: date) -> int:
        return (day - first).days

    # Trailing running mean; the first days of the year use the days available.
    running = []
    total = 0.0
    for i, value in enumerate(tmean):
        total += value
        if i >= window:
            total -= tmean[i - window]
        running.append(total / min(i + 1, window))

    july = doy(date(year, 7, 1))
    apr, oct_ = doy(date(year, 4, 1)), doy(date(year, 10, 1))
    jun, sep = doy(date(year, 6, 1)), doy(date(year, 9, 1))
    s_from, s_to = doy(_month_day(year, settings["spring_search"]["start"])), doy(_month_day(year, settings["spring_search"]["end"]))
    a_from, a_to = doy(_month_day(year, settings["autumn_search"]["start"])), doy(_month_day(year, settings["autumn_search"]["end"]))

    result: dict[str, float | int | None] = {}
    for threshold in settings["spring_thresholds_c"]:
        hit = next((i for i in range(s_from, s_to + 1) if running[i] >= threshold), None)
        result[f"spring_t{threshold}_doy"] = None if hit is None else hit + 1
    for threshold in settings["autumn_thresholds_c"]:
        hit = next((i for i in range(a_to, a_from - 1, -1) if running[i] >= threshold), None)
        result[f"autumn_t{threshold}_doy"] = None if hit is None else hit + 1

    def last_before(limit: float) -> int | None:
        found = [i for i in range(0, july) if tmin[i] <= limit]
        return found[-1] + 1 if found else None

    spring_frost = last_before(0.0)
    autumn = [i for i in range(july, n) if tmin[i] <= 0.0]
    autumn_frost = autumn[0] + 1 if autumn else None
    result["last_spring_frost_doy"] = spring_frost
    result["last_spring_frost_m2_doy"] = last_before(-2.0)
    result["first_autumn_frost_doy"] = autumn_frost
    result["frost_free_days"] = (autumn_frost if autumn_frost is not None else n + 1) - (spring_frost or 0) - 1

    above = [t - 5.0 for t in tmean if t > 5.0]
    result["lgp_t5_days"] = len(above)
    result["thermal_sum_t5"] = round(sum(above), 1)
    result["gdd10_apr_sep"] = round(sum(min(max(t, 10.0), cap) - 10.0 for t in tmean[apr:oct_]), 1)
    result["mean_t_apr_sep_c"] = round(sum(tmean[apr:oct_]) / (oct_ - apr), 2)
    result["winter_min_tmin_c"] = round(min(tmin), 1)
    result["days_tmin_le_m15"] = sum(1 for t in tmin if t <= severe)
    result["hot_days_ge32_jja"] = sum(1 for t in tmax[jun:sep] if t >= hot)
    result["precip_mm"] = round(sum(precip), 1)
    result["et0_mm"] = round(sum(et0), 1)
    result["water_balance_apr_sep_mm"] = round(sum(p - e for p, e in zip(precip[apr:oct_], et0[apr:oct_])), 1)
    sep_prev = date(year - 1, 9, 1)
    if sep_prev >= series.start:
        b, c = series.index(sep_prev), series.index(date(year, 9, 1))
        result["precip_sep_aug_mm"] = round(sum(series.precip[b:c]), 1)
    else:
        result["precip_sep_aug_mm"] = None
    return result


def quantile(values: list[float], q: float) -> float:
    """Linear-interpolation quantile (type 7) of a non-empty list."""
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def summarise(yearly: list[dict], names) -> dict:
    """Median, 20th and 80th percentile per indicator over the years with a value.

    An indicator missing in more than a third of years (for example a threshold never
    reached) gets no median: one value would describe only part of the climate.
    """
    summary = {}
    total = len(yearly)
    for name in names:
        values = [row[name] for row in yearly if row.get(name) is not None]
        entry = {"unit": UNITS[name], "years": len(values), "missing_years": total - len(values)}
        if values and (total - len(values)) * 3 <= total:
            entry.update(
                {
                    "median": round(quantile(values, 0.5), 2),
                    "p20": round(quantile(values, 0.2), 2),
                    "p80": round(quantile(values, 0.8), 2),
                }
            )
        else:
            entry.update({"median": None, "p20": None, "p80": None})
        summary[name] = entry
    return summary


def compute_indicators(environment: dict, latitude: float, offset_c: float = 0.0, config: dict | None = None) -> dict | None:
    """Yearly indicators and their summary at one temperature offset, or None without data."""
    config = config or load_config()
    series = parse_series(environment, latitude)
    if series is None:
        return None
    years, excluded = usable_years(series, config)
    yearly = [{"year": year, **year_indicators(series, year, offset_c, config)} for year in years]
    return {
        "series": series,
        "years": years,
        "excluded": excluded,
        "yearly": yearly,
        "summary": summarise(yearly, TEMPERATURE_INDICATORS + WATER_INDICATORS),
    }


# ---------------------------------------------------------------- descriptors


def _median(summary: dict, name: str) -> float | None:
    return (summary.get(name) or {}).get("median")


def low_temperature(summary: dict, yearly: list[dict], config: dict) -> dict:
    rule = config["low_temperature"]
    margin = config["near_threshold_margin"]["value"]
    lgp, ts = _median(summary, "lgp_t5_days"), _median(summary, "thermal_sum_t5")
    if lgp is None or ts is None:
        return {"value": None, "basis": ESTABLISHED, "source_ids": rule["source_ids"]}
    max_lgp, max_ts = rule["lgp_t5_max_days"], rule["thermal_sum_t5_max_degree_days"]
    constrained = lgp <= max_lgp or ts <= max_ts
    near = not constrained and (lgp <= max_lgp * (1 + margin) or ts <= max_ts * (1 + margin))
    share = sum(
        1 for row in yearly if row["lgp_t5_days"] <= max_lgp or row["thermal_sum_t5"] <= max_ts
    ) / len(yearly)
    return {
        "value": "constrained" if constrained else "not_constrained",
        "near_threshold": near,
        "lgp_t5_days": lgp,
        "thermal_sum_t5": ts,
        "share_of_years_constrained": round(share, 3),
        "basis": ESTABLISHED,
        "near_threshold_basis": ASSUMPTION,
        "source_ids": rule["source_ids"],
    }


def aridity_class(index: float, config: dict) -> str:
    found = config["aridity_classes"]["classes"][0]["id"]
    for item in config["aridity_classes"]["classes"]:
        if index >= item["lower"]:
            found = item["id"]
    return found


def moisture(yearly: list[dict], config: dict) -> dict:
    """UNEP class and Annex III dryness flag from long-term mean P / mean ET0 (cell values)."""
    rule = config["dryness"]
    margin = config["near_threshold_margin"]["value"]
    dominance = config["interannual_dominance_min"]["value"]
    precip = [row["precip_mm"] for row in yearly]
    et0 = [row["et0_mm"] for row in yearly]
    if not precip or sum(et0) <= 0:
        return {"value": None, "basis": ESTABLISHED, "source_ids": config["aridity_classes"]["source_ids"]}
    index = (sum(precip) / len(precip)) / (sum(et0) / len(et0))
    yearly_classes = [aridity_class(p / e, config) for p, e in zip(precip, et0) if e > 0]
    cls = aridity_class(index, config)
    share = yearly_classes.count(cls) / len(yearly_classes)
    dry = index <= rule["aridity_index_max"]
    return {
        "value": cls,
        "aridity_index": round(index, 3),
        "share_of_years_in_class": round(share, 3),
        "variable_between_years": share < dominance,
        "basis": ESTABLISHED,
        "source_ids": config["aridity_classes"]["source_ids"],
        "dryness_constraint": {
            "value": dry,
            "near_threshold": (not dry) and index <= rule["aridity_index_max"] * (1 + margin),
            "basis": ESTABLISHED,
            "near_threshold_basis": ASSUMPTION,
            "source_ids": rule["source_ids"],
        },
    }


def steep_slope(environment: dict, config: dict) -> dict:
    rule = config["steep_slope"]
    static = environment.get("static") if isinstance(environment.get("static"), dict) else {}
    slope = static.get("slope_pct")
    known = isinstance(slope, (int, float)) and not isinstance(slope, bool)
    return {
        "value": (slope >= rule["min_slope_pct"]) if known else None,
        "slope_pct": slope if known else None,
        "basis": ESTABLISHED,
        "source_ids": rule["source_ids"],
    }


def baseline_position(summary: dict, yearly: list[dict], config: dict, baseline: dict | None) -> dict:
    """Where the point lies relative to the climate range of the provisional baseline zone.

    `beyond_baseline` is the signed distance outside the envelope in each indicator's own
    unit, positive in the cooler direction and 0 inside. Milestone 3 can use it to shift
    calendars only where a point lies outside the climate the baseline calendars assume.
    """
    rule = config["thermal_baseline"]
    result = {
        "value": None,
        "basis": ASSUMPTION,
        "baseline_status": rule["baseline_status"],
        "near_edge": False,
        "beyond_baseline": {},
    }
    if baseline is None:
        result["note"] = "No baseline envelope file is available."
        return result
    envelope = baseline["envelope"]
    for name, spec in rule["indicators"].items():
        value, edges = _median(summary, name), envelope.get(name)
        if value is None or not edges:
            result["beyond_baseline"][name] = None
            continue
        below, above = max(0.0, edges["p10"] - value), max(0.0, value - edges["p90"])
        signed = (below - above) if spec["cooler_when"] == "lower" else (above - below)
        result["beyond_baseline"][name] = {"value": round(signed, 2), "unit": spec["unit"]}
    primary = rule["primary_indicator"]
    value, edges = _median(summary, primary), envelope.get(primary)
    if value is None or not edges:
        return result
    cooler_lower = rule["indicators"][primary]["cooler_when"] == "lower"
    if value < edges["p10"]:
        position = "cooler" if cooler_lower else "warmer"
    elif value > edges["p90"]:
        position = "warmer" if cooler_lower else "cooler"
    else:
        position = "within"
    # The point's long-term value is compared with an envelope of long-term cell values, so
    # the relevant uncertainty is that of the point's long-term value (standard error), not
    # the year-to-year spread.
    values = [row[primary] for row in yearly if row.get(primary) is not None]
    mean = sum(values) / len(values)
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / max(1, len(values) - 1))
    standard_error = sd / math.sqrt(len(values))
    distance = min(abs(value - edges["p10"]), abs(value - edges["p90"]))
    result.update(
        {
            "value": position,
            "primary_indicator": primary,
            "primary_value": value,
            "envelope": {"p10": edges["p10"], "p90": edges["p90"]},
            "interannual_sd": round(sd, 1),
            "standard_error": round(standard_error, 1),
            "near_edge": distance <= rule["edge_standard_errors"] * standard_error,
        }
    )
    return result


# ---------------------------------------------------------------- legacy (current behaviour)


def _legacy_zone(latitude: float, longitude: float) -> str | None:
    """Name of the southern rule box containing the point (the test `region_for` applies)."""
    for box in _read_rules("ro_south.json")["region"]["boxes"]:
        if box["lat"][0] <= latitude <= box["lat"][1] and box["lon"][0] <= longitude <= box["lon"][1]:
            return box["name"]
    return None


def _legacy_band(environment: dict) -> tuple[str | None, float | None]:
    """The thermal band `load_provisional_romania_rules` picks today (same inputs, same rule)."""
    profile = json.loads((RULES_DIR.parents[1] / "crop_rules.json").read_text(encoding="utf-8"))
    temperatures = []
    for entry in environment.get("daily", []):
        try:
            day = date.fromisoformat(entry["date"])
        except (KeyError, TypeError, ValueError):
            continue
        if day.month not in range(4, 10):
            continue
        value = entry.get("tmean")
        if value is None:
            value = (entry.get("values") or {}).get("T2M")
        if value is None and entry.get("tmin") is not None and entry.get("tmax") is not None:
            value = (entry["tmin"] + entry["tmax"]) / 2
        try:
            temperature = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(temperature) and temperature > -900:
            temperatures.append(temperature)
    if not temperatures:
        return None, None
    mean = sum(temperatures) / len(temperatures)
    bands = profile["region"]["thermal_bands"]
    band = (
        "warm"
        if mean >= bands["warm"]["minimum_mean_apr_sep_c"]
        else "temperate"
        if mean >= bands["temperate"]["minimum_mean_apr_sep_c"]
        else "cool"
    )
    return band, round(mean, 1)


# ---------------------------------------------------------------- profile


def _offsets(config: dict, cell: float | None, point: float | None) -> dict | None:
    """Temperature offsets (°C) from the grid-cell elevation to the point elevation."""
    if cell is None or point is None:
        return None
    rule = config["lapse_rate"]
    delta_km = (point - cell) / 1000.0
    variants = [-rate * delta_km for rate in rule["range_c_per_km"]]
    return {
        "central": round(-rule["central_c_per_km"] * delta_km, 3),
        "low": round(min(variants), 3),
        "high": round(max(variants), 3),
    }


def temperature_offsets(environment: dict, config: dict | None = None) -> dict | None:
    """Offsets (°C; central, low, high) that move the grid cell's temperatures to the field's
    elevation, or None when either elevation is unknown. The single source for the regional
    calendars (through the profile) and the evaluator's replay of past seasons."""
    return _offsets(config or load_config(), _cell_elevation(environment), _point_elevation(environment))


def _thermal_descriptors(summary: dict, yearly: list[dict], config: dict, baseline: dict | None) -> tuple[dict, dict]:
    return low_temperature(summary, yearly, config), baseline_position(summary, yearly, config, baseline)


def agroclimate_profile(environment: dict, location: dict) -> dict:
    """Agroclimatic profile and descriptors for the point; never raises for data problems."""
    config = load_config()
    baseline = load_baseline()
    latitude, longitude = float(location["latitude"]), float(location["longitude"])
    cell, point = _cell_elevation(environment), _point_elevation(environment)
    band, band_mean = _legacy_band(environment)
    zone = _legacy_zone(latitude, longitude)
    legacy = {
        "rule_zone": zone,
        "provisional_band": None if zone else band,
        "mean_apr_sep_t2m_c": band_mean,
        "rules_id": "ro-south" if zone else (f"ro-romania-provisional-{band}" if band else None),
        "note": "The rules actually used in this version; the agroclimatic descriptors do not change them yet.",
    }
    profile = {
        "version": config["version"],
        "status": UNCLASSIFIED,
        "descriptive_only": True,
        "legacy": legacy,
        "elevation": {
            "cell_m": cell,
            "point_m": point,
            "delta_m": None if cell is None or point is None else round(point - cell, 1),
            "lapse_rate_c_per_km": {
                "central": config["lapse_rate"]["central_c_per_km"],
                "range": config["lapse_rate"]["range_c_per_km"],
                "basis": ASSUMPTION,
            },
            "temperature_offset_c": None,
        },
        "years": {"usable": 0, "first": None, "last": None, "excluded": []},
        "indicators": {},
        "indicator_range": {},
        "descriptors": {},
        "uncertainty": [],
        "transitional_reasons": [],
        "notes": [],
        "source_ids": [s["id"] for s in config["sources"]],
    }
    base = compute_indicators(environment, latitude, 0.0, config)
    if base is None:
        profile["notes"].append("No usable daily weather: the point cannot be classified.")
        return profile
    minimum = config["data_requirements"]["min_usable_years"]["value"]
    profile["years"] = {
        "usable": len(base["years"]),
        "first": base["years"][0] if base["years"] else None,
        "last": base["years"][-1] if base["years"] else None,
        "excluded": base["excluded"],
    }
    if len(base["years"]) < minimum:
        profile["notes"].append(
            f"Only {len(base['years'])} usable calendar years (at least {minimum} needed): the point is not classified."
        )
        return profile

    offsets = temperature_offsets(environment, config)
    profile["elevation"]["temperature_offset_c"] = offsets
    if offsets is None:
        central, variants = base, []
        profile["uncertainty"].append(
            "point_elevation_unknown" if point is None else "cell_elevation_unknown"
        )
        profile["notes"].append(
            "The field's elevation relative to the NASA POWER grid cell is unknown, so temperatures are "
            "used at the grid cell's elevation and the thermal descriptors are uncertain."
        )
    else:
        series = base["series"]

        def at(offset: float) -> dict:
            yearly = [{"year": y, **year_indicators(series, y, offset, config)} for y in base["years"]]
            return {"yearly": yearly, "summary": summarise(yearly, TEMPERATURE_INDICATORS + WATER_INDICATORS)}

        central = at(offsets["central"])
        variants = [at(offsets["low"]), at(offsets["high"])]

    summary = central["summary"]
    profile["indicators"] = summary
    for name in TEMPERATURE_INDICATORS:
        values = [v["summary"][name]["median"] for v in [central] + variants]
        known = [v for v in values if v is not None]
        profile["indicator_range"][name] = [min(known), max(known)] if known else None

    low, position = _thermal_descriptors(summary, central["yearly"], config, baseline)
    descriptors = {
        "low_temperature": low,
        "thermal_baseline": position,
        "moisture": moisture(base["yearly"], config),
        "steep_slope": steep_slope(environment, config),
    }
    profile["descriptors"] = descriptors

    for variant in variants:
        v_low, v_pos = _thermal_descriptors(variant["summary"], variant["yearly"], config, baseline)
        if v_low["value"] != low["value"] or v_pos["value"] != position["value"]:
            if "elevation_range_changes_thermal_descriptor" not in profile["uncertainty"]:
                profile["uncertainty"].append("elevation_range_changes_thermal_descriptor")
    if low.get("near_threshold"):
        profile["transitional_reasons"].append("near_low_temperature_threshold")
    if position.get("near_edge"):
        profile["transitional_reasons"].append("near_baseline_envelope_edge")
    if position["value"] is None:
        profile["uncertainty"].append("baseline_envelope_unavailable")

    profile["status"] = (
        UNCERTAIN if profile["uncertainty"] else TRANSITIONAL if profile["transitional_reasons"] else CLASSIFIED
    )
    profile["notes"].append(
        "Environmental descriptors only: they do not validate crop calendars or crop suitability, and the "
        "baseline envelope describes where the provisional southern calendars are applied, not where they are correct."
    )
    return profile
