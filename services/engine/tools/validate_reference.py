"""Compare CropPilot's regional calendars with the independent reference dataset (Romania).

Offline and deterministic: it reads `validation/agronomic_reference_ro.json` and the checked-in
17-point NASA POWER fixture (`tests/fixtures/agroclimate_points.json.gz`), computes each point's
calendars with the engine's own code (`apply_regional_calendars`, the same call path as
`pipeline._recommend_mode`) and compares them with the records as `docs/agriculture.md` describes.
No agronomic formula is re-implemented here; year-specific context uses the engine's `Climate`
methods. Nothing is downloaded.

    cd services/engine
    .venv/Scripts/python tools/validate_reference.py           # print a summary
    .venv/Scripts/python tools/validate_reference.py --write   # rewrite validation/comparison_results.json

The output is a set of per-record comparisons, not an accuracy score. Calendar windows are
multi-year medians; a single trial season compared with them is context, not a prediction error.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import sys
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ENGINE))

from fieldshift.evaluator.agroclimate import agroclimate_profile  # noqa: E402
from fieldshift.evaluator.regional_calendars import (  # noqa: E402
    CAMPAIGN,
    Climate,
    _climates,
    apply_regional_calendars,
    crop_thermal_parameters,
    doy_of,
    harvest_anchor,
    implemented_crops,
    load_baseline,
    load_config,
    month_day_of,
    seedling_frost_threshold,
)
from fieldshift.evaluator.rules import _read, load_provisional_romania_rules, load_rules  # noqa: E402

DATASET = ENGINE / "validation" / "agronomic_reference_ro.json"
RESULTS = ENGINE / "validation" / "comparison_results.json"
POINTS = ENGINE / "tests" / "fixtures" / "agroclimate_points.json.gz"

WINTER_SOWN = {"winter_wheat", "winter_barley", "triticale", "winter_rye", "winter_rapeseed"}

# How each reference site relates to the fixture point named by the record. Only Turda's
# coordinates are printed by its source; elsewhere the distance is not known and the point is
# a proximity reference, never the same site.
SITE_MATCH = {
    "turda": "Fixture point coincides with the Turda weather-station coordinates printed by the source (46.58 N, 23.78 E).",
    "brasov": "Same city (INCDCSZ Brașov); station coordinates not printed by the source.",
    "timisoara": "Same city (university didactic farm); station coordinates not printed by the source.",
    "cluj_napoca": "Proximity only: Jucu lies outside Cluj-Napoca; distance and elevation of the site not printed by the source.",
    "oradea": "Proximity only: Inand (Cefa commune) lies south-west of Oradea; site coordinates not printed by the source.",
    "fundulea": "Proximity only: Moara Domnească (Ilfov) is a different station on the same plain; distance not printed by the source.",
    "baragan_fixture": "Proximity only: the Brăila farm is in the same plain but not at the fixture point; distance not printed by the source.",
    "adamclisi": "Proximity only: Beidaud (Tulcea) is in northern Dobrogea, not at Adamclisi.",
    "targu_mures": "Same city (Târgu Mureș); exact site not printed.",
}


# ---------------------------------------------------------------- inputs


def load_dataset(path: Path = DATASET) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _points() -> dict:
    payload = json.loads(gzip.decompress(POINTS.read_bytes()))
    return {point["key"]: point for point in payload["points"]}


def _environment(key: str) -> dict:
    """The fixture point as the engine's environment (same shape as the regional tests)."""
    point = _points()[key]
    start = date.fromisoformat(point["start"])
    daily = [
        {"date": (start + timedelta(days=i)).isoformat(), **{f: point[f][i] for f in ("tmin", "tmax", "tmean", "precip", "et0")}}
        for i in range(point["days"])
    ]
    static = {"elevation_m": point["cell_elevation_m"], "point_elevation_m": point["point_elevation_m"]}
    if point["slope_pct"] is not None:
        static["slope_pct"] = point["slope_pct"]
    location = {"latitude": point["latitude"], "longitude": point["longitude"]}
    return {"daily": daily, "static": static, "location": location, "sources": [{"id": "nasa-power"}]}


@lru_cache(maxsize=None)
def model_point(key: str) -> dict:
    """Profile, adapted rules and per-base Climates for one fixture point (cached)."""
    env = _environment(key)
    location = env["location"]
    profile = agroclimate_profile(env, location)
    rules = load_rules(location)
    if not rules.get("crops"):
        rules = load_provisional_romania_rules(location, env)
    adapted = apply_regional_calendars(rules, env, profile)
    return {"env": env, "profile": profile, "before": rules, "adapted": adapted, "cache": {}}


def _crop(rules: dict, crop_id: str) -> dict | None:
    return next((c for c in rules.get("crops") or [] if c.get("id") == crop_id), None)


@lru_cache(maxsize=1)
def _south() -> dict:
    return {c["id"]: c for c in _read("ro_south.json")["crops"]}


def _climate(key: str, crop_id: str):
    point = model_point(key)
    config = load_config()
    if crop_id in config.get("crop_parameters", {}):
        base_c, cap_c = crop_thermal_parameters(config, crop_id)
    else:  # winter crops: the method's base temperature (as apply_regional_calendars does)
        method = implemented_crops(config)[crop_id]
        base_c, cap_c = config["methods"][method]["base_temperature_c"]["value"], None
    climates = _climates(point["env"], point["profile"], base_c, cap_c, point["cache"])
    return None if climates is None else climates["central"]


# ---------------------------------------------------------------- date arithmetic


def _doy(month_day: str) -> int:
    return doy_of(month_day)


def date_vs_window(day: str, start: str, end: str) -> dict:
    """Signed distance of one date to a window: 0 inside; negative = observation before the
    window (model later), positive = observation after it (model earlier)."""
    d, a, b = _doy(day), _doy(start), _doy(end)
    offset = 0 if a <= d <= b else (d - a if d < a else d - b)
    return {"inside": offset == 0, "days_outside": offset, "direction": _direction(offset)}


def range_vs_window(first: str, last: str, start: str, end: str) -> dict:
    """Overlap (days) of an observed or recommended range with a model window; when they do not
    overlap, the signed gap as in `date_vs_window`."""
    c, e, a, b = _doy(first), _doy(last), _doy(start), _doy(end)
    overlap = max(0, min(b, e) - max(a, c) + 1)
    offset = 0 if overlap else (e - a if e < a else c - b)
    return {
        "overlap_days": overlap,
        "range_days": e - c + 1,
        "range_inside_window": a <= c and e <= b,
        "days_outside": offset,
        "direction": _direction(offset),
    }


def _direction(offset: int) -> str:
    return "inside" if offset == 0 else ("model_later" if offset < 0 else "model_earlier")


def _compare(kind: str, values: dict, window: tuple[str, str]) -> dict:
    if "date" in values:
        return {"kind": kind, **date_vs_window(values["date"], *window)}
    return {"kind": kind, **range_vs_window(values["start"], values["end"], *window)}


# ---------------------------------------------------------------- observations from records


def observations(record: dict) -> tuple[list[dict], list[str]]:
    """Comparable statements in a record as {target, test, values, year}; plus reasons for
    parts that cannot be compared. `target` is the model window: sowing_full (start→latest),
    sowing_optimal (start→optimal_end) or harvest (start→end)."""
    kind, value = record["evidence_kind"], record["value"]
    found, skipped = [], []
    if kind == "trial_sowing_dates":
        for event in value.get("events", []):
            year = event.get("year")
            if year is None and event.get("season"):  # "2023-2024": sown in autumn 2023
                year = int(event["season"][:4])
            if "dates" in event:
                found += [{"target": "sowing_full", "values": {"date": d}, "year": year} for d in event["dates"]]
            elif "decade" in event:
                first, last = event["decade"].split("..")
                found.append({"target": "sowing_full", "values": {"start": first, "end": last}, "year": year,
                              "season": event.get("season")})
            elif "planted" in event:
                found.append({"target": "sowing_full", "values": {"date": event["planted"]}, "year": year})
                found.append({"target": "harvest", "values": {"date": event["harvested"]}, "year": year,
                              "planted": event["planted"]})
            else:
                skipped.append(f"{event.get('season', year)}: date given only as text ({event.get('approximate')!r}); not converted")
        if not value.get("events") and "range" in value:
            found.append({"target": "sowing_full", "values": value["range"], "year": None})
    elif kind == "trial_best_sowing":
        best = value["best"]
        values = {"date": best["date"]} if "date" in best else {"start": best["start"], "end": best["end"]}
        found.append({"target": "sowing_optimal", "values": values, "year": None, "tested": value.get("tested")})
    elif kind == "recommended_window":
        values = {"date": value["date"]} if "date" in value else (
            {"start": value["start"], "end": value["end"]} if "start" in value else None
        )
        if values is None:
            skipped.append("recommendation is split by region without a location")
        else:
            found.append({"target": "sowing_optimal", "values": values, "year": None})
    elif kind == "trial_harvest_dates":
        for event in value.get("events", []):
            for pair in event.get("pairs", []):
                found.append({"target": "harvest", "values": {"date": pair["harvested"]}, "year": event.get("year"),
                              "planted": pair["sown"]})
    elif kind == "trial_phenology":
        skipped.append("phenological stage (flowering) has no CropPilot output")
    return found, skipped


# ---------------------------------------------------------------- model windows and context


def _window(crop: dict, target: str) -> tuple[str, str]:
    if target == "harvest":
        return crop["harvest"]["start"], crop["harvest"]["end"]
    return crop["sowing"]["start"], crop["sowing"]["latest" if target == "sowing_full" else "optimal_end"]


def _shifted(window: tuple[str, str], days: int) -> tuple[str, str]:
    return tuple(month_day_of(_doy(d) + days) for d in window)


def _lapse_robust(observation: dict, crop: dict, south: dict, kind: str) -> dict | None:
    """Does the comparison outcome hold across the model's lapse-rate shift range? The
    southern window moved by each end of `shift_range_days` (as the engine does)."""
    evidence = crop.get("regional_calendar") or {}
    prefix = "harvest_start" if observation["target"] == "harvest" else "sowing_start"
    span = (evidence.get("shift_range_days") or {}).get(prefix)
    if not span:
        return None
    base = _window(south, observation["target"])
    outcomes = [_compare(kind, observation["values"], _shifted(base, s)) for s in span]
    key = "inside" if "inside" in outcomes[0] else "overlap_days"
    return {
        "shift_range_days": span,
        "outcome_at_range_ends": [o[key] if key == "inside" else o["overlap_days"] > 0 for o in outcomes],
    }


def year_context(key: str, crop_id: str, year: int | None) -> dict | None:
    """The observation year's weather at the point versus its usual climate (engine Climate)."""
    climate = _climate(key, crop_id)
    if climate is None or year is None:
        return None
    if year not in climate.years:
        return {"year": year, "available": False, "reason": "year outside the fixture's usable climate years"}
    config = load_config()
    if crop_id in WINTER_SOWN:
        dormancy = climate.dormancy.get(year)
        usual = [climate.dormancy[y] for y in climate.years if climate.dormancy[y] is not None]
        return {
            "year": year,
            "available": True,
            "indicator": "end of autumn growth (5-day mean last ≥ 5 °C), elevation-corrected",
            "this_year": None if dormancy is None else month_day_of(dormancy),
            "median": month_day_of(int(_median(usual))) if usual else None,
            "anomaly_days": None if dormancy is None or not usual else int(dormancy - _median(usual)),
        }
    params = config["crop_parameters"].get(crop_id, {})
    trigger_c = (params.get("sowing_trigger_c") or {}).get("value")
    if trigger_c is None:
        return None
    this = climate.trigger(year, trigger_c)
    usual = [d for d in (climate.trigger(y, trigger_c) for y in climate.years) if d is not None]
    row = {
        "year": year,
        "available": True,
        "indicator": f"sowing trigger ({trigger_c:g} °C, 5-day mean), elevation-corrected",
        "this_year": None if this is None else month_day_of(this),
        "median": month_day_of(int(_median(usual))) if usual else None,
        "anomaly_days": None if this is None or not usual else int(this - _median(usual)),
    }
    frost = seedling_frost_threshold(_south()[crop_id])
    if frost is not None:
        last = climate.last_frost(year, frost)
        row["last_spring_frost"] = {"threshold_c": frost, "this_year": month_day_of(last) if last else None}
    return row


def maturity_context(key: str, crop_id: str, year: int | None, planted: str) -> dict | None:
    """Day on which the model's maturity requirement (the southern variety's thermal time) is
    reached from the actual planting date in the observation year. Thermal-anchor crops only."""
    config = load_config()
    if harvest_anchor(config, crop_id) == CAMPAIGN:
        return {"available": False, "reason": "harvest is a provisional campaign, not a thermal maturity"}
    climate = _climate(key, crop_id)
    if climate is None or year not in climate.years:
        return {"available": False, "reason": "observation year outside the fixture's usable climate years"}
    requirement = load_baseline()["crops"][crop_id]["harvest_start"]["requirement"]
    base_c, cap_c = crop_thermal_parameters(config, crop_id)
    point = model_point(key)
    variants = _climates(point["env"], point["profile"], base_c, cap_c, point["cache"]) or {}
    # The historical replay uses the grid cell's temperatures without the elevation correction.
    variants["uncorrected_grid_cell"] = Climate(point["cache"]["series"], climate.years, 0.0, base_c, cap_c)

    def maturity(c: Climate) -> str | None:
        reached = c.reached_from(year, _doy(planted), requirement)
        return None if reached is None else month_day_of(reached)

    return {
        "available": True,
        "year": year,
        "planted": planted,
        "requirement_degree_days": round(requirement, 1),
        "base_temperature_c": base_c,
        "model_maturity": maturity(climate),
        "model_maturity_lapse_range": [maturity(variants[n]) for n in ("low", "high") if n in variants],
        "model_maturity_uncorrected_grid_cell": maturity(variants["uncorrected_grid_cell"]),
        "basis": "southern-variety thermal time from the actual planting date, observation-year weather, elevation-corrected",
    }


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    return ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2


def feasibility(crop: dict) -> dict:
    evidence = crop.get("regional_calendar") or {}
    return {
        "climate_unsuitable": bool(crop.get("climate_unsuitable")),
        "climate_warning": bool(crop.get("climate_warning")),
        "maturity_unestablished": bool(crop.get("maturity_unestablished")),
        "maturity_before_autumn_frost_share": evidence.get("maturity_before_autumn_frost_share"),
        "harvest_window_beyond_autumn_frost": evidence.get("harvest_window_beyond_autumn_frost"),
        "exclusion_withheld": evidence.get("exclusion_withheld"),
    }


# ---------------------------------------------------------------- per record


def _not_comparable(record: dict, reason: str) -> dict:
    return {**_head(record), "comparable": False, "reason": reason}


def _head(record: dict) -> dict:
    independent = record["independence"]["status"] == "independent"
    return {
        "record_id": record["id"],
        "crop": record["crop"],
        "region": record["region"],
        "evidence_kind": record["evidence_kind"],
        "nature": record["nature"],
        "independence": record["independence"]["status"],
        "role": "independent_validation" if independent else "consistency_check",
    }


def _basis(record: dict, obs: dict) -> str:
    if record["evidence_kind"] == "recommended_window":
        return "climatological: advisory window versus multi-year model window"
    if obs.get("year") is None:
        return "contextual: aggregated trial result versus multi-year model window"
    return "contextual: single season versus multi-year model window"


def compare_record(record: dict) -> dict:
    kind = record["evidence_kind"]
    if not record["nearest_model_points"]:
        precision = record["place"]["precision"]
        why = (
            "region- or national-level statement: not assignable to a model point"
            if precision in {"region", "national"}
            else "no fixture point at or near the site and no site coordinates in the source; "
            "running the engine there needs coordinates from a gazetteer and a new NASA POWER download (not done offline)"
        )
        return _not_comparable(record, why)
    if kind == "trial_phenology":
        return _not_comparable(record, "phenological stage (flowering) has no CropPilot output")

    rows = []
    for key in record["nearest_model_points"]:
        point = model_point(key)
        crop = _crop(point["adapted"], record["crop"])
        south = _south()[record["crop"]]
        if crop is None:
            rows.append({"point": key, "comparable": False, "reason": "crop absent from the rules used at this point"})
            continue
        base = {
            "point": key,
            "site_match": SITE_MATCH.get(key, "proximity reference; distance not known"),
            "elevation": {
                "cell_m": point["env"]["static"]["elevation_m"],
                "point_m": point["env"]["static"]["point_elevation_m"],
                "temperature_offset_c": (point["profile"].get("elevation") or {}).get("temperature_offset_c"),
            },
            "agroclimate_status": point["profile"].get("status"),
            "model": {"sowing": crop["sowing"], "harvest": crop["harvest"]},
            "southern": {"sowing": south["sowing"], "harvest": south["harvest"]},
            "shift_days": (crop.get("regional_calendar") or {}).get("shift_days"),
            "feasibility": feasibility(crop),
        }
        if kind == "observed_cultivation":
            rows.append({**base, "comparable": True, "comparisons": [], "basis":
                         "feasibility only: cultivation at a station is not proof of suitability at every field"})
            continue
        found, skipped = observations(record)
        comparisons = []
        for obs in found:
            window = _window(crop, obs["target"])
            item = {
                "target": obs["target"],
                "year": obs.get("year"),
                "observed": obs["values"],
                "basis": _basis(record, obs),
                "model_window": list(window),
                "model": _compare(kind, obs["values"], window),
                "southern_window": list(_window(south, obs["target"])),
                "southern": _compare(kind, obs["values"], _window(south, obs["target"])),
                "lapse_range": _lapse_robust(obs, crop, south, kind),
            }
            if obs.get("tested"):
                item["tested"] = obs["tested"]
            if obs["target"] != "harvest" and obs.get("year") is not None:
                item["year_context"] = year_context(key, record["crop"], obs["year"])
            if obs["target"] == "harvest":
                item["maturity_context"] = maturity_context(key, record["crop"], obs.get("year"), obs["planted"])
            comparisons.append(item)
        rows.append({**base, "comparable": bool(comparisons), "comparisons": comparisons, "not_compared": skipped})
    comparable = any(r["comparable"] for r in rows)
    result = {**_head(record), "comparable": comparable, "points": rows}
    if not comparable:
        result["reason"] = "; ".join(r.get("reason") or "; ".join(r.get("not_compared", [])) for r in rows)
    return result


# ---------------------------------------------------------------- run


def run(dataset: dict | None = None) -> dict:
    dataset = dataset or load_dataset()
    results = [compare_record(r) for r in dataset["records"]]
    counts = {"records": len(results)}
    for role in ("independent_validation", "consistency_check"):
        subset = [r for r in results if r["role"] == role]
        counts[role] = {
            "records": len(subset),
            "comparable": sum(r["comparable"] for r in subset),
            "not_comparable": sum(not r["comparable"] for r in subset),
        }
    date_rows = [
        (r, c)
        for r in results if r["role"] == "independent_validation" and r["comparable"]
        for p in r["points"] for c in p.get("comparisons", [])
    ]
    by_kind: dict[str, dict] = {}
    for record, c in date_rows:
        row = by_kind.setdefault(f"{record['evidence_kind']}:{c['target']}", {"comparisons": 0, "model_inside_or_overlapping": 0, "southern_inside_or_overlapping": 0})
        row["comparisons"] += 1
        row["model_inside_or_overlapping"] += _agrees(c["model"])
        row["southern_inside_or_overlapping"] += _agrees(c["southern"])
    return {
        "dataset_version": dataset["version"],
        "calendar_config_version": load_config().get("version"),
        "note": "Per-record comparisons, not an accuracy score. Counts by evidence kind are never pooled.",
        "counts": counts,
        "independent_date_comparisons_by_kind": dict(sorted(by_kind.items())),
        "results": results,
    }


def _agrees(outcome: dict) -> bool:
    return outcome.get("inside", False) or outcome.get("overlap_days", 0) > 0


def _clean(value):
    """Round floats so the JSON is stable across platforms."""
    if isinstance(value, float):
        return round(value, 3) if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def dumps(results: dict) -> str:
    return json.dumps(_clean(results), ensure_ascii=False, indent=1) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help=f"write {RESULTS.relative_to(ENGINE)}")
    args = parser.parse_args(argv)
    results = run()
    if args.write:
        RESULTS.write_text(dumps(results), encoding="utf-8", newline="\n")
    print(json.dumps(results["counts"], indent=1))
    print(json.dumps(results["independent_date_comparisons_by_kind"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
