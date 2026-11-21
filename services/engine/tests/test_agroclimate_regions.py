"""Agroclimatic profile on real data for 17 Romanian locations, and pipeline integration.

Data: `tests/fixtures/agroclimate_points.json.gz` (NASA POWER daily 2005–2025 for the grid
cell of each point, SRTM point elevation), built by `tools/build_agroclimate_ro.py`.

Three kinds of checks, kept apart:
* software regression — the expected descriptors below were recorded from the code on
  2026-11-17 and only detect unintended changes;
* physical consistency — relations any temperature classification must respect (higher and
  more northern points are cooler); they are not evidence that classes or thresholds are
  agronomically right;
* behaviour preservation — attaching the profile changes no recommendation output.

None of these tests validates crop calendars, crop suitability or the classification
against independent agronomic evidence.
"""

from __future__ import annotations

import copy
import gzip
import json
import os
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import pytest

from fieldshift import data_service, pipeline
from fieldshift.evaluator import agroclimate, core, evaluate, load_rules
from fieldshift.evaluator.agroclimate import agroclimate_profile, load_baseline, load_config
from fieldshift.evaluator.rules import load_provisional_romania_rules
from fieldshift.geography import _point_in_romania

FIXTURES = Path(__file__).resolve().parent / "fixtures"
POINTS_FILE = FIXTURES / "agroclimate_points.json.gz"
SOUTH_FILE = FIXTURES / "environment-ro-south.json"


@lru_cache(maxsize=1)
def _points() -> dict:
    payload = json.loads(gzip.decompress(POINTS_FILE.read_bytes()))
    return {point["key"]: point for point in payload["points"]}


def environment(key: str) -> dict:
    point = _points()[key]
    start = date.fromisoformat(point["start"])
    daily = [
        {"date": (start + timedelta(days=i)).isoformat(), **{f: point[f][i] for f in ("tmin", "tmax", "tmean", "precip", "et0")}}
        for i in range(point["days"])
    ]
    static = {"elevation_m": point["cell_elevation_m"], "point_elevation_m": point["point_elevation_m"]}
    if point["slope_pct"] is not None:
        static["slope_pct"] = point["slope_pct"]
    return {"daily": daily, "static": static, "sources": [{"id": "nasa-power", "title": "NASA POWER Daily API"}]}


def location(key: str) -> dict:
    point = _points()[key]
    return {"latitude": point["latitude"], "longitude": point["longitude"]}


@lru_cache(maxsize=None)
def profile(key: str) -> dict:
    return agroclimate_profile(environment(key), location(key))


def median(key: str, name: str) -> float:
    return profile(key)["indicators"][name]["median"]


# ---------------------------------------------------------------- fixture and baseline integrity


def test_fixture_covers_seventeen_romanian_locations_with_full_records():
    points = _points()
    assert len(points) == 17
    for key, point in points.items():
        assert _point_in_romania(point["longitude"], point["latitude"]), key
        assert point["start"] == "2005-01-01" and point["days"] == 7670, key
        assert point["point_elevation_m"] is not None and point["cell_elevation_m"] is not None, key
        assert profile(key)["years"]["usable"] == 21, key


def test_fixture_matches_the_existing_baragan_power_fixture():
    # Same NASA POWER cell and period as tests/fixtures/environment-ro-south.json: the
    # builder must reproduce the provider values the existing fixture holds.
    south = json.loads(SOUTH_FILE.read_text(encoding="utf-8"))
    point = _points()["baragan_fixture"]
    assert point["cell_elevation_m"] == south["static"]["elevation_m"]
    for i in (0, 1000, 5000, 7669):
        values = south["daily"][i]["values"]
        assert point["tmin"][i] == pytest.approx(values["T2M_MIN"], abs=0.006)
        assert point["tmax"][i] == pytest.approx(values["T2M_MAX"], abs=0.006)
        assert point["precip"][i] == pytest.approx(values["PRECTOTCORR"], abs=0.006)


def test_baseline_envelope_file_is_consistent_with_the_rules():
    baseline = load_baseline()
    config = load_config()
    assert baseline["config_version"] == config["version"]
    assert len(baseline["cells"]) == 24
    south_boxes = json.loads((agroclimate.RULES_DIR / "ro_south.json").read_text(encoding="utf-8"))["region"]["boxes"]
    for cell in baseline["cells"]:
        assert cell["usable_years"] >= config["data_requirements"]["min_usable_years"]["value"]
        assert _point_in_romania(cell["longitude"], cell["latitude"])
        assert any(b["lat"][0] <= cell["latitude"] <= b["lat"][1] and b["lon"][0] <= cell["longitude"] <= b["lon"][1] for b in south_boxes)
    assert set(baseline["envelope"]) == set(config["thermal_baseline"]["indicators"])
    for name, edges in baseline["envelope"].items():
        assert edges["p10"] <= edges["p50"] <= edges["p90"], name
        assert edges["cells"] == 24, name


# ---------------------------------------------------------------- software regression


EXPECTED = {
    # key: (status, thermal baseline, low temperature, moisture class, rules used today)
    "baragan_fixture": ("transitional", "within", "not_constrained", "semi_arid", "ro-south"),
    "fundulea": ("classified", "within", "not_constrained", "dry_sub_humid", "ro-south"),
    "craiova": ("classified", "within", "not_constrained", "humid", "ro-south"),
    "adamclisi": ("classified", "within", "not_constrained", "semi_arid", "ro-south"),
    "timisoara": ("transitional", "within", "not_constrained", "dry_sub_humid", "ro-romania-provisional-warm"),
    "oradea": ("transitional", "cooler", "not_constrained", "humid", "ro-romania-provisional-warm"),
    "cluj_napoca": ("classified", "cooler", "not_constrained", "humid", "ro-romania-provisional-temperate"),
    "turda": ("classified", "cooler", "not_constrained", "humid", "ro-romania-provisional-temperate"),
    "targu_mures": ("classified", "cooler", "not_constrained", "humid", "ro-romania-provisional-temperate"),
    "iasi": ("classified", "cooler", "not_constrained", "dry_sub_humid", "ro-romania-provisional-warm"),
    "suceava": ("classified", "cooler", "not_constrained", "humid", "ro-romania-provisional-temperate"),
    "brasov": ("classified", "cooler", "not_constrained", "humid", "ro-romania-provisional-cool"),
    "ramnicu_valcea": ("transitional", "cooler", "not_constrained", "humid", "ro-romania-provisional-warm"),
    "vatra_dornei": ("transitional", "cooler", "not_constrained", "humid", "ro-romania-provisional-cool"),
    "ramnicu_sarat": ("classified", "cooler", "not_constrained", "humid", "ro-south"),
    "lipova": ("classified", "cooler", "not_constrained", "humid", "ro-romania-provisional-warm"),
    "danube_delta": ("classified", "within", "not_constrained", "semi_arid", "ro-south"),
}


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_recorded_descriptors_are_unchanged(key):
    found = profile(key)
    d = found["descriptors"]
    assert (
        found["status"],
        d["thermal_baseline"]["value"],
        d["low_temperature"]["value"],
        d["moisture"]["value"],
        found["legacy"]["rules_id"],
    ) == EXPECTED[key]


def test_transitional_points_name_their_reason():
    assert profile("vatra_dornei")["transitional_reasons"] == ["near_low_temperature_threshold"]
    for key in ("baragan_fixture", "timisoara", "oradea", "ramnicu_valcea"):
        assert profile(key)["transitional_reasons"] == ["near_baseline_envelope_edge"], key


def test_reported_rules_are_the_rules_the_engine_actually_uses():
    for key in _points():
        rules = load_rules(location(key))
        if not rules.get("crops"):
            rules = load_provisional_romania_rules(location(key), environment(key))
        assert profile(key)["legacy"]["rules_id"] == rules["region"]["id"], key


# ---------------------------------------------------------------- physical consistency (not validation)


def test_higher_and_more_northern_points_have_less_heat():
    order = ["vatra_dornei", "brasov", "suceava", "cluj_napoca", "iasi", "fundulea"]
    sums = [median(key, "thermal_sum_t5") for key in order]
    assert sums == sorted(sums), dict(zip(order, sums))
    assert median("vatra_dornei", "spring_t10_doy") > median("cluj_napoca", "spring_t10_doy") > median("craiova", "spring_t10_doy")
    assert median("vatra_dornei", "frost_free_days") < median("fundulea", "frost_free_days")
    assert median("vatra_dornei", "autumn_t10_doy") < median("baragan_fixture", "autumn_t10_doy")


def test_dobrogea_and_baragan_are_drier_than_the_north():
    ai = lambda key: profile(key)["descriptors"]["moisture"]["aridity_index"]
    assert ai("adamclisi") < ai("fundulea") < ai("suceava")
    assert ai("baragan_fixture") < ai("cluj_napoca")


def test_southern_plain_points_lie_within_the_baseline_and_northern_ones_outside():
    for key in ("baragan_fixture", "fundulea", "craiova", "adamclisi"):
        assert profile(key)["descriptors"]["thermal_baseline"]["value"] == "within", key
    for key in ("cluj_napoca", "suceava", "brasov", "vatra_dornei"):
        beyond = profile(key)["descriptors"]["thermal_baseline"]["beyond_baseline"]
        assert beyond["thermal_sum_t5"]["value"] > 0 and beyond["spring_t10_doy"]["value"] > 0, key


def test_a_basin_point_below_its_mountain_grid_cell_is_moved_warmer():
    found = profile("brasov")
    assert found["elevation"]["delta_m"] < -400
    assert found["elevation"]["temperature_offset_c"]["central"] > 2.5
    raw = agroclimate.compute_indicators(environment("brasov"), location("brasov")["latitude"])
    assert median("brasov", "thermal_sum_t5") > raw["summary"]["thermal_sum_t5"]["median"]
    low, high = found["indicator_range"]["thermal_sum_t5"]
    assert low < median("brasov", "thermal_sum_t5") < high


def test_rule_box_membership_does_not_decide_the_climate_description():
    # Râmnicu Sărat lies inside the southern Bărăgan box but its climate is cooler than the
    # baseline; the same weather just outside the box gets the same description.
    inside = profile("ramnicu_sarat")
    assert inside["legacy"]["rule_zone"] == "Bărăgan and lower Siret plain"
    assert inside["descriptors"]["thermal_baseline"]["value"] == "cooler"
    moved = agroclimate_profile(environment("ramnicu_sarat"), {"latitude": 45.51, "longitude": 27.06})
    assert moved["legacy"]["rules_id"].startswith("ro-romania-provisional-")
    assert moved["descriptors"] == inside["descriptors"]


def test_missing_point_elevation_on_real_data_is_uncertain_not_guessed():
    env = environment("brasov")
    del env["static"]["point_elevation_m"]
    found = agroclimate_profile(env, location("brasov"))
    assert found["status"] == "uncertain"
    assert found["uncertainty"] == ["point_elevation_unknown"]


def test_short_real_record_is_unclassified():
    env = environment("cluj_napoca")
    env["daily"] = [row for row in env["daily"] if row["date"] >= "2017-01-01"]  # 9 years
    found = agroclimate_profile(env, location("cluj_napoca"))
    assert found["status"] == "unclassified" and found["descriptors"] == {}


# ---------------------------------------------------------------- behaviour preservation


def make_request(point: dict) -> dict:
    return {
        "schema_version": "1.0",
        "location": {"name": "test point", **point},
        "available_from": "2026-10-01",
        "history": [{"crop_id": "maize", "harvest_year": 2026, "source": "typed"}],
        "soil": {"texture": "loamy", "source": "farmer"},
        "constraints": {"irrigated": False, "excluded_crops": []},
        "priorities": {"water": 1, "soil": 1, "climate": 1},
        "crop_count": 3,
    }


def _strip(result: dict) -> dict:
    result = copy.deepcopy(result)
    result.pop("generated_at", None)
    return result


@pytest.mark.parametrize("key", ["baragan_fixture", "cluj_napoca"])
def test_attaching_the_profile_changes_no_recommendation_output(key):
    request = make_request(location(key))
    plain = environment(key)
    with_profile = environment(key)
    with_profile["agroclimate"] = agroclimate_profile(with_profile, request["location"])
    rules = load_rules(request["location"])
    if not rules.get("crops"):
        rules = load_provisional_romania_rules(request["location"], plain)
    before = pipeline.computed_result(request, "req-a", plain, copy.deepcopy(rules), evaluate)
    after = pipeline.computed_result(request, "req-a", with_profile, copy.deepcopy(rules), evaluate)
    assert before["plans"], "the comparison needs real plans"
    assert _strip(before) == _strip(after)
    assert "agroclimate" not in json.dumps(after)


def test_computed_mode_attaches_the_profile_to_the_environment(monkeypatch):
    captured = {}
    env = environment("cluj_napoca")
    env.update({"data_gaps": [], "assumptions": [], "monthly_climate": []})

    def fake_result(request, request_id, environment, rules, evaluate):
        captured["environment"], captured["rules"] = environment, rules
        return {"assumptions": [], "plans": []}

    monkeypatch.setenv("ENGINE_MODE", "computed")
    monkeypatch.setattr(pipeline, "build_environment", lambda request: env)
    monkeypatch.setattr(pipeline, "computed_result", fake_result)
    pipeline._recommend_mode(make_request(location("cluj_napoca")), "req-b")
    attached = captured["environment"]["agroclimate"]
    assert attached["status"] == "classified"
    assert attached["descriptors"]["thermal_baseline"]["value"] == "cooler"
    # The rules are still the current provisional rules, untouched by the profile.
    assert captured["rules"]["region"]["id"] == attached["legacy"]["rules_id"] == "ro-romania-provisional-temperate"


def test_build_environment_reports_the_srtm_point_elevation_separately(monkeypatch):
    power = {
        "elevation_m": 70.0,
        "period": {"start_year": 2024, "end_year": 2024},
        "daily": [{"date": "2024-06-01", "values": {"T2M": 20, "T2M_MIN": 14, "T2M_MAX": 26, "PRECTOTCORR": 1.0}}],
        "sources": [{"id": "nasa-power", "title": "NASA POWER Daily API"}],
        "data_gaps": [],
    }
    monkeypatch.setenv("ENABLE_NASA_POWER", "true")
    monkeypatch.setattr(data_service, "fetch_power", lambda *args: power)
    monkeypatch.setattr(data_service, "fetch_soil", lambda *args: (None, [], ["offline"]))
    monkeypatch.setattr(data_service, "fetch_slope", lambda *args: (2.0, [], []))
    request = {"location": {"latitude": 45.65, "longitude": 25.6}}

    monkeypatch.setattr(data_service.terrain, "point_elevation", lambda lat, lon: 567.04)
    env = data_service.build_environment(request)
    assert env["static"]["point_elevation_m"] == 567.0
    assert env["static"]["elevation_m"] == 70.0
    assert core._elevation(env) == 70.0  # ET0 and the evaluator keep the grid-cell elevation

    monkeypatch.setattr(data_service.terrain, "point_elevation", lambda lat, lon: None)
    env = data_service.build_environment(request)
    assert "point_elevation_m" not in env["static"]
