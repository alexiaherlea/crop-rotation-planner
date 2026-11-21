"""Milestone 4C.1: field-elevation offset at the replay's temperature consumers.

The regional calendars and the agroclimatic profile move NASA POWER grid-cell temperatures to the
field's SRTM elevation (lapse rate, a model assumption). The replayed weather itself stays at the
grid cell (Tmin, Tmean and Tmax together, as delivered); the same offset, from the same function,
is applied only where it is used: heat stress (Tmax), maize maturity heat units and the EcoCrop
temperature fit (Tmean). Frost and winterkill keep the grid-cell Tmin (cold-air pooling is not
modelled). These tests check the data paths and result integrity; they do not validate the
lapse-rate assumption.
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from datetime import date, timedelta

import pytest

from fieldshift import pipeline
from fieldshift.contracts import validate
from fieldshift.evaluator import climate_context, evaluate, scoring
from fieldshift.evaluator.agroclimate import agroclimate_profile, temperature_offsets
from fieldshift.evaluator.core import _weather_cache
from fieldshift.evaluator.regional_calendars import apply_regional_calendars
from fieldshift.evaluator.rules import load_provisional_romania_rules, load_rules
from fieldshift.evaluator.weather import build_weather
from test_agroclimate_regions import _points, environment, location, make_request

HAZARDS = {
    "heat": {"stages": ["mid"], "tmax_c": 7.0, "severe_days": 10},
    "maturity": {"gdd_base_c": 0.0, "gdd_cap_c": 30.0, "gdd_required": 500.0, "severity": 0.5},
    "seedling_frost": {"days_after_sowing": [0, 60], "tmin_c": -3.0, "severity": 0.5},
    "flowering_frost": {"stages": ["dev", "mid"], "tmin_c": -3.0, "severity": 0.5},
    "winterkill": {"months": list(range(1, 13)), "tmin_c": -3.5, "severity": 0.5},
}
CROP = {"hazards": HAZARDS, "ecocrop": {"tabs": [-5, 30], "topt": [5, 20]}}


def _env(days: int = 400, tmean: float = 1.0) -> dict:
    daily = [
        {"date": (date(2010, 1, 1) + timedelta(days=i)).isoformat(), "tmin": tmean - 5, "tmax": tmean + 5,
         "tmean": tmean, "precip": 1.0, "et0": 2.0}
        for i in range(days)
    ]
    return {"daily": daily, "static": {"elevation_m": 800.0, "point_elevation_m": 500.0}}


def _bounds(weather):
    return (0, 30, 90, 150, len(weather) - 1)


def _shifted(weather, offset: float):
    """The previously reviewed 4C.1 behaviour: Tmax and Tmean series moved, Tmin kept."""
    return replace(weather, tmax=[t + offset for t in weather.tmax], tmean=[t + offset for t in weather.tmean])


def _rules_for(key: str, env: dict) -> dict:
    rules = load_rules(location(key))
    if not rules.get("crops"):
        rules = load_provisional_romania_rules(location(key), env)
    return apply_regional_calendars(rules, env, env["agroclimate"])


def _prepared(key: str, drop_point: bool = False, point_at_cell: bool = False) -> dict:
    env = environment(key)
    env["location"] = location(key)
    if drop_point:
        del env["static"]["point_elevation_m"]
    if point_at_cell:
        env["static"]["point_elevation_m"] = env["static"]["elevation_m"]
    env["agroclimate"] = agroclimate_profile(env, env["location"])
    return env


def _result(key: str, env: dict) -> dict:
    _weather_cache.clear()
    result = pipeline.computed_result(make_request(location(key)), "req", env, _rules_for(key, env), evaluate)
    result.pop("generated_at", None)
    return result


# ---------------------------------------------------------------- offset source


def test_offset_is_the_profiles_offset_above_and_below_the_cell():
    below, above = _prepared("brasov"), _prepared("adamclisi")
    assert temperature_offsets(below) == below["agroclimate"]["elevation"]["temperature_offset_c"]
    assert temperature_offsets(below)["central"] == pytest.approx(3.128, abs=1e-3)  # field 481 m below its cell
    assert temperature_offsets(above)["central"] == pytest.approx(-0.321, abs=1e-3)  # field 49 m above its cell


def test_zero_difference_gives_zero_offset_and_unknown_elevation_gives_none():
    assert temperature_offsets({"static": {"elevation_m": 300.0, "point_elevation_m": 300.0}})["central"] == 0
    assert temperature_offsets({"static": {"elevation_m": 300.0}}) is None
    assert temperature_offsets({"static": {"point_elevation_m": 300.0}}) is None
    assert temperature_offsets({}) is None


# ---------------------------------------------------------------- the weather series stays at the grid cell


def test_weather_series_is_the_grid_cell_record_and_internally_consistent():
    for key in _points():
        weather = build_weather(environment(key), 45.0, 0.0)
        assert all(lo <= mid <= hi for lo, mid, hi in zip(weather.tmin, weather.tmean, weather.tmax)), key


# ---------------------------------------------------------------- the offset at the consumers


@pytest.mark.parametrize("offset", [3.0, -2.0])
def test_offset_reaches_heat_maturity_and_ecocrop_only(offset):
    weather = build_weather(_env(), 45.0, 0.0)
    months = [1] * len(weather)
    plain = scoring.hazards(weather, months, CROP, _bounds(weather))
    moved = scoring.hazards(weather, months, CROP, _bounds(weather), offset)
    for name in ("seedling_frost", "flowering_frost", "winterkill"):
        assert moved[name] == plain[name], name
    assert (moved["heat"]["value"] > plain["heat"]["value"]) == (offset > 0)
    assert (moved["maturity"]["value"] > plain["maturity"]["value"]) == (offset > 0)
    _, mean = scoring.temperature_suitability(weather, CROP, _bounds(weather))
    _, moved_mean = scoring.temperature_suitability(weather, CROP, _bounds(weather), offset)
    assert moved_mean == pytest.approx(mean + offset)


@pytest.mark.parametrize("offset", [3.128, -0.321, 0.0])
def test_consumer_offset_equals_the_reviewed_shifted_series(offset):
    weather = build_weather(environment("brasov"), 45.65, 0.0)
    months = [(weather.start + timedelta(days=i)).month for i in range(len(weather))]
    bounds = (3000, 3030, 3090, 3150, 3200)
    crop = {"hazards": {**HAZARDS, "heat": {"stages": ["mid", "late"], "tmax_c": 30.0, "severe_days": 12}},
            "ecocrop": {"tabs": [4, 32], "topt": [15, 25]}}
    reviewed = _shifted(weather, offset)
    assert scoring.hazards(weather, months, crop, bounds, offset) == scoring.hazards(reviewed, months, crop, bounds)
    suit, mean = scoring.temperature_suitability(weather, crop, bounds, offset)
    old_suit, old_mean = scoring.temperature_suitability(reviewed, crop, bounds)
    assert suit == pytest.approx(old_suit) and mean == pytest.approx(old_mean)


def test_zero_offset_is_identical_to_no_offset():
    weather = build_weather(_env(), 45.0, 0.0)
    months = [1] * len(weather)
    assert scoring.hazards(weather, months, CROP, _bounds(weather), 0.0) == scoring.hazards(weather, months, CROP, _bounds(weather))


# ---------------------------------------------------------------- engine integration (offline fixtures)


@pytest.fixture(scope="module")
def runs():
    corrected = _prepared("brasov")
    raw_daily = copy.deepcopy(corrected["daily"])
    calendars_before = _rules_for("brasov", corrected)
    result = _result("brasov", corrected)
    cached = [entry.weather for entry in _weather_cache.values() if entry.environment is corrected]
    return {
        "env": corrected,
        "raw_daily": raw_daily,
        "calendars_before": calendars_before,
        "cached_weather": cached,
        "corrected": result,
        "unknown": _result("brasov", _prepared("brasov", drop_point=True)),
        "at_cell": _result("brasov", _prepared("brasov", point_at_cell=True)),
        "above": _result("adamclisi", _prepared("adamclisi")),
    }


def test_engine_replays_the_unmodified_grid_cell_weather(runs):
    env = runs["env"]
    assert runs["cached_weather"]
    for weather in runs["cached_weather"]:
        assert weather == build_weather(env, env["location"]["latitude"], env["static"]["elevation_m"])


def test_evaluation_does_not_rewrite_the_weather_or_correct_the_calendars_twice(runs):
    env = runs["env"]
    assert env["daily"] == runs["raw_daily"]
    assert agroclimate_profile(env, env["location"]) == env["agroclimate"]
    assert _rules_for("brasov", env) == runs["calendars_before"]


def test_results_state_the_offset_and_the_frost_limitation(runs):
    text = " ".join(runs["corrected"]["assumptions"])
    assert "grid cell's elevation (1048 m) to the field's (567 m) by +3.13 °C" in text
    assert "Frost and winterkill use the grid cell's daily minimum" in text
    assert "by -0.32 °C" in " ".join(runs["above"]["assumptions"])
    for name in ("unknown", "at_cell"):
        assert not any("Heat stress, maize maturity" in a for a in runs[name]["assumptions"]), name


def test_the_offset_changes_brasov_plans_only_where_elevation_is_known(runs):
    def plans(result):
        return [(p["label"], p["scores"], [s["crop_id"] for s in p["steps"]]) for p in result["plans"]]

    assert runs["corrected"]["plans"] and plans(runs["corrected"]) != plans(runs["unknown"])
    assert plans(runs["at_cell"]) == plans(runs["unknown"])


def test_results_keep_the_contract_and_survival_mode_replay(runs):
    for name in ("corrected", "unknown", "at_cell", "above"):
        result = runs[name]
        stamped = dict(result, generated_at="2026-11-21T00:00:00Z")  # removed by _result for comparisons
        assert validate("recommendation-result", stamped) == [], name
        assert len(result["plans"]) == 3, name
        for plan in result["plans"]:
            assert plan["replay"], name


def test_climate_context_stays_the_grid_cell_record(runs):
    env = runs["env"]
    stripped = copy.deepcopy(env)
    del stripped["static"]["point_elevation_m"]
    assert climate_context(env, env["location"]) == climate_context(stripped, env["location"])


@pytest.mark.parametrize("key", ["baragan_fixture", "fundulea"])
def test_plains_with_negligible_offsets_keep_their_plans(key):
    corrected = _result(key, _prepared(key))
    unknown = _result(key, _prepared(key, drop_point=True))
    plans = lambda r: [(p["label"], [s["crop_id"] for s in p["steps"]], p["confidence"]) for p in r["plans"]]  # noqa: E731
    assert plans(corrected) == plans(unknown)
    assert json.dumps(corrected["plans"][0]["economics"]) == json.dumps(unknown["plans"][0]["economics"])
