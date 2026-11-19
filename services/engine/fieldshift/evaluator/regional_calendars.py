"""Location-aware crop calendars from the agroclimatic profile (regional calibration, M3).

Implemented groups (see `rules/regional_calendars.json`) get sowing and harvest windows
derived from the field's own climate; every other crop keeps the calendar the engine used
before (southern dates inside the southern rule boxes, provisional thermal-band shifts
elsewhere) until its group is implemented.

Autumn-sown crops — winter cereals (winter wheat, winter barley, triticale, winter rye;
base 0 °C) and winter rapeseed (base 3 °C) — use the same construction:

* Start from the provisional southern calendar in `ro_south.json` (unvalidated baseline).
* Harvest dates: thermal time above the crop's base from 1 January that the baseline
  climate has accumulated by each baseline harvest date; the field's date is when it reaches
  the same thermal time in its median year.
* Sowing dates: thermal time above the base left between each baseline sowing date and the
  end of autumn growth (5-day mean last ≥ 5 °C); the field's date leaves the same amount.
* Dates move only by the days they fall outside the 10th–90th percentile range of the
  same date across the southern grid cells, so the southern calendar is unchanged within
  that climate and changes continuously outside it.
* A crop whose latest harvest thermal time is not reached before the first autumn frost in
  at least half of the years is climatically unsuitable: it stays in the catalog and every
  plan containing it is infeasible with that reason.

All of this is a model assumption on top of provisional calendars, not a validated regional
calendar. The region, its provisional flag and therefore confidence are left unchanged.
"""

from __future__ import annotations

import copy
import json
import statistics
from bisect import bisect_left
from calendar import isleap
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from . import agroclimate
from .rules import _read as _read_rules

RULES_DIR = Path(__file__).resolve().parent / "rules"
CONFIG_PATH = RULES_DIR / "regional_calendars.json"
BASELINE_PATH = RULES_DIR / "regional_calendar_baseline_ro.json"
SOURCE_ID = "croppilot-thermal-calendar"
SOWING_KEYS = ("start", "optimal_end", "latest")
HARVEST_KEYS = ("start", "end")
REFERENCE_YEAR = 2001  # non-leap year for converting day-of-year to month-day
# Autumn-sown methods: same construction, each with its own base temperature.
WINTER_METHODS = ("winter_cereal_thermal_time", "winter_rapeseed_thermal_time")


@lru_cache(maxsize=1)
def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_baseline() -> dict | None:
    if not BASELINE_PATH.exists():
        return None
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def implemented_crops(config: dict | None = None) -> dict[str, str]:
    """crop id → method for every crop whose group is implemented."""
    config = config or load_config()
    return {
        crop: group["method"]
        for group in config["groups"].values()
        if group["status"] == "implemented"
        for crop in group["crops"]
    }


# ---------------------------------------------------------------- dates


def doy_of(month_day: str, year: int = REFERENCE_YEAR) -> int:
    month, day = (int(part) for part in month_day.split("-"))
    return (date(year, month, day) - date(year, 1, 1)).days + 1


def month_day_of(doy: int) -> str:
    doy = max(1, min(365, int(doy)))
    day = date(REFERENCE_YEAR, 1, 1) + timedelta(days=doy - 1)
    return f"{day.month:02}-{day.day:02}"


# ---------------------------------------------------------------- thermal time per year


class Climate:
    """Cumulative thermal time and autumn dormancy per usable year at one temperature offset."""

    def __init__(self, series: agroclimate.Series, years: list[int], offset_c: float, base_c: float):
        self.years = years
        self.cumulative: dict[int, list[float]] = {}
        self.dormancy: dict[int, int | None] = {}
        self.autumn_frost: dict[int, int | None] = {}
        for year in years:
            a = series.index(date(year, 1, 1))
            n = 366 if isleap(year) else 365
            total, cumulative = 0.0, []
            for value in series.tmean[a : a + n]:
                total += max(0.0, value + offset_c - base_c)
                cumulative.append(total)
            self.cumulative[year] = cumulative
            row = agroclimate.year_indicators(series, year, offset_c)
            self.dormancy[year] = row["autumn_t5_doy"]
            self.autumn_frost[year] = row["first_autumn_frost_doy"]

    def at(self, year: int, doy: int) -> float:
        """Thermal time accumulated from 1 January to the end of day `doy`."""
        cumulative = self.cumulative[year]
        return cumulative[min(doy, len(cumulative)) - 1]

    def reached(self, year: int, requirement: float) -> int | None:
        """First day of year on which `requirement` is reached, or None."""
        cumulative = self.cumulative[year]
        index = bisect_left(cumulative, requirement)
        return index + 1 if index < len(cumulative) else None

    def remaining(self, year: int, doy: int) -> float | None:
        """Thermal time from day `doy` to autumn dormancy (0 after it); None without dormancy."""
        end = self.dormancy[year]
        if end is None:
            return None
        if doy > end:
            return 0.0
        before = self.at(year, doy - 1) if doy > 1 else 0.0
        return self.at(year, end) - before

    def leaving(self, year: int, requirement: float) -> int | None:
        """Latest day that still leaves `requirement` before dormancy, or None."""
        end = self.dormancy[year]
        if end is None:
            return None
        target = self.at(year, end) - requirement
        if target < 0:
            return None
        # Day d leaves at(end) − at(d − 1); find the largest d with at(d − 1) ≤ target.
        cumulative = self.cumulative[year]
        index = bisect_left(cumulative, target + 1e-9)  # first index with value > target
        return max(1, min(index + 1, end))


def requirements(climate: Climate, month_day: str, kind: str) -> list[float]:
    """Per-year thermal time that a baseline date represents (harvest or sowing anchor)."""
    values = []
    for year in climate.years:
        doy = doy_of(month_day, year)
        value = climate.at(year, doy) if kind == "harvest" else climate.remaining(year, doy)
        if value is not None:
            values.append(value)
    return values


def local_dates(climate: Climate, requirement: float, kind: str) -> list[int | None]:
    return [
        climate.reached(year, requirement) if kind == "harvest" else climate.leaving(year, requirement)
        for year in climate.years
    ]


def median_date(dates: list[int | None]) -> float | None:
    """Median day of year; None when the date is missing in more than a third of years."""
    known = [d for d in dates if d is not None]
    if not known or (len(dates) - len(known)) * 3 > len(dates):
        return None
    return float(statistics.median(known))


# ---------------------------------------------------------------- calendar for one point


def _anchors(crop: dict) -> list[tuple[str, str, str]]:
    return [("sowing", key, crop["sowing"][key]) for key in SOWING_KEYS] + [
        ("harvest", key, crop["harvest"][key]) for key in HARVEST_KEYS
    ]


def method_source_ids(config: dict, method: str) -> list[str]:
    """The model source plus every source a method's parameters cite."""
    cited = [i for section in config["methods"][method].values() for i in section.get("source_ids", [])]
    return list(dict.fromkeys([SOURCE_ID] + cited))


def winter_crop_calendar(
    crop: dict,
    climates: dict[str, Climate],
    baseline: dict,
    config: dict,
    method: str,
) -> dict:
    """Adjusted calendar fields and evidence for one autumn-sown crop at one point.

    `climates` holds the point's thermal time (above the method's base temperature) at the
    central elevation offset and, when the elevation is known, at both ends of the lapse-rate
    range ("low", "high").
    """
    entry = baseline["crops"][crop["id"]]
    sowing, harvest = dict(crop["sowing"]), dict(crop["harvest"])
    shifts, ranges, missing = {}, {}, []
    for kind, key, month_day in _anchors(crop):
        anchor = entry[f"{kind}_{key}"]
        requirement, edges = anchor["requirement"], anchor["envelope"]
        central = median_date(local_dates(climates["central"], requirement, kind))
        if central is None:
            missing.append(f"{kind} {key}")
            continue
        clamped = min(max(central, edges["p10"]), edges["p90"])
        shift = int(round(central - clamped))
        shifts[f"{kind}_{key}"] = shift
        target = sowing if kind == "sowing" else harvest
        target[key] = month_day_of(doy_of(month_day) + shift)
        variants = []
        for name in ("low", "high"):
            if name in climates:
                value = median_date(local_dates(climates[name], requirement, kind))
                if value is not None:
                    variants.append(int(round(value - min(max(value, edges["p10"]), edges["p90"]))))
        if variants:
            ranges[f"{kind}_{key}"] = [min(variants + [shift]), max(variants + [shift])]
    if missing:
        # A date that cannot be placed leaves no consistent window: keep the provisional
        # southern calendar whole (never a mix of shifted and unshifted dates) and report the
        # crop as unsuitable below.
        sowing, harvest = dict(crop["sowing"]), dict(crop["harvest"])
        shifts, ranges = {}, {}
    # Keep window order (thermal time is monotonic, but rounding and clamping are not).
    for earlier, later in (("start", "optimal_end"), ("optimal_end", "latest")):
        if doy_of(sowing[later]) < doy_of(sowing[earlier]):
            sowing[later] = sowing[earlier]
    if doy_of(harvest["end"]) < doy_of(harvest["start"]):
        harvest["end"] = harvest["start"]

    # Season length. Only the frost after harvest counts: the first frost on or after 1 July
    # of the harvest year. Autumn and winter frosts during the normal cycle are not inputs.
    rule = config["methods"][method]["maturity_before_autumn_frost"]
    climate = climates["central"]
    requirement = entry["harvest_end"]["requirement"]
    in_time = 0
    for year in climate.years:
        reached = climate.reached(year, requirement)
        frost = climate.autumn_frost[year]
        if reached is not None and (frost is None or reached < frost):
            in_time += 1
    share = in_time / len(climate.years)
    years = len(climate.years)
    unsuitable = None
    if any(item.startswith("sowing") for item in missing):
        unsuitable = (
            f"{crop['name']} is climatically unsuitable here: the autumn is too short for it to establish "
            f"before winter in more than a third of the past {years} years (thermal-time estimate)."
        )
    elif missing:
        unsuitable = (
            f"{crop['name']} is climatically unsuitable here: the season is not warm enough for it to mature "
            f"in more than a third of the past {years} years (thermal-time estimate)."
        )
    elif share < rule["min_share_of_years"]:
        unsuitable = (
            f"{crop['name']} is climatically unsuitable here: it would reach maturity before the first "
            f"autumn frost in only {in_time} of {years} past years (thermal-time estimate)."
        )
    return {
        "sowing": sowing,
        "harvest": harvest,
        "evidence": {
            "method": method,
            "base_temperature_c": config["methods"][method]["base_temperature_c"]["value"],
            "basis": "model_assumption",
            "baseline_status": "provisional",
            "baseline": {"sowing": dict(crop["sowing"]), "harvest": dict(crop["harvest"])},
            "shift_days": shifts,
            "shift_range_days": ranges,
            "not_computed": missing,
            "maturity_before_autumn_frost_share": round(share, 3),
            "source_ids": method_source_ids(config, method),
        },
        "unsuitable": unsuitable,
    }


def _climates(environment: dict, profile: dict, base_c: float) -> dict[str, Climate] | None:
    latitude = (environment.get("location") or {}).get("latitude")
    series = agroclimate.parse_series(environment, float(latitude) if latitude is not None else 45.0)
    if series is None:
        return None
    years, _ = agroclimate.usable_years(series)
    offsets = (profile.get("elevation") or {}).get("temperature_offset_c")
    if offsets is None:
        return {"central": Climate(series, years, 0.0, base_c)}
    return {name: Climate(series, years, offsets[name], base_c) for name in ("central", "low", "high")}


def apply_regional_calendars(rules: dict, environment: dict, profile: dict | None) -> dict:
    """Rules with location-aware calendars for implemented crop groups.

    Returns a new rules dict; `region` (and so the provisional flag that caps confidence)
    is left as it was. Crops outside implemented groups are not touched.
    """
    config, baseline = load_config(), load_baseline()
    targets = implemented_crops(config)
    crops = [
        c for c in rules.get("crops") or []
        if isinstance(c, dict) and c.get("id") in targets and "sowing" in c and "harvest" in c
    ]
    if not crops or baseline is None:
        return rules
    rules = copy.deepcopy(rules)
    south = {c["id"]: c for c in _read_rules(config["baseline"]["rules_file"])["crops"]}
    status = (profile or {}).get("status", agroclimate.UNCLASSIFIED)
    names = sorted({c["name"].lower() for c in crops})
    group_text = ", ".join(names)
    gaps, assumptions = list(rules.get("data_gaps") or []), list(rules.get("assumptions") or [])

    by_id = {c["id"]: c for c in rules["crops"] if isinstance(c, dict) and c.get("id") in targets and "sowing" in c}
    if status == agroclimate.UNCLASSIFIED:
        for crop_id in targets:
            if crop_id in by_id:
                by_id[crop_id]["sowing"] = dict(south[crop_id]["sowing"])
                by_id[crop_id]["harvest"] = dict(south[crop_id]["harvest"])
        gaps.append(
            f"Too little usable weather to adapt the calendars of {group_text} to this location; "
            "the provisional southern calendars are used unchanged."
        )
    else:
        evidence = []
        climates_by_base: dict[float, dict[str, Climate] | None] = {}
        for method in dict.fromkeys(targets.values()):
            if method not in WINTER_METHODS:
                continue
            method_crops = [c for c, m in targets.items() if m == method and c in by_id]
            if not method_crops:
                continue
            base_c = config["methods"][method]["base_temperature_c"]["value"]
            if base_c not in climates_by_base:
                climates_by_base[base_c] = _climates(environment, profile, base_c)
            climates = climates_by_base[base_c]
            if climates is None or not climates["central"].years:
                return rules
            for crop_id in method_crops:
                crop = by_id[crop_id]
                result = winter_crop_calendar(south[crop_id], climates, baseline, config, method)
                crop["sowing"], crop["harvest"] = result["sowing"], result["harvest"]
                crop["regional_calendar"] = result["evidence"]
                evidence.append(result["evidence"])
                if result["unsuitable"]:
                    crop["climate_unsuitable"] = result["unsuitable"]
            names_text = ", ".join(sorted(by_id[c]["name"].lower() for c in method_crops))
            moved_here = any(s for c in method_crops for s in by_id[c]["regional_calendar"]["shift_days"].values())
            assumptions.append(
                (
                    f"Sowing and harvest windows for {names_text} are adapted to this location's climate by thermal "
                    f"time (above {base_c:g} °C) relative to the provisional southern calendars"
                    if moved_here
                    else f"Sowing and harvest windows for {names_text} were compared with this location's climate by "
                    f"thermal time (above {base_c:g} °C) and match the provisional southern calendars"
                )
                + "; a model assumption, not a validated regional calendar."
            )
        moved = any(shift for e in evidence for shift in e["shift_days"].values())
        spread = any(high - low for e in evidence for low, high in e["shift_range_days"].values())
        if "point_elevation_unknown" in (profile.get("uncertainty") or []):
            gaps.append(
                f"The field elevation is unknown: the {group_text} calendars use temperatures at the NASA POWER "
                "grid cell's elevation."
            )
        # Only say the dates are uncertain when the computation shows it: a shift that depends
        # on the lapse-rate range, or a shifted calendar at a transitional location.
        uncertain = profile.get("status") == agroclimate.TRANSITIONAL or "elevation_range_changes_thermal_descriptor" in (
            profile.get("uncertainty") or []
        )
        if spread or (uncertain and moved):
            gaps.append(
                "This location is near an agroclimatic boundary or its elevation correction is uncertain; "
                f"the adapted {group_text} calendars may differ locally by several days."
            )
    rules["data_gaps"], rules["assumptions"] = gaps, list(dict.fromkeys(assumptions))
    known = {s["id"] for s in rules.get("sources") or []}
    rules["sources"] = list(rules.get("sources") or []) + [s for s in config["sources"] if s["id"] not in known]
    return rules
