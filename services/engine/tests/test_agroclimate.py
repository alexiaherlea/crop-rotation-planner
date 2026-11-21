"""Software-correctness tests for the agroclimatic profile (regional calibration, Milestone 2).

Synthetic series with known answers check every indicator, threshold edge, data rule and
the elevation handling. These are software tests: they prove the code computes what the
rules file says, not that the classification is agronomically right.
"""

from __future__ import annotations

import copy
import json
import math
import random
from datetime import date, timedelta

import pytest

from fieldshift import pipeline
from fieldshift.data_service import terrain
from fieldshift.evaluator import agroclimate, core
from fieldshift.evaluator.agroclimate import (
    CLASSIFIED,
    TRANSITIONAL,
    UNCERTAIN,
    UNCLASSIFIED,
    agroclimate_profile,
    aridity_class,
    baseline_position,
    load_config,
    parse_series,
    quantile,
    usable_years,
    year_indicators,
)
from fieldshift.evaluator.rules import load_provisional_romania_rules

LOCATION = {"latitude": 46.0, "longitude": 24.0}


def daily_env(
    start_year: int = 2010,
    years: int = 12,
    tmean=lambda day: 10.0,
    spread: float = 5.0,
    precip: float = 1.5,
    et0: float = 3.0,
    cell_m: float | None = 300.0,
    point_m: float | None = 300.0,
    slope: float | None = None,
    drop=lambda day: False,
) -> dict:
    """Environment in the data service's cleaned daily shape."""
    rows = []
    day, end = date(start_year, 1, 1), date(start_year + years - 1, 12, 31)
    while day <= end:
        if not drop(day):
            t = tmean(day)
            rows.append({"date": day.isoformat(), "tmin": t - spread, "tmax": t + spread, "tmean": t, "precip": precip, "et0": et0})
        day += timedelta(days=1)
    static = {}
    if cell_m is not None:
        static["elevation_m"] = cell_m
    if point_m is not None:
        static["point_elevation_m"] = point_m
    if slope is not None:
        static["slope_pct"] = slope
    return {"daily": rows, "static": static}


def seasonal(mean: float, amplitude: float):
    """Smooth annual cycle, coldest in mid-January."""
    return lambda day: mean - amplitude * math.cos(2 * math.pi * (day.timetuple().tm_yday - 15) / 365.25)


def one_year(env: dict, year: int, offset: float = 0.0) -> dict:
    series = parse_series(env, LOCATION["latitude"])
    return year_indicators(series, year, offset)


# ---------------------------------------------------------------- indicators


def test_constant_temperature_gives_the_textbook_values():
    env = daily_env(years=1, tmean=lambda d: 12.0)  # tmin 7, tmax 17: never frost, never hot
    row = one_year(env, 2010)
    assert row["lgp_t5_days"] == 365
    assert row["thermal_sum_t5"] == pytest.approx(7 * 365)
    assert row["gdd10_apr_sep"] == pytest.approx(2 * 183)  # 1 April – 30 September
    assert row["spring_t5_doy"] == 32 and row["spring_t10_doy"] == 32  # first search day, 1 February
    assert row["autumn_t10_doy"] == 365  # last search day, 31 December
    assert row["last_spring_frost_doy"] is None and row["first_autumn_frost_doy"] is None
    assert row["frost_free_days"] == 365
    assert row["hot_days_ge32_jja"] == 0
    assert row["precip_mm"] == pytest.approx(1.5 * 365)
    assert row["water_balance_apr_sep_mm"] == pytest.approx((1.5 - 3.0) * 183)


def test_spring_and_autumn_dates_use_a_five_day_trailing_running_mean():
    # 0 °C until 9 April, 15 °C from 10 April (day 100) to 20 October (day 293), then 0 °C.
    warm = lambda d: 15.0 if date(d.year, 4, 10) <= d <= date(d.year, 10, 20) else 0.0
    row = one_year(daily_env(years=1, tmean=warm), 2010)
    # Running mean reaches 10 °C when 4 of the 5 days are warm (12 °C): 13 April = day 103.
    assert row["spring_t10_doy"] == 103
    # Reaches 5 °C with 2 warm days (6 °C): 11 April = day 101; 8 °C with 3 warm days (9 °C).
    assert row["spring_t5_doy"] == 101
    assert row["spring_t8_doy"] == 102
    # Autumn: last day the running mean is still ≥ 10 °C is two days after the drop (21–22 Oct
    # cold: 15·3/5 = 9 on 22 Oct, 12 on 21 Oct) → 21 October = day 294.
    assert row["autumn_t10_doy"] == 294
    assert row["autumn_t5_doy"] == 296  # 2 warm days of 5 left on 23 October


def test_january_warm_spells_do_not_count_as_spring():
    warm_january = lambda d: 12.0 if d.month == 1 else (0.0 if d < date(d.year, 4, 10) else 15.0)
    row = one_year(daily_env(years=1, tmean=warm_january), 2010)
    assert row["spring_t10_doy"] == 103  # search starts on 1 February


def test_threshold_never_reached_is_none_not_zero():
    row = one_year(daily_env(years=1, tmean=lambda d: 3.0), 2010)
    assert row["spring_t5_doy"] is None and row["autumn_t10_doy"] is None
    assert row["lgp_t5_days"] == 0 and row["thermal_sum_t5"] == 0


def test_frost_dates_and_frost_free_period():
    special = {date(2010, 3, 20): -3.0, date(2010, 4, 5): -1.0, date(2010, 10, 25): -0.5}
    env = daily_env(years=1, tmean=lambda d: 10.0)
    for row in env["daily"]:
        day = date.fromisoformat(row["date"])
        if day in special:
            row["tmin"] = special[day]
    result = one_year(env, 2010)
    assert result["last_spring_frost_doy"] == 95  # 5 April
    assert result["last_spring_frost_m2_doy"] == 79  # 20 March (≤ −2 °C)
    assert result["first_autumn_frost_doy"] == 298  # 25 October
    assert result["frost_free_days"] == 298 - 95 - 1


def test_thermal_sum_counts_only_days_above_five_degrees_minus_the_base():
    alternating = lambda d: 8.0 if d.timetuple().tm_yday % 2 else 4.0
    row = one_year(daily_env(years=1, tmean=alternating), 2010)
    warm_days = sum(1 for doy in range(1, 366) if doy % 2)
    assert row["lgp_t5_days"] == warm_days
    assert row["thermal_sum_t5"] == pytest.approx(3.0 * warm_days)


def test_heat_days_use_anm_threshold_equal_or_above_32_in_june_august():
    hot = lambda d: 27.0 if d.month in (5, 6, 7, 8, 9) else 10.0  # tmax 32 exactly in May–Sep
    row = one_year(daily_env(years=1, tmean=hot), 2010)
    assert row["hot_days_ge32_jja"] == 30 + 31 + 31


def test_lapse_offset_shifts_every_temperature_indicator():
    env = daily_env(years=1, tmean=seasonal(10, 11))
    base, cooler = one_year(env, 2010), one_year(env, 2010, offset=-2.0)
    assert cooler["thermal_sum_t5"] < base["thermal_sum_t5"]
    assert cooler["spring_t10_doy"] > base["spring_t10_doy"]
    assert cooler["autumn_t10_doy"] < base["autumn_t10_doy"]
    assert cooler["precip_mm"] == base["precip_mm"] and cooler["et0_mm"] == base["et0_mm"]


def test_quantile_is_linear_interpolation():
    assert quantile([1, 2, 3, 4], 0.5) == 2.5
    assert quantile([10, 0, 20], 0.1) == pytest.approx(2.0)
    assert quantile([5], 0.9) == 5


# ---------------------------------------------------------------- data rules


def test_years_with_too_many_missing_days_or_partial_years_are_excluded():
    # 2010: 9 missing days (2.5 % > 2 %) → excluded; 2011: 3 missing days → usable.
    dropped = {date(2010, 5, d) for d in range(1, 10)} | {date(2011, 5, d) for d in range(1, 4)}
    env = daily_env(start_year=2010, years=3, drop=lambda d: d in dropped)
    env["daily"] = [row for row in env["daily"] if row["date"] >= "2009-01-01"]
    env["daily"].insert(0, {"date": "2009-12-31", "tmin": 1, "tmax": 5, "tmean": 3, "precip": 0, "et0": 1})
    series = parse_series(env, LOCATION["latitude"])
    years, excluded = usable_years(series)
    assert years == [2011, 2012]
    reasons = {row["year"]: row["reason"] for row in excluded}
    assert "partial" in reasons[2009] and "missing" in reasons[2010]


def test_missing_values_inside_a_usable_year_are_filled_like_the_evaluator():
    env = daily_env(years=1, tmean=lambda d: 12.0)
    env["daily"][100]["tmin"] = None
    env["daily"][101]["precip"] = None
    series = parse_series(env, LOCATION["latitude"])
    assert series.tmin[100] == series.tmin[99]  # carried forward
    assert series.precip[101] == 0.0
    assert usable_years(series)[0] == [2010]


def test_fewer_than_ten_usable_years_is_unclassified():
    profile = agroclimate_profile(daily_env(years=9), LOCATION)
    assert profile["status"] == UNCLASSIFIED
    assert profile["descriptors"] == {}
    assert profile["years"]["usable"] == 9
    assert agroclimate_profile(daily_env(years=10), LOCATION)["status"] != UNCLASSIFIED


@pytest.mark.parametrize("environment", [{}, {"daily": []}, {"daily": [{"date": "bad"}, "x", None]}])
def test_no_usable_weather_is_unclassified_without_error(environment):
    profile = agroclimate_profile(environment, LOCATION)
    assert profile["status"] == UNCLASSIFIED
    assert profile["descriptors"] == {}


def test_raw_power_shape_is_accepted():
    clean = daily_env(years=10, tmean=seasonal(10, 11))
    raw = copy.deepcopy(clean)
    raw["daily"] = [
        {"date": r["date"], "values": {"T2M_MIN": r["tmin"], "T2M_MAX": r["tmax"], "T2M": r["tmean"], "PRECTOTCORR": r["precip"]}}
        for r in clean["daily"]
    ]
    a, b = agroclimate_profile(clean, LOCATION), agroclimate_profile(raw, LOCATION)
    assert a["indicators"]["thermal_sum_t5"] == b["indicators"]["thermal_sum_t5"]
    assert a["indicators"]["spring_t10_doy"] == b["indicators"]["spring_t10_doy"]


def test_profile_is_deterministic_and_independent_of_input_order():
    env = daily_env(years=12, tmean=seasonal(10, 11))
    shuffled = copy.deepcopy(env)
    random.Random(7).shuffle(shuffled["daily"])
    assert agroclimate_profile(env, LOCATION) == agroclimate_profile(env, LOCATION)
    assert agroclimate_profile(shuffled, LOCATION) == agroclimate_profile(env, LOCATION)


# ---------------------------------------------------------------- elevation


def test_point_above_the_grid_cell_is_cooler_with_an_uncertainty_range():
    flat = agroclimate_profile(daily_env(tmean=seasonal(11, 11), cell_m=300, point_m=300), LOCATION)
    high = agroclimate_profile(daily_env(tmean=seasonal(11, 11), cell_m=300, point_m=800), LOCATION)
    offset = high["elevation"]["temperature_offset_c"]
    assert high["elevation"]["delta_m"] == 500
    assert offset["central"] == pytest.approx(-3.25)
    assert offset["low"] == pytest.approx(-3.5) and offset["high"] == pytest.approx(-2.0)
    assert high["indicators"]["thermal_sum_t5"]["median"] < flat["indicators"]["thermal_sum_t5"]["median"]
    assert high["indicators"]["spring_t10_doy"]["median"] > flat["indicators"]["spring_t10_doy"]["median"]
    low, top = high["indicator_range"]["thermal_sum_t5"]
    assert low < high["indicators"]["thermal_sum_t5"]["median"] < top
    # Water indicators are not moved by elevation.
    assert high["indicators"]["precip_mm"] == flat["indicators"]["precip_mm"]


def test_point_below_the_grid_cell_is_warmer():
    valley = agroclimate_profile(daily_env(tmean=seasonal(11, 11), cell_m=800, point_m=300), LOCATION)
    assert valley["elevation"]["temperature_offset_c"]["central"] == pytest.approx(3.25)


@pytest.mark.parametrize("cell_m,point_m,reason", [(300, None, "point_elevation_unknown"), (None, 300, "cell_elevation_unknown")])
def test_unknown_elevation_makes_the_thermal_class_uncertain(cell_m, point_m, reason):
    profile = agroclimate_profile(daily_env(tmean=seasonal(11, 11), cell_m=cell_m, point_m=point_m), LOCATION)
    assert profile["status"] == UNCERTAIN
    assert reason in profile["uncertainty"]
    assert profile["elevation"]["temperature_offset_c"] is None
    assert profile["descriptors"]["low_temperature"]["value"] is not None  # still described at cell level


def test_elevation_range_that_changes_a_thermal_descriptor_is_uncertain():
    # Constant 15 °C on 200 warm days at the cell: thermal sum 2,000 °C·day. 600 m higher the
    # lapse range is 2.4–4.2 °C cooler, and the low-temperature descriptor flips between
    # the central and the extreme variants for a carefully chosen warm block.
    def block(days: int, temperature: float):
        return lambda d: temperature if 100 <= d.timetuple().tm_yday < 100 + days else -2.0

    env = daily_env(tmean=block(200, 12.9), cell_m=0, point_m=600)
    profile = agroclimate_profile(env, LOCATION)
    # central: 12.9 − 3.9 = 9.0 °C → 4.0 °C·day × 200 = 800 ≤ 1,500 → constrained;
    # high variant: 12.9 − 2.4 = 10.5 → 1,100 → constrained as well: no flip yet.
    assert profile["descriptors"]["low_temperature"]["value"] == "constrained"
    env = daily_env(tmean=block(200, 16.2), cell_m=0, point_m=600)
    profile = agroclimate_profile(env, LOCATION)
    # central: 16.2 − 3.9 = 12.3 → 7.3 × 200 = 1,460 → constrained; high variant 13.8 → 1,760 → not.
    assert profile["descriptors"]["low_temperature"]["value"] == "constrained"
    assert "elevation_range_changes_thermal_descriptor" in profile["uncertainty"]
    assert profile["status"] == UNCERTAIN


# ---------------------------------------------------------------- established thresholds


def block_env(warm_days: int, temperature: float = 15.0) -> dict:
    """Warm block of `warm_days` from day 20 at `temperature`, the rest of the year at −2 °C."""
    assert warm_days <= 340
    return daily_env(tmean=lambda d: temperature if 20 <= d.timetuple().tm_yday < 20 + warm_days else -2.0)


def test_low_temperature_criterion_is_inclusive_at_180_days():
    profile = agroclimate_profile(block_env(180, 40.0), LOCATION)  # huge thermal sum, 180 days
    low = profile["descriptors"]["low_temperature"]
    assert low["lgp_t5_days"] == 180 and low["value"] == "constrained"
    assert low["basis"] == "established_threshold" and low["source_ids"] == ["eu-1305-2013-annex-iii"]
    assert agroclimate_profile(block_env(181, 40.0), LOCATION)["descriptors"]["low_temperature"]["value"] == "not_constrained"


def test_low_temperature_thermal_sum_criterion_is_inclusive_at_1500():
    # 300 warm days at 10 °C → 5 °C·day each → 1,500 exactly.
    low = agroclimate_profile(block_env(300, 10.0), LOCATION)["descriptors"]["low_temperature"]
    assert low["thermal_sum_t5"] == 1500 and low["value"] == "constrained"


def test_near_the_low_temperature_threshold_is_transitional():
    # 200 days (> 180, ≤ 216) and 2,000 °C·day (> 1,800): not constrained but within 20 %.
    profile = agroclimate_profile(block_env(200, 15.0), LOCATION)
    low = profile["descriptors"]["low_temperature"]
    assert low["value"] == "not_constrained" and low["near_threshold"] is True
    assert low["near_threshold_basis"] == "model_assumption"
    assert "near_low_temperature_threshold" in profile["transitional_reasons"]
    assert profile["status"] in (TRANSITIONAL, UNCERTAIN)
    far = agroclimate_profile(block_env(250, 15.0), LOCATION)["descriptors"]["low_temperature"]
    assert far["near_threshold"] is False


@pytest.mark.parametrize(
    "index,expected",
    [(0.0, "hyper_arid"), (0.0499, "hyper_arid"), (0.05, "arid"), (0.2, "semi_arid"), (0.4999, "semi_arid"),
     (0.5, "dry_sub_humid"), (0.6499, "dry_sub_humid"), (0.65, "humid"), (2.0, "humid")],
)
def test_unep_aridity_classes_are_lower_bound_inclusive(index, expected):
    assert aridity_class(index, load_config()) == expected


def test_dryness_constraint_is_inclusive_and_separate_from_the_unep_class():
    profile = agroclimate_profile(daily_env(precip=1.5, et0=3.0), LOCATION)  # AI = 0.5 exactly
    moisture = profile["descriptors"]["moisture"]
    assert moisture["aridity_index"] == 0.5
    assert moisture["value"] == "dry_sub_humid"
    assert moisture["dryness_constraint"]["value"] is True
    wetter = agroclimate_profile(daily_env(precip=1.65, et0=3.0), LOCATION)["descriptors"]["moisture"]
    assert wetter["dryness_constraint"]["value"] is False and wetter["dryness_constraint"]["near_threshold"] is True


@pytest.mark.parametrize("slope,expected", [(15.0, True), (14.99, False), (None, None)])
def test_steep_slope_flag(slope, expected):
    profile = agroclimate_profile(daily_env(slope=slope), LOCATION)
    assert profile["descriptors"]["steep_slope"]["value"] is expected


# ---------------------------------------------------------------- baseline envelope (model assumption)


BASELINE = {
    "envelope": {
        "thermal_sum_t5": {"p10": 3200.0, "p50": 3400.0, "p90": 3600.0},
        "gdd10_apr_sep": {"p10": 1800.0, "p50": 1950.0, "p90": 2100.0},
        "spring_t10_doy": {"p10": 80.0, "p50": 85.0, "p90": 90.0},
        "autumn_t10_doy": {"p10": 310.0, "p50": 316.0, "p90": 322.0},
        "frost_free_days": {"p10": 200.0, "p50": 215.0, "p90": 230.0},
    }
}


def summary_of(**medians) -> dict:
    return {name: {"median": value} for name, value in medians.items()}


def yearly_of(values: list[float]) -> list[dict]:
    return [{"thermal_sum_t5": v} for v in values]


def test_cooler_point_is_outside_the_baseline_with_signed_distances():
    summary = summary_of(thermal_sum_t5=2800.0, gdd10_apr_sep=1500.0, spring_t10_doy=100.0, autumn_t10_doy=300.0, frost_free_days=180.0)
    result = baseline_position(summary, yearly_of([2700, 2800, 2900]), load_config(), BASELINE)
    assert result["value"] == "cooler" and result["basis"] == "model_assumption"
    assert result["baseline_status"] == "provisional"
    beyond = result["beyond_baseline"]
    assert beyond["thermal_sum_t5"]["value"] == 400.0  # positive = cooler direction
    assert beyond["spring_t10_doy"]["value"] == 10.0  # later spring = cooler
    assert beyond["autumn_t10_doy"]["value"] == 10.0  # earlier autumn = cooler
    assert beyond["frost_free_days"]["value"] == 20.0
    assert result["interannual_sd"] == 100.0 and result["standard_error"] == pytest.approx(57.7)
    assert result["near_edge"] is False  # 400 °C·day away, standard error 57.7


def test_inside_the_envelope_has_zero_distance_and_warmer_is_negative():
    inside = baseline_position(summary_of(thermal_sum_t5=3400.0, spring_t10_doy=85.0), yearly_of([3300, 3400, 3500]), load_config(), BASELINE)
    assert inside["value"] == "within"
    assert inside["beyond_baseline"]["thermal_sum_t5"]["value"] == 0
    assert inside["beyond_baseline"]["gdd10_apr_sep"] is None  # missing median → unknown, not 0
    warmer = baseline_position(summary_of(thermal_sum_t5=3700.0, spring_t10_doy=70.0), yearly_of([3600, 3700, 3800]), load_config(), BASELINE)
    assert warmer["value"] == "warmer"
    assert warmer["beyond_baseline"]["thermal_sum_t5"]["value"] == -100.0
    assert warmer["beyond_baseline"]["spring_t10_doy"]["value"] == -10.0


def test_within_one_standard_error_of_an_envelope_edge_is_near_edge():
    # sd 150 over 3 years → standard error 86.6; 50 °C·day below the edge → near.
    near = baseline_position(summary_of(thermal_sum_t5=3150.0), yearly_of([3000, 3150, 3300]), load_config(), BASELINE)
    assert near["value"] == "cooler" and near["near_edge"] is True
    # 120 °C·day inside the edge with the same spread → not near, although within one sd.
    inside = baseline_position(summary_of(thermal_sum_t5=3320.0), yearly_of([3170, 3320, 3470]), load_config(), BASELINE)
    assert inside["value"] == "within" and inside["near_edge"] is False


def test_missing_baseline_file_leaves_the_position_unknown():
    result = baseline_position(summary_of(thermal_sum_t5=3000.0), yearly_of([3000, 3000]), load_config(), None)
    assert result["value"] is None and "No baseline" in result["note"]


# ---------------------------------------------------------------- configuration integrity


def _threshold_sections(config: dict):
    for name, section in config.items():
        if isinstance(section, dict) and "basis" in section:
            yield name, section
        if isinstance(section, dict):
            for inner_name, inner in section.items():
                if isinstance(inner, dict) and "basis" in inner:
                    yield f"{name}.{inner_name}", inner


def test_every_parameter_states_its_basis_and_established_ones_cite_sources():
    config = load_config()
    vocabulary = set(config["basis_vocabulary"])
    known_sources = {source["id"] for source in config["sources"]}
    sections = list(_threshold_sections(config))
    assert len(sections) >= 12
    for name, section in sections:
        assert section["basis"] in vocabulary, name
        assert section.get("note"), f"{name} needs a note explaining the choice"
        if section["basis"] == "established_threshold":
            assert section.get("source_ids"), f"{name} must cite a source"
            assert set(section["source_ids"]) <= known_sources, name


def test_established_thresholds_match_their_sources():
    config = load_config()
    assert config["low_temperature"]["lgp_t5_max_days"] == 180
    assert config["low_temperature"]["thermal_sum_t5_max_degree_days"] == 1500
    assert config["dryness"]["aridity_index_max"] == 0.5
    assert config["steep_slope"]["min_slope_pct"] == 15
    assert [c["lower"] for c in config["aridity_classes"]["classes"]] == [0.0, 0.05, 0.2, 0.5, 0.65]
    # The baseline comparison is explicitly a model assumption on provisional calendars.
    assert config["thermal_baseline"]["basis"] == "model_assumption"
    assert config["thermal_baseline"]["baseline_status"] == "provisional"


def test_profile_labels_each_descriptor_basis():
    profile = agroclimate_profile(daily_env(tmean=seasonal(11, 11), slope=3.0), LOCATION)
    bases = {name: d["basis"] for name, d in profile["descriptors"].items()}
    assert bases == {
        "low_temperature": "established_threshold",
        "thermal_baseline": "model_assumption",
        "moisture": "established_threshold",
        "steep_slope": "established_threshold",
    }
    assert profile["descriptive_only"] is True
    assert profile["elevation"]["lapse_rate_c_per_km"]["basis"] == "model_assumption"


# ---------------------------------------------------------------- current behaviour is reported, not changed


@pytest.mark.parametrize("mean,expected", [(13.0, "cool"), (17.0, "temperate"), (21.0, "warm")])
def test_reported_legacy_band_equals_the_rules_the_engine_uses(mean, expected):
    env = daily_env(tmean=lambda d: mean)
    location = {"latitude": 47.0, "longitude": 23.0}  # outside the southern boxes
    profile = agroclimate_profile(env, location)
    rules = load_provisional_romania_rules(location, env)
    assert profile["legacy"]["provisional_band"] == expected
    assert profile["legacy"]["rules_id"] == rules["region"]["id"]
    assert profile["legacy"]["mean_apr_sep_t2m_c"] == rules["region"]["mean_apr_sep_t2m_c"]


def test_points_in_a_southern_box_report_the_southern_rules():
    profile = agroclimate_profile(daily_env(), {"latitude": 44.45, "longitude": 26.5})
    assert profile["legacy"]["rule_zone"] == "Muntenia plain"
    assert profile["legacy"]["rules_id"] == "ro-south"
    assert profile["legacy"]["provisional_band"] is None


def test_descriptors_do_not_jump_at_a_rule_box_edge():
    # Same weather a few hundred metres either side of the Bărăgan box's northern edge (45.5 °N).
    env = daily_env(tmean=seasonal(11, 12))
    inside = agroclimate_profile(env, {"latitude": 45.499, "longitude": 27.0})
    outside = agroclimate_profile(env, {"latitude": 45.501, "longitude": 27.0})
    assert inside["legacy"]["rules_id"] == "ro-south" and outside["legacy"]["rules_id"].startswith("ro-romania-provisional-")
    assert inside["descriptors"] == outside["descriptors"]
    assert inside["status"] == outside["status"]


# ---------------------------------------------------------------- integration boundaries


def test_pipeline_degrades_to_unclassified_when_the_profile_fails(monkeypatch):
    def broken(environment, location):
        raise ZeroDivisionError

    monkeypatch.setattr(pipeline, "agroclimate_profile", broken)
    profile = pipeline.describe_agroclimate({}, LOCATION)
    assert profile["status"] == UNCLASSIFIED
    assert "ZeroDivisionError" in profile["notes"][0]


def test_point_elevation_does_not_change_the_elevation_used_for_et0():
    env = daily_env(cell_m=120.0, point_m=640.0)
    assert core._elevation(env) == 120.0


def test_terrain_remembers_the_centre_elevation_of_a_processed_neighbourhood(monkeypatch):
    import httpx

    values = (100, 101, 102, 103, 104.5, 105, 106, 107, 108)
    results = [{"dataset": "srtm30m", "elevation": v} for v in values]
    monkeypatch.setattr(terrain.cache, "read", lambda key: None)
    monkeypatch.setattr(terrain.cache, "write", lambda key, value: None)
    monkeypatch.setattr(
        terrain.httpx,
        "get",
        lambda url, params, timeout: httpx.Response(200, json={"status": "OK", "results": results}, request=httpx.Request("GET", url)),
    )
    assert terrain.point_elevation(45.123, 25.456) is None
    terrain.fetch_slope(45.123, 25.456)
    assert terrain.point_elevation(45.123, 25.456) == 104.5


def test_terrain_remembers_the_centre_from_a_cached_neighbourhood(monkeypatch):
    payload = {"status": "OK", "results": [{"dataset": "srtm30m", "elevation": 200 + i} for i in range(9)]}
    monkeypatch.setattr(terrain.cache, "read", lambda key: payload)
    terrain.fetch_slope(44.987, 26.111)
    assert terrain.point_elevation(44.987, 26.111) == 204


def test_failed_terrain_request_leaves_the_point_elevation_unknown(monkeypatch):
    import httpx

    monkeypatch.setattr(terrain.cache, "read", lambda key: None)

    def fail(url, params, timeout):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(terrain.httpx, "get", fail)
    terrain.fetch_slope(43.777, 24.888)
    assert terrain.point_elevation(43.777, 24.888) is None
