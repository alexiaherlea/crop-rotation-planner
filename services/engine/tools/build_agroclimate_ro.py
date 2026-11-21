"""Build the agroclimatic baseline envelope and the regional test fixtures (Romania).

Run by hand, rarely, and commit the outputs. Calculations and tests never download data.

    cd services/engine
    .venv/Scripts/python tools/build_agroclimate_ro.py baseline --raw-dir <scratch dir>
    .venv/Scripts/python tools/build_agroclimate_ro.py calendars --raw-dir <scratch dir>
    .venv/Scripts/python tools/build_agroclimate_ro.py fixtures --raw-dir <scratch dir>

`baseline` downloads NASA POWER daily data for every POWER grid cell (0.5° × 0.625°) whose
centre lies inside Romania and inside one of the current southern rule boxes
(`ro_south.json` → `region.boxes`), computes the agroclimatic indicators per cell with the
engine's own code and writes `fieldshift/evaluator/rules/agroclimate_baseline_ro.json`:
per-cell medians and the 10th / 50th / 90th percentile across cells. The envelope describes
the climate where the provisional southern calendars are applied unshifted today. It is
not a validation of those calendars.

`calendars` uses the same cells to convert the provisional southern sowing and harvest dates
of the implemented crop groups (`regional_calendars.json`) into the thermal time it
represents, and writes `fieldshift/evaluator/rules/regional_calendar_baseline_ro.json`.
Rerun it whenever `ro_south.json` calendars or the implemented groups change.

`fixtures` downloads NASA POWER daily data and the SRTM point elevation for a fixed list of
representative Romanian locations and writes `tests/fixtures/agroclimate_points.json.gz`
(daily minimum, maximum and mean temperature, precipitation and the data service's ET0).

Downloads are public and keyless: NASA POWER daily point API and OpenTopoData SRTM30m,
the same providers and request shapes as a real calculation. Only these fixed coordinates
are sent. `--raw-dir` keeps the raw answers so an interrupted run can resume.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ENGINE))

from fieldshift.data_service import terrain  # noqa: E402
from fieldshift.data_service.daily import clean_daily  # noqa: E402
from fieldshift.data_service.power import fetch_power  # noqa: E402
from fieldshift.evaluator import agroclimate, regional_calendars  # noqa: E402
from fieldshift.geography import _point_in_romania  # noqa: E402

RULES = ENGINE / "fieldshift" / "evaluator" / "rules"
BASELINE_OUT = RULES / "agroclimate_baseline_ro.json"
CALENDAR_OUT = RULES / "regional_calendar_baseline_ro.json"
FIXTURE_OUT = ENGINE / "tests" / "fixtures" / "agroclimate_points.json.gz"
START_YEAR, END_YEAR = 2005, 2025  # same period as the existing Bărăgan fixture
LAT_STEP, LON_STEP = 0.5, 0.625  # MERRA-2 grid used by NASA POWER meteorology

# Approximate coordinates of public places; purpose in brackets. Exact values are stored.
POINTS = [
    ("baragan_fixture", "Bărăgan test point (existing fixture)", 44.56, 27.36),
    ("fundulea", "Fundulea, Călărași", 44.46, 26.52),
    ("craiova", "Craiova, Oltenia plain", 44.32, 23.80),
    ("adamclisi", "Adamclisi, Dobrogea", 44.09, 27.96),
    ("timisoara", "Timișoara, Western Plain", 45.75, 21.23),
    ("oradea", "Oradea, Crișana", 47.07, 21.93),
    ("cluj_napoca", "Cluj-Napoca, Transylvania", 46.77, 23.59),
    ("turda", "Turda, Transylvanian Plain", 46.58, 23.78),
    ("targu_mures", "Târgu Mureș, Transylvania", 46.54, 24.56),
    ("iasi", "Iași, Moldavian Plain", 47.16, 27.59),
    ("suceava", "Suceava, northern Moldavia", 47.65, 26.26),
    ("brasov", "Brașov depression", 45.65, 25.60),
    ("ramnicu_valcea", "Râmnicu Vâlcea, Subcarpathians", 45.10, 24.37),
    ("vatra_dornei", "Vatra Dornei, northern Carpathians", 47.35, 25.36),
    ("ramnicu_sarat", "Râmnicu Sărat, near the Bărăgan box edge", 45.38, 27.06),
    ("lipova", "Lipova, western plain–hill boundary", 46.09, 21.69),
    ("danube_delta", "Danube Delta, Tulcea county", 45.15, 29.20),
]


def _environment(power: dict, latitude: float) -> dict:
    daily, _ = clean_daily(power.get("daily", []), latitude, power.get("elevation_m"))
    static = {} if power.get("elevation_m") is None else {"elevation_m": power["elevation_m"]}
    return {"daily": daily, "static": static}


def _power(latitude: float, longitude: float, raw_dir: Path) -> dict:
    path = raw_dir / f"power_{latitude:.4f}_{longitude:.4f}_{START_YEAR}_{END_YEAR}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    for attempt in range(3):
        try:
            result = fetch_power(latitude, longitude, START_YEAR, END_YEAR)
            break
        except Exception as error:  # network hiccup: wait and retry, then give up
            print(f"  POWER failed ({type(error).__name__}), attempt {attempt + 1}")
            time.sleep(10 * (attempt + 1))
    else:
        raise RuntimeError(f"NASA POWER unavailable for {latitude}, {longitude}")
    path.write_text(json.dumps(result), encoding="utf-8")
    time.sleep(1.0)
    return result


def _cells() -> list[dict]:
    rules = json.loads((RULES / "ro_south.json").read_text(encoding="utf-8"))
    cells = []
    for i in range(int(43 / LAT_STEP), int(49 / LAT_STEP) + 1):
        lat = round(i * LAT_STEP, 4)
        for j in range(int(20 / LON_STEP), int(30.5 / LON_STEP) + 1):
            lon = round(j * LON_STEP, 4)
            box = next(
                (b["name"] for b in rules["region"]["boxes"]
                 if b["lat"][0] <= lat <= b["lat"][1] and b["lon"][0] <= lon <= b["lon"][1]),
                None,
            )
            if box and _point_in_romania(lon, lat):
                cells.append({"latitude": lat, "longitude": lon, "box": box})
    return cells


def build_baseline(raw_dir: Path) -> None:
    config = agroclimate.load_config()
    names = list(config["thermal_baseline"]["indicators"])
    cells = _cells()
    print(f"{len(cells)} POWER cells inside the southern rule boxes")
    rows = []
    for number, cell in enumerate(cells, 1):
        print(f"[{number}/{len(cells)}] {cell['latitude']}, {cell['longitude']} ({cell['box']})")
        power = _power(cell["latitude"], cell["longitude"], raw_dir)
        computed = agroclimate.compute_indicators(_environment(power, cell["latitude"]), cell["latitude"])
        rows.append(
            {
                **cell,
                "elevation_m": power.get("elevation_m"),
                "usable_years": len(computed["years"]),
                "indicators": {
                    name: computed["summary"][name]["median"]
                    for name in names + ["lgp_t5_days", "mean_t_apr_sep_c", "precip_mm", "et0_mm"]
                },
            }
        )
    envelope = {}
    for name in names:
        values = [row["indicators"][name] for row in rows if row["indicators"][name] is not None]
        envelope[name] = {
            "p10": round(agroclimate.quantile(values, 0.1), 2),
            "p50": round(agroclimate.quantile(values, 0.5), 2),
            "p90": round(agroclimate.quantile(values, 0.9), 2),
            "cells": len(values),
            "unit": config["thermal_baseline"]["indicators"][name]["unit"],
        }
    output = {
        "description": (
            "Climate range of the NASA POWER grid cells whose centre lies inside Romania and inside "
            "the southern rule boxes of ro_south.json, where the provisional baseline calendars are "
            "applied unshifted. Per-cell values are medians over usable years at the cell elevation. "
            "Not a validation of those calendars."
        ),
        "generated_by": "services/engine/tools/build_agroclimate_ro.py baseline",
        "generated_at": datetime.now(timezone.utc).date().isoformat(),
        "config_version": config["version"],
        "source": {
            "id": "nasa-power",
            "title": "NASA POWER Daily API (MERRA-2 meteorology, 0.5° × 0.625° grid)",
            "url": "https://power.larc.nasa.gov/docs/services/api/temporal/daily/",
            "period": {"start_year": START_YEAR, "end_year": END_YEAR},
        },
        "envelope": envelope,
        "cells": rows,
    }
    BASELINE_OUT.write_text(json.dumps(output, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {BASELINE_OUT}")


def _spring_baseline(crop: dict, config: dict, climates_for, envelope, method: str) -> dict:
    """Southern-cell references for one spring crop (warm- or cool-season method).

    `sowing_trigger` and `late_frost`: the 10th–90th percentile range across cells of each
    cell's median trigger date and median last-frost date. Harvest anchors: thermal time from
    the middle of the southern optimal sowing window to each southern harvest date (median
    across cells) and the range of the dates on which the cells reach it. A crop without a
    seedling-frost rule (oats) has no `late_frost`; a crop that keeps its provisional harvest
    campaign (sugar beet) has no `harvest_start` anchor and no base temperature.
    """
    params = config["crop_parameters"][crop["id"]]
    base_c, cap_c = regional_calendars.crop_thermal_parameters(config, crop["id"])
    campaign = regional_calendars.harvest_anchor(config, crop["id"]) == regional_calendars.CAMPAIGN
    trigger_c = params["sowing_trigger_c"]["value"]
    frost_c = regional_calendars.seedling_frost_threshold(crop)
    climates = climates_for(base_c, cap_c)
    triggers = [regional_calendars.median_date([c.trigger(y, trigger_c) for y in c.years]) for c in climates]
    known_triggers = [t for t in triggers if t is not None]
    start = regional_calendars.sowing_midpoint(crop)
    entry = {
        "method": method,
        "base_temperature_c": None if campaign else base_c,
        "upper_cutoff_c": cap_c,
        "sowing_midpoint_doy": start,
        "sowing_trigger": {
            "threshold_c": trigger_c,
            "unit": "day of year (5-day mean air temperature first ≥ threshold from 1 February)",
            "cells_reaching": len(known_triggers),
            "envelope": envelope(known_triggers),
        },
    }
    if frost_c is not None:
        frosts = [float(statistics.median(c.last_frost(y, frost_c) for y in c.years)) for c in climates]
        entry["late_frost"] = {
            "threshold_c": frost_c,
            "unit": "day of year (last minimum ≤ threshold before 1 July; 0 = none)",
            "envelope": envelope(frosts),
        }
    # Only maturity (the harvest-window start) is anchored by thermal time: late harvest dates
    # sit where thermal time above these bases barely accumulates, and reflect drying and
    # logistics more than crop development. The window keeps its southern length.
    entry["harvest_window_days"] = regional_calendars.doy_of(crop["harvest"]["end"]) - regional_calendars.doy_of(
        crop["harvest"]["start"]
    )
    if campaign:
        entry["harvest_anchor"] = regional_calendars.CAMPAIGN
        return entry
    for key in ("start",):
        month_day = crop["harvest"][key]
        per_cell = [
            statistics.median(c.between(y, start, regional_calendars.doy_of(month_day, y)) for y in c.years)
            for c in climates
        ]
        requirement = round(statistics.median(per_cell), 1)
        dates = [
            regional_calendars.median_date([c.reached_from(y, start, requirement) for y in c.years]) for c in climates
        ]
        known = [d for d in dates if d is not None]
        entry[f"harvest_{key}"] = {
            "baseline_date": month_day,
            "requirement": requirement,
            "unit": f"°C·day above {base_c:g} °C" + (f" (daily mean capped at {cap_c:g} °C)" if cap_c else "")
            + " from the middle of the optimal sowing window",
            "cells_reaching": len(known),
            "envelope": envelope(known),
        }
    return entry


def build_calendar_baseline(raw_dir: Path) -> None:
    """Thermal time that each provisional southern calendar date represents, per crop.

    For every implemented crop and each baseline date (sowing start, optimal end, latest;
    harvest start, end): the thermal time it represents in each southern cell (median over
    years), its median across cells (`requirement`), and the 10th–90th percentile range of
    the dates on which the cells reach that requirement (`envelope`).
    """
    config = regional_calendars.load_config()
    south = {c["id"]: c for c in json.loads((RULES / "ro_south.json").read_text(encoding="utf-8"))["crops"]}
    targets = regional_calendars.implemented_crops(config)
    cells = []
    for cell in _cells():
        power = _power(cell["latitude"], cell["longitude"], raw_dir)
        series = agroclimate.parse_series(_environment(power, cell["latitude"]), cell["latitude"])
        years, _ = agroclimate.usable_years(series)
        cells.append((series, years))
    climates_by_key: dict = {}

    def climates_for(base_c: float, cap_c: float | None = None) -> list:
        if (base_c, cap_c) not in climates_by_key:
            climates_by_key[(base_c, cap_c)] = [
                regional_calendars.Climate(series, years, 0.0, base_c, cap_c) for series, years in cells
            ]
        return climates_by_key[(base_c, cap_c)]

    def envelope(values: list) -> dict:
        return {
            "p10": round(agroclimate.quantile(values, 0.1), 1),
            "p50": round(agroclimate.quantile(values, 0.5), 1),
            "p90": round(agroclimate.quantile(values, 0.9), 1),
        }

    crops = {}
    for crop_id, crop_method in targets.items():
        crop = south[crop_id]
        if crop_method in regional_calendars.SPRING_METHODS:
            crops[crop_id] = _spring_baseline(crop, config, climates_for, envelope, crop_method)
            continue
        base_c = config["methods"][crop_method]["base_temperature_c"]["value"]
        climates = climates_for(base_c)
        anchors = {}
        for kind, key, month_day in regional_calendars._anchors(crop):
            per_cell = [statistics.median(regional_calendars.requirements(c, month_day, kind)) for c in climates]
            requirement = round(statistics.median(per_cell), 1)
            dates = [
                regional_calendars.median_date(regional_calendars.local_dates(c, requirement, kind))
                for c in climates
            ]
            known = [d for d in dates if d is not None]
            anchors[f"{kind}_{key}"] = {
                "baseline_date": month_day,
                "requirement": requirement,
                "unit": f"°C·day above {base_c:g} °C "
                + ("from 1 January" if kind == "harvest" else "left before autumn dormancy"),
                "cells_reaching": len(known),
                "envelope": envelope(known),
            }
        crops[crop_id] = {"method": crop_method, "base_temperature_c": base_c, **anchors}
    output = {
        "description": (
            "Thermal time represented by each provisional southern calendar date, from the same NASA POWER "
            "cells as agroclimate_baseline_ro.json. Requirements are medians across cells; envelopes are the "
            "10th–90th percentile range (day of year) of the dates on which the cells reach them. Derived from "
            "unvalidated calendars: a modelling device, not an agronomic requirement."
        ),
        "generated_by": "services/engine/tools/build_agroclimate_ro.py calendars",
        "generated_at": datetime.now(timezone.utc).date().isoformat(),
        "config_version": config["version"],
        "source": {"id": "nasa-power", "period": {"start_year": START_YEAR, "end_year": END_YEAR}, "cells": len(cells)},
        "crops": crops,
    }
    CALENDAR_OUT.write_text(json.dumps(output, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {CALENDAR_OUT}")


def _round(values: list, digits: int = 2) -> list:
    return [None if v is None or not math.isfinite(v) else round(v, digits) for v in values]


def build_fixtures(raw_dir: Path) -> None:
    points = []
    for number, (key, name, lat, lon) in enumerate(POINTS, 1):
        if not _point_in_romania(lon, lat):
            raise ValueError(f"{name} is outside the Romania boundary")
        print(f"[{number}/{len(POINTS)}] {name}")
        power = _power(lat, lon, raw_dir)
        elevation_path = raw_dir / f"srtm_{lat:.4f}_{lon:.4f}.json"
        if elevation_path.exists():
            terrain_row = json.loads(elevation_path.read_text(encoding="utf-8"))
        else:
            slope, _, gaps = terrain.fetch_slope(lat, lon)
            terrain_row = {"slope_pct": slope, "point_elevation_m": terrain.point_elevation(lat, lon), "gaps": gaps}
            elevation_path.write_text(json.dumps(terrain_row), encoding="utf-8")
            time.sleep(1.2)  # OpenTopoData public limit: 1 request per second
        daily = _environment(power, lat)["daily"]
        points.append(
            {
                "key": key,
                "name": name,
                "latitude": lat,
                "longitude": lon,
                "cell_elevation_m": power.get("elevation_m"),
                "point_elevation_m": terrain_row["point_elevation_m"],
                "slope_pct": terrain_row["slope_pct"],
                "start": daily[0]["date"],
                "days": len(daily),
                **{
                    field: _round([day[field] for day in daily])
                    for field in ("tmin", "tmax", "tmean", "precip", "et0")
                },
            }
        )
    payload = {
        "note": (
            "Real NASA POWER daily data (grid cell around each point) and SRTM30m point elevation "
            "via OpenTopoData, for offline agroclimatic tests only. Not field measurements."
        ),
        "generated_by": "services/engine/tools/build_agroclimate_ro.py fixtures",
        "generated_at": datetime.now(timezone.utc).date().isoformat(),
        "period": {"start_year": START_YEAR, "end_year": END_YEAR},
        "points": points,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    # mtime=0 keeps the compressed file byte-identical for identical content.
    FIXTURE_OUT.write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
    print(f"wrote {FIXTURE_OUT} ({FIXTURE_OUT.stat().st_size} bytes)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("target", choices=["baseline", "calendars", "fixtures"])
    parser.add_argument("--raw-dir", type=Path, required=True, help="directory for raw provider answers")
    args = parser.parse_args()
    args.raw_dir.mkdir(parents=True, exist_ok=True)
    if args.target == "baseline":
        build_baseline(args.raw_dir)
    elif args.target == "calendars":
        build_calendar_baseline(args.raw_dir)
    else:
        build_fixtures(args.raw_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
