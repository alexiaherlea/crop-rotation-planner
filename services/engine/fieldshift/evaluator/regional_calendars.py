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

Spring-sown crops — warm-season (maize, sunflower, soybean, sorghum, dry beans) and
cool-season (pea, oats, spring barley, sugar beet, potato) — move their sowing window by a
spring temperature trigger and, never earlier, by the crop's last spring frost, and their
maturity by thermal time from sowing (sugar beet keeps its provisional harvest campaign); see
`warm_season_calendar` and `cool_season_calendar`.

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
# Warm-season spring crops: spring-warming and late-frost sowing, thermal time from sowing.
WARM_METHOD = "warm_season_thermal_time"
# Cool-season spring crops: same sowing construction with early-spring triggers; maturity by
# thermal time from sowing, except sugar beet, which keeps its provisional harvest campaign.
COOL_METHOD = "cool_season_thermal_time"
SPRING_METHODS = (WARM_METHOD, COOL_METHOD)
CAMPAIGN = "provisional_campaign"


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
    """Cumulative thermal time and autumn dormancy per usable year at one temperature offset.

    Thermal time is Σ max(0, min(Tmean + offset, cap) − base); without `cap_c` there is no
    upper cut-off.
    """

    def __init__(
        self,
        series: agroclimate.Series,
        years: list[int],
        offset_c: float,
        base_c: float,
        cap_c: float | None = None,
        indicators: dict | None = None,
    ):
        self.series, self.offset = series, offset_c
        self.years = years
        self.cumulative: dict[int, list[float]] = {}
        self.dormancy: dict[int, int | None] = {}
        self.autumn_frost: dict[int, int | None] = {}
        # Dormancy and autumn frost do not depend on the base temperature; `indicators` lets
        # several Climates at the same offset share them (keyed by year).
        indicators = {} if indicators is None else indicators
        for year in years:
            a = series.index(date(year, 1, 1))
            n = 366 if isleap(year) else 365
            total, cumulative = 0.0, []
            for value in series.tmean[a : a + n]:
                temperature = value + offset_c
                if cap_c is not None:
                    temperature = min(temperature, cap_c)
                total += max(0.0, temperature - base_c)
                cumulative.append(total)
            self.cumulative[year] = cumulative
            if year not in indicators:
                row = agroclimate.year_indicators(series, year, offset_c)
                indicators[year] = (row["autumn_t5_doy"], row["first_autumn_frost_doy"])
            self.dormancy[year], self.autumn_frost[year] = indicators[year]

    def _year(self, year: int, field: str) -> list[float]:
        a = self.series.index(date(year, 1, 1))
        n = 366 if isleap(year) else 365
        return [value + self.offset for value in getattr(self.series, field)[a : a + n]]

    def trigger(self, year: int, threshold_c: float) -> int | None:
        """First day (from the agroclimate spring-search start to its end) whose trailing
        running mean of daily mean temperature reaches `threshold_c`; None if never."""
        settings = agroclimate.load_config()["indicator_settings"]
        window = settings["running_mean_days"]["value"]
        start = doy_of(settings["spring_search"]["start"], year)
        end = doy_of(settings["spring_search"]["end"], year)
        tmean = self._year(year, "tmean")
        for doy in range(start, end + 1):
            values = tmean[max(0, doy - window) : doy]
            if sum(values) / len(values) >= threshold_c:
                return doy
        return None

    def last_frost(self, year: int, threshold_c: float) -> int:
        """Last day before 1 July with a minimum at or below `threshold_c` (0 if none)."""
        tmin = self._year(year, "tmin")
        july = doy_of("07-01", year)
        found = [doy for doy in range(1, july) if tmin[doy - 1] <= threshold_c]
        return found[-1] if found else 0

    def between(self, year: int, start_doy: int, end_doy: int) -> float:
        """Thermal time from the start of `start_doy` to the end of `end_doy`."""
        before = self.at(year, start_doy - 1) if start_doy > 1 else 0.0
        return self.at(year, end_doy) - before

    def reached_from(self, year: int, start_doy: int, requirement: float) -> int | None:
        """First day on which the thermal time counted from `start_doy` reaches `requirement`."""
        before = self.at(year, start_doy - 1) if start_doy > 1 else 0.0
        return self.reached(year, before + requirement)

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


def crop_thermal_parameters(config: dict, crop_id: str) -> tuple[float, float | None]:
    """(base temperature, upper cut-off or None) for a spring crop.

    A crop without a base temperature (sugar beet: no thermal-time anchor) gets 0 °C; its
    Climate then only serves the sowing trigger and the frost dates, which do not depend on it.
    """
    params = config["crop_parameters"][crop_id]
    cap = params.get("upper_cutoff_c")
    base = params.get("base_temperature_c")
    return (base["value"] if base else 0.0), (cap["value"] if cap else None)


def harvest_anchor(config: dict, crop_id: str) -> str:
    """'thermal_time_from_sowing', or 'provisional_campaign' for a crop whose harvest window is
    kept as in the provisional calendar (sugar beet)."""
    spec = config["crop_parameters"][crop_id].get("harvest_anchor")
    return spec["value"] if spec else "thermal_time_from_sowing"


def seedling_frost_threshold(crop: dict) -> float | None:
    """The crop's existing seedling-frost threshold, or None without such a rule (oats)."""
    spec = (crop.get("hazards") or {}).get("seedling_frost")
    return spec["tmin_c"] if spec else None


def sowing_midpoint(crop: dict) -> int:
    """Middle of the optimal sowing window (day of year in the reference year)."""
    return round((doy_of(crop["sowing"]["start"]) + doy_of(crop["sowing"]["optimal_end"])) / 2)


def _clamp_shift(value: float, edges: dict) -> int:
    return int(round(value - min(max(value, edges["p10"]), edges["p90"])))


def median_late(dates: list[int | None]) -> float | None:
    """Median day of year where a year that never reaches the date counts as later than any
    date; None when the median year does not reach it."""
    if not dates:
        return None
    ordered = sorted(dates, key=lambda d: (d is None, d or 0))
    n = len(ordered)
    middle = ordered[(n - 1) // 2 : n // 2 + 1]
    if any(d is None for d in middle):
        return None
    return float(statistics.median(middle))


def minimum_maturity(crop: dict, base_c: float, cap_c: float | None) -> float | None:
    """The crop's existing minimum maturity thermal time, if its rules state one with the same
    base and cut-off (today only the maize `maturity` hazard: 1,400 °C·day above 10 °C, capped
    at 30 °C). It stands for the earliest-maturing varieties; None when no such rule exists."""
    spec = (crop.get("hazards") or {}).get("maturity")
    if not spec or spec.get("gdd_base_c") != base_c or spec.get("gdd_cap_c") != cap_c:
        return None
    return float(spec["gdd_required"])


def _maturity_share(climate: Climate, start: int, requirement: float) -> int:
    """Years in which `requirement`, counted from `start`, is reached before the first
    autumn frost (≤ 0 °C on or after 1 July)."""
    in_time = 0
    for year in climate.years:
        reached = climate.reached_from(year, start, requirement)
        frost = climate.autumn_frost[year]
        if reached is not None and (frost is None or reached < frost):
            in_time += 1
    return in_time


def _warm_season_shifts(
    crop: dict, climate: Climate, entry: dict, trigger_c: float, frost_c: float | None, requirement: float | None
) -> dict:
    """Sowing and maturity shifts (days) of one spring crop in one climate variant.

    `frost_c` None: no seedling-frost rule, only the temperature trigger moves sowing.
    `requirement` None: no maturity anchor, the harvest window is not moved.
    """
    result = {"missing": [], "sow_shift": None, "harvest_shift": None, "warming": None, "late_frost": None}
    trigger = median_date([climate.trigger(y, trigger_c) for y in climate.years])
    if trigger is None:
        result["missing"].append("sowing trigger")
        return result
    warming = _clamp_shift(trigger, entry["sowing_trigger"]["envelope"])
    late_frost = None
    if frost_c is not None:
        frost = float(statistics.median(climate.last_frost(y, frost_c) for y in climate.years))
        late_frost = _clamp_shift(frost, entry["late_frost"]["envelope"])
    sow_shift = warming if late_frost is None else max(warming, late_frost)
    result.update({"sow_shift": sow_shift, "warming": warming, "late_frost": late_frost})
    if requirement is None:
        result["harvest_shift"] = 0
        return result
    start = sowing_midpoint(crop) + sow_shift
    reached = median_late([climate.reached_from(y, start, requirement) for y in climate.years])
    if reached is None:
        result["missing"].append("maturity")
        return result
    result["harvest_shift"] = _clamp_shift(reached, entry["harvest_start"]["envelope"])
    return result


def warm_season_calendar(
    crop: dict, climates: dict[str, Climate], baseline: dict, config: dict, previous: dict | None = None
) -> dict:
    """Adjusted calendar fields and evidence for one warm-season spring crop at one point.

    Maturity (the start of the harvest window) follows thermal time from the adapted sowing
    midpoint; the harvest window keeps its southern length. The southern variety's maturity
    requirement is used unless it would mature before the first autumn frost in fewer than
    half of the years and the crop has a stated minimum (earliest-variety) requirement, which
    is then used instead. A crop is unsuitable when it cannot be sown (spring never warm
    enough) or, where a minimum exists, when even that cannot mature before the frost. Without
    a minimum, a short season gives a warning, not an exclusion: earlier varieties than the
    southern one may still fit, and no sourced value says by how much.
    """
    entry = baseline["crops"][crop["id"]]
    params = config["crop_parameters"][crop["id"]]
    trigger_c = params["sowing_trigger_c"]["value"]
    frost_c = crop["hazards"]["seedling_frost"]["tmin_c"]
    base_c, cap_c = crop_thermal_parameters(config, crop["id"])
    rule = config["methods"][WARM_METHOD]["maturity_before_autumn_frost"]
    south_requirement = entry["harvest_start"]["requirement"]
    floor = minimum_maturity(crop, base_c, cap_c)
    climate = climates["central"]
    years = len(climate.years)

    requirement, variety = south_requirement, "southern"
    probe = _warm_season_shifts(crop, climate, entry, trigger_c, frost_c, south_requirement)
    in_time = 0
    if probe["sow_shift"] is not None:
        in_time = _maturity_share(climate, sowing_midpoint(crop) + probe["sow_shift"], south_requirement)
        if floor is not None and floor < south_requirement and in_time / years < rule["min_share_of_years"]:
            requirement, variety = floor, "earliest"
    central = _warm_season_shifts(crop, climate, entry, trigger_c, frost_c, requirement)
    if central["sow_shift"] is not None and variety == "earliest":
        in_time = _maturity_share(climate, sowing_midpoint(crop) + central["sow_shift"], requirement)
    share = in_time / years if years else 0.0

    missing = central["missing"]
    sowing, harvest = dict(crop["sowing"]), dict(crop["harvest"])
    shifts, ranges = {}, {}
    if not missing:
        for key in SOWING_KEYS:
            shifts[f"sowing_{key}"] = central["sow_shift"]
            sowing[key] = month_day_of(doy_of(crop["sowing"][key]) + central["sow_shift"])
        for key in HARVEST_KEYS:  # the window keeps its southern length after maturity
            shifts[f"harvest_{key}"] = central["harvest_shift"]
            harvest[key] = month_day_of(doy_of(crop["harvest"][key]) + central["harvest_shift"])
        variants = [
            _warm_season_shifts(crop, climates[n], entry, trigger_c, frost_c, requirement)
            for n in ("low", "high") if n in climates
        ]
        variants = [v for v in variants if not v["missing"]]
        if variants:
            sow = [v["sow_shift"] for v in variants] + [central["sow_shift"]]
            har = [v["harvest_shift"] for v in variants] + [central["harvest_shift"]]
            for key in SOWING_KEYS:
                ranges[f"sowing_{key}"] = [min(sow), max(sow)]
            for key in HARVEST_KEYS:
                ranges[f"harvest_{key}"] = [min(har), max(har)]

    unsuitable = warning = None
    if "sowing trigger" in missing:
        unsuitable = (
            f"{crop['name']} is climatically unsuitable here: in more than a third of the past {years} years the "
            f"spring does not warm to its sowing temperature ({trigger_c:g} °C, 5-day mean) before July "
            "(thermal-time estimate)."
        )
    elif floor is not None and (missing or share < rule["min_share_of_years"]):
        unsuitable = (
            f"{crop['name']} is climatically unsuitable here: even an early-maturing variety would reach maturity "
            f"before the first autumn frost in only {in_time} of {years} past years (thermal-time estimate)."
        )
    elif floor is None and in_time == 0:
        # Without a stated minimum, exclude only when the southern variety would not have
        # matured before the frost in any past year: an earlier variety would then need a far
        # shorter season than anything this model can support.
        unsuitable = (
            f"{crop['name']} is climatically unsuitable here: the variety assumed by the provisional southern "
            f"calendar would not have reached maturity before the first autumn frost in any of the past {years} "
            "years (thermal-time estimate)."
        )
    elif floor is None and (missing or share < rule["min_share_of_years"]):
        warning = (
            f"{crop['name']}: the variety assumed by the provisional southern calendar would reach maturity before "
            f"the first autumn frost in only {in_time} of {years} past years here; an earlier-maturing variety "
            "would be needed, and whether one fits is not known to this model (thermal-time estimate)."
        )
    if missing:
        # No consistent adapted window: keep the calendar the engine used before (southern
        # dates in the rule boxes, provisional band shifts elsewhere), never a mixed one.
        fallback = previous or crop
        sowing, harvest, shifts, ranges = dict(fallback["sowing"]), dict(fallback["harvest"]), {}, {}
    cited = [i for section in params.values() for i in section.get("source_ids", [])]
    return {
        "sowing": sowing,
        "harvest": harvest,
        "evidence": {
            "method": WARM_METHOD,
            "base_temperature_c": base_c,
            "upper_cutoff_c": cap_c,
            "sowing_trigger_c": trigger_c,
            "late_frost_threshold_c": frost_c,
            "maturity_requirement": requirement,
            "variety": variety,
            "minimum_maturity_requirement": floor,
            "basis": "model_assumption",
            "baseline_status": "provisional",
            "baseline": {"sowing": dict(crop["sowing"]), "harvest": dict(crop["harvest"])},
            "shift_days": shifts,
            "shift_range_days": ranges,
            "sowing_shift_components": (
                {} if missing else {"warming": central["warming"], "late_frost": central["late_frost"]}
            ),
            "not_computed": missing,
            "maturity_before_autumn_frost_share": round(share, 3),
            "source_ids": list(dict.fromkeys(method_source_ids(config, WARM_METHOD) + cited)),
        },
        "unsuitable": unsuitable,
        "warning": warning,
    }


def cool_season_calendar(
    crop: dict, climates: dict[str, Climate], baseline: dict, config: dict, previous: dict | None = None
) -> dict:
    """Adjusted calendar fields and evidence for one cool-season spring crop at one point.

    Sowing: as for warm-season crops (early-spring temperature trigger; never earlier than the
    shift of the last spring frost at the crop's existing seedling-frost threshold; oats have
    none). Pea, oats, spring barley and potato: maturity (harvest-window start) by thermal time
    from the adapted sowing midpoint, window kept at its southern length, and the warm-season
    rules for crops without a stated minimum maturity (warning when the southern variety matures
    before the autumn frost in fewer than half of the years, exclusion when in none). Sugar
    beet: no maturity stage; its provisional harvest campaign is kept, and a season shorter than
    its minimum vegetation period gives a warning.
    """
    entry = baseline["crops"][crop["id"]]
    params = config["crop_parameters"][crop["id"]]
    trigger_c = params["sowing_trigger_c"]["value"]
    frost_c = seedling_frost_threshold(crop)
    base_c, cap_c = crop_thermal_parameters(config, crop["id"])
    campaign = harvest_anchor(config, crop["id"]) == CAMPAIGN
    rule = config["methods"][COOL_METHOD]["maturity_before_autumn_frost"]
    requirement = None if campaign else entry["harvest_start"]["requirement"]
    climate = climates["central"]
    years = len(climate.years)

    central = _warm_season_shifts(crop, climate, entry, trigger_c, frost_c, requirement)
    missing = list(central["missing"])
    in_time, share, vegetation_days, minimum_days = 0, None, None, None
    if central["sow_shift"] is not None:
        start = sowing_midpoint(crop) + central["sow_shift"]
        if campaign:
            minimum_days = params["minimum_vegetation_days"]["value"]
            vegetation_days = doy_of(crop["harvest"]["end"]) - start
            if doy_of(crop["sowing"]["latest"]) + central["sow_shift"] >= doy_of(crop["harvest"]["start"]):
                missing.append("sowing before harvest")
        else:
            in_time = _maturity_share(climate, start, requirement)
            share = in_time / years if years else 0.0

    sowing, harvest = dict(crop["sowing"]), dict(crop["harvest"])
    shifts, ranges = {}, {}
    if not missing:
        for key in SOWING_KEYS:
            shifts[f"sowing_{key}"] = central["sow_shift"]
            sowing[key] = month_day_of(doy_of(crop["sowing"][key]) + central["sow_shift"])
        for key in HARVEST_KEYS:  # the window keeps its southern length (sugar beet: its dates)
            shifts[f"harvest_{key}"] = central["harvest_shift"]
            harvest[key] = month_day_of(doy_of(crop["harvest"][key]) + central["harvest_shift"])
        variants = [
            _warm_season_shifts(crop, climates[n], entry, trigger_c, frost_c, requirement)
            for n in ("low", "high") if n in climates
        ]
        variants = [v for v in variants if not v["missing"]]
        if variants:
            sow = [v["sow_shift"] for v in variants] + [central["sow_shift"]]
            har = [v["harvest_shift"] for v in variants] + [central["harvest_shift"]]
            for key in SOWING_KEYS:
                ranges[f"sowing_{key}"] = [min(sow), max(sow)]
            for key in HARVEST_KEYS:
                ranges[f"harvest_{key}"] = [min(har), max(har)]

    # Season past the autumn frost (thermal-anchor crops). The window keeps its southern length
    # after maturity; the evaluator replays each season up to the window's midpoint. Where that
    # midpoint falls after the median first autumn frost (≤ 0 °C), the replayed season runs past
    # the frost that ends foliage growth in a typical year, and the late part of the window has
    # no basis (lifting depends on weather and soil freezing, which are not modelled). No date is
    # cut: the dates stay, are flagged, and the season is treated as not established.
    frost_median = harvest_midpoint = None
    beyond_frost = False
    if not missing and not campaign:
        frost_median = median_late([climate.autumn_frost[y] for y in climate.years])
        harvest_midpoint = (doy_of(harvest["start"]) + doy_of(harvest["end"])) / 2
        beyond_frost = frost_median is not None and harvest_midpoint > frost_median

    unsuitable = warning = None
    if "sowing trigger" in missing:
        unsuitable = (
            f"{crop['name']} is climatically unsuitable here: in more than a third of the past {years} years the "
            f"spring does not warm to its sowing temperature ({trigger_c:g} °C, 5-day mean) before July "
            "(thermal-time estimate)."
        )
    elif "sowing before harvest" in missing:
        unsuitable = (
            f"{crop['name']} is climatically unsuitable here: the spring warms so late that its sowing window would "
            "reach the start of its harvest window (thermal-time estimate)."
        )
    elif campaign and vegetation_days < minimum_days:
        warning = (
            f"{crop['name']}: from the middle of its adapted sowing window to the end of the provisional harvest "
            f"window there are only {vegetation_days} days here, fewer than the {minimum_days}-day minimum vegetation "
            "period given for the crop; whether it reaches a worthwhile yield is not known to this model "
            "(thermal-time estimate)."
        )
    elif not campaign and in_time == 0:
        unsuitable = (
            f"{crop['name']} is climatically unsuitable here: the variety assumed by the provisional southern "
            f"calendar would not have reached maturity before the first autumn frost in any of the past {years} "
            "years (thermal-time estimate)."
        )
    elif not campaign and (missing or share < rule["min_share_of_years"]):
        warning = (
            f"{crop['name']}: the variety assumed by the provisional southern calendar would reach maturity before "
            f"the first autumn frost in only {in_time} of {years} past years here; an earlier-maturing variety "
            "would be needed, and whether one fits is not known to this model (thermal-time estimate)."
        )
    elif beyond_frost:
        warning = (
            f"{crop['name']}: the variety assumed by the provisional southern calendar would mature here only around "
            f"{harvest['start']} (month-day), close to the usual first autumn frost ({month_day_of(int(frost_median))}), "
            f"and its harvest window ({harvest['start']} to {harvest['end']}) runs well past that frost; a realistic "
            "harvest window and a complete season are not established by this model, and earlier-maturing varieties "
            "are normally grown in such climates (thermal-time estimate)."
        )
    if missing:
        # No consistent adapted window: keep the calendar the engine used before.
        fallback = previous or crop
        sowing, harvest, shifts, ranges = dict(fallback["sowing"]), dict(fallback["harvest"]), {}, {}
    cited = [i for section in params.values() for i in section.get("source_ids", [])]
    return {
        "sowing": sowing,
        "harvest": harvest,
        "evidence": {
            "method": COOL_METHOD,
            "base_temperature_c": None if campaign else base_c,
            "upper_cutoff_c": cap_c,
            "sowing_trigger_c": trigger_c,
            "late_frost_threshold_c": frost_c,
            "harvest_anchor": CAMPAIGN if campaign else "thermal_time_from_sowing",
            "maturity_requirement": requirement,
            "variety": None if campaign else "southern",
            "basis": "model_assumption",
            "baseline_status": "provisional",
            "baseline": {"sowing": dict(crop["sowing"]), "harvest": dict(crop["harvest"])},
            "shift_days": shifts,
            "shift_range_days": ranges,
            "sowing_shift_components": (
                {} if missing else {"warming": central["warming"], "late_frost": central["late_frost"]}
            ),
            "not_computed": missing,
            "maturity_before_autumn_frost_share": None if share is None else round(share, 3),
            "vegetation_days": vegetation_days,
            "minimum_vegetation_days": minimum_days,
            "median_first_autumn_frost": None if frost_median is None else month_day_of(int(frost_median)),
            "harvest_window_beyond_autumn_frost": beyond_frost,
            "source_ids": list(dict.fromkeys(method_source_ids(config, COOL_METHOD) + cited)),
        },
        "unsuitable": unsuitable,
        "warning": warning,
    }


def _climates(
    environment: dict, profile: dict, base_c: float, cap_c: float | None = None, cache: dict | None = None
) -> dict[str, Climate] | None:
    """The point's Climates (central and lapse-range variants) for one base and cut-off.

    `cache` (one dict per request) keeps the parsed series, usable years and per-offset
    dormancy/frost dates, so several crops with different bases do not recompute them.
    """
    cache = {} if cache is None else cache
    if "series" not in cache:
        latitude = (environment.get("location") or {}).get("latitude")
        cache["series"] = agroclimate.parse_series(environment, float(latitude) if latitude is not None else 45.0)
        cache["years"] = agroclimate.usable_years(cache["series"])[0] if cache["series"] is not None else []
    series, years = cache["series"], cache["years"]
    if series is None:
        return None
    offsets = (profile.get("elevation") or {}).get("temperature_offset_c")
    names = {"central": 0.0} if offsets is None else {n: offsets[n] for n in ("central", "low", "high")}
    shared = cache.setdefault("indicators", {})
    return {
        name: Climate(series, years, offset, base_c, cap_c, shared.setdefault(offset, {}))
        for name, offset in names.items()
    }


def _spring_assumption(method: str, crops: list[dict], config: dict) -> str:
    """The assumption line for one spring method's crops at this location."""
    names_text = ", ".join(sorted(c["name"].lower() for c in crops))
    moved_here = any(s for c in crops for s in c["regional_calendar"]["shift_days"].values())
    if method == WARM_METHOD:
        text = (
            f"Sowing windows for {names_text} are adapted to this location's spring warming and late frosts, "
            "and harvest windows to thermal time from sowing (crop-specific base temperatures), relative to "
            "the provisional southern calendars"
            if moved_here
            else f"Sowing and harvest windows for {names_text} were compared with this location's spring "
            "warming, late frosts and thermal time from sowing (crop-specific base temperatures) and match "
            "the provisional southern calendars"
        )
    else:
        kept = sorted(c["name"].lower() for c in crops if harvest_anchor(config, c["id"]) == CAMPAIGN)
        except_text = f" (except {', '.join(kept)}, whose provisional harvest campaign is kept)" if kept else ""
        text = (
            f"Sowing windows for {names_text} are adapted to this location's early-spring warming and late frosts, "
            f"and harvest windows{except_text} to thermal time from sowing (crop-specific base temperatures), "
            "relative to the provisional southern calendars"
            if moved_here
            else f"Sowing and harvest windows for {names_text} were compared with this location's early-spring "
            "warming, late frosts and thermal time from sowing (crop-specific base temperatures) and match the "
            "provisional southern calendars"
        )
    return text + "; a model assumption, not a validated regional calendar."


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
        climates_by_base: dict[tuple[float, float | None], dict[str, Climate] | None] = {}
        request_cache: dict = {}

        def climates_for(base_c: float, cap_c: float | None = None) -> dict[str, Climate] | None:
            if (base_c, cap_c) not in climates_by_base:
                climates_by_base[(base_c, cap_c)] = _climates(environment, profile, base_c, cap_c, request_cache)
            return climates_by_base[(base_c, cap_c)]

        for method in dict.fromkeys(targets.values()):
            if method not in WINTER_METHODS:
                continue
            method_crops = [c for c, m in targets.items() if m == method and c in by_id]
            if not method_crops:
                continue
            base_c = config["methods"][method]["base_temperature_c"]["value"]
            climates = climates_for(base_c)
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
        elevation_unknown = bool(
            {"point_elevation_unknown", "cell_elevation_unknown"} & set(profile.get("uncertainty") or [])
        )
        for method, calendar_for in ((WARM_METHOD, warm_season_calendar), (COOL_METHOD, cool_season_calendar)):
            spring = [c for c, m in targets.items() if m == method and c in by_id]
            for crop_id in spring:
                climates = climates_for(*crop_thermal_parameters(config, crop_id))
                if climates is None or not climates["central"].years:
                    return rules
                crop = by_id[crop_id]
                result = calendar_for(south[crop_id], climates, baseline, config, previous=copy.deepcopy(crop))
                crop["sowing"], crop["harvest"] = result["sowing"], result["harvest"]
                crop["regional_calendar"] = result["evidence"]
                evidence.append(result["evidence"])
                if result["unsuitable"] and elevation_unknown:
                    # Grid-cell temperatures can be far off the field's (hundreds of metres in
                    # hills and basins): never exclude a crop on them, warn instead.
                    crop["climate_warning"] = (
                        result["unsuitable"]
                        + " The field elevation is unknown, so this was estimated at the NASA POWER grid cell's "
                        "elevation and is shown as a warning, not an exclusion."
                    )
                    crop["regional_calendar"]["exclusion_withheld"] = "field elevation unknown"
                elif result["unsuitable"]:
                    crop["climate_unsuitable"] = result["unsuitable"]
                if result["warning"]:
                    crop["climate_warning"] = result["warning"]
                if crop.get("climate_warning"):
                    # The model cannot establish that this crop completes its season here
                    # (maturity before the autumn frost; for sugar beet, its minimum vegetation
                    # period). The evaluator then reports the criteria that assume a completed
                    # season (climate, productivity) as unknown instead of scoring the window.
                    evidence_row = crop["regional_calendar"]
                    crop["maturity_unestablished"] = {
                        "maturity_before_autumn_frost_share": evidence_row["maturity_before_autumn_frost_share"],
                        "years": len(climates["central"].years),
                    }
                    if evidence_row.get("harvest_window_beyond_autumn_frost") and not crop.get("climate_unsuitable"):
                        crop["maturity_unestablished"]["harvest_window_beyond_autumn_frost"] = {
                            "harvest_window": [crop["harvest"]["start"], crop["harvest"]["end"]],
                            "median_first_autumn_frost": evidence_row["median_first_autumn_frost"],
                        }
                    if evidence_row.get("vegetation_days") is not None:
                        crop["maturity_unestablished"]["vegetation_days"] = evidence_row["vegetation_days"]
                        crop["maturity_unestablished"]["minimum_vegetation_days"] = evidence_row["minimum_vegetation_days"]
            if spring:
                assumptions.append(_spring_assumption(method, [by_id[c] for c in spring], config))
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
