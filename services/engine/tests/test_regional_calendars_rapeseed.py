"""Regional calendars, crop group 2: winter rapeseed.

Same construction as the winter cereals (thermal time relative to the provisional southern
calendar), with a rapeseed base temperature of 3 °C (assumption; Junk et al. 2024 cite 3 °C
for emergence). Kept apart as in group 1: software correctness, agronomic consistency (not
validation) and integration. Passing these tests does not validate the calendars.
"""

from __future__ import annotations

import copy
from datetime import date

import pytest

from fieldshift import pipeline
from fieldshift.evaluator import evaluate
from fieldshift.evaluator.agroclimate import agroclimate_profile
from fieldshift.evaluator.regional_calendars import (
    apply_regional_calendars,
    doy_of,
    load_baseline,
    load_config,
)
from fieldshift.evaluator.rules import _read, load_provisional_romania_rules, load_rules
from fieldshift.recommender.crop_assessment import assess_crops
from test_agroclimate import daily_env
from test_agroclimate_regions import _points, location, make_request
from test_regional_calendars import WINTER_CEREALS, adapted, cold_environment, crop, current_rules, env_with_location

SOUTH = {c["id"]: c for c in _read("ro_south.json")["crops"]}["winter_rapeseed"]
METHOD = "winter_rapeseed_thermal_time"


def rapeseed(key: str) -> dict:
    return crop(adapted(key), "winter_rapeseed")


# ---------------------------------------------------------------- software correctness


def test_rapeseed_method_uses_its_own_base_temperature_as_an_assumption():
    config = load_config()
    method = config["methods"][METHOD]
    assert config["groups"]["winter_rapeseed"] == {"status": "implemented", "crops": ["winter_rapeseed"], "method": METHOD}
    assert method["base_temperature_c"]["value"] == 3.0
    assert method["base_temperature_c"]["basis"] == "model_assumption"
    assert method["base_temperature_c"]["source_ids"] == ["junk-2024"]
    assert config["methods"]["winter_cereal_thermal_time"]["base_temperature_c"]["value"] == 0.0
    assert all(section["basis"] == "model_assumption" for section in method.values())


def test_rapeseed_baseline_is_built_with_the_rapeseed_base_and_cereals_are_unchanged():
    baseline = load_baseline()
    entry = baseline["crops"]["winter_rapeseed"]
    assert entry["method"] == METHOD and entry["base_temperature_c"] == 3.0
    for key in ("sowing_start", "sowing_optimal_end", "sowing_latest", "harvest_start", "harvest_end"):
        anchor = entry[key]
        assert anchor["cells_reaching"] == 24 and "above 3 °C" in anchor["unit"]
        assert anchor["envelope"]["p10"] - 1 <= doy_of(anchor["baseline_date"]) <= anchor["envelope"]["p90"] + 1, key
    assert entry["sowing_start"]["requirement"] > entry["sowing_optimal_end"]["requirement"] > entry["sowing_latest"]["requirement"]
    assert entry["harvest_start"]["requirement"] < entry["harvest_end"]["requirement"]
    for cereal in WINTER_CEREALS:
        assert baseline["crops"][cereal]["base_temperature_c"] == 0.0
    # Group 1 requirements are unchanged by the rebuild (values recorded on 2026-11-17).
    assert baseline["crops"]["winter_wheat"]["harvest_start"]["requirement"] == 1803.9
    assert baseline["crops"]["winter_wheat"]["sowing_start"]["requirement"] == 637.9


def test_evidence_records_the_base_temperature_and_rapeseed_sources():
    evidence = rapeseed("cluj_napoca")["regional_calendar"]
    assert evidence["method"] == METHOD and evidence["base_temperature_c"] == 3.0
    assert "junk-2024" in evidence["source_ids"] and "porter-gawith-1999" not in evidence["source_ids"]
    wheat = crop(adapted("cluj_napoca"), "winter_wheat")["regional_calendar"]
    assert wheat["base_temperature_c"] == 0.0 and "junk-2024" not in wheat["source_ids"]


# ---------------------------------------------------------------- agronomic consistency (not validation)


@pytest.mark.parametrize("key", ["baragan_fixture", "fundulea", "craiova", "adamclisi", "timisoara", "lipova"])
def test_southern_and_western_plain_rapeseed_calendar_is_unchanged(key):
    found = rapeseed(key)
    assert found["sowing"] == SOUTH["sowing"] and found["harvest"] == SOUTH["harvest"]


def test_rapeseed_windows_are_ordered_and_suitable_at_every_location():
    for key in _points():
        found = rapeseed(key)
        sow, harvest = found["sowing"], found["harvest"]
        assert doy_of(sow["start"]) <= doy_of(sow["optimal_end"]) <= doy_of(sow["latest"]), key
        assert doy_of(sow["optimal_end"]) - doy_of(sow["start"]) + 1 >= 5, key
        assert doy_of(harvest["start"]) <= doy_of(harvest["end"]), key
        # Harvested before the next autumn's sowing window opens.
        assert doy_of(harvest["start"]) < doy_of(sow["start"]), key
        assert "climate_unsuitable" not in found, key


def test_cooler_locations_sow_rapeseed_earlier_and_harvest_it_later():
    order = ["fundulea", "iasi", "turda", "cluj_napoca", "suceava", "brasov", "vatra_dornei"]
    shifts = [rapeseed(k)["regional_calendar"]["shift_days"] for k in order]
    harvest = [s["harvest_start"] for s in shifts]
    assert harvest == sorted(harvest), dict(zip(order, harvest))
    assert all(s["sowing_start"] <= 0 for s in shifts)
    assert shifts[-1]["sowing_start"] < shifts[1]["sowing_start"] < shifts[0]["sowing_start"] + 1


def test_recorded_rapeseed_windows_by_region():
    # Software regression of the model output (2026-11-19), not a validated calendar.
    expected = {
        "cluj_napoca": ({"start": "08-14", "optimal_end": "09-01", "latest": "09-12"}, ("06-29", "07-17")),
        "turda": ({"start": "08-17", "optimal_end": "09-05", "latest": "09-15"}, ("06-28", "07-14")),
        "iasi": ({"start": "08-18", "optimal_end": "09-05", "latest": "09-15"}, ("06-24", "07-10")),
        "suceava": ({"start": "08-12", "optimal_end": "08-31", "latest": "09-12"}, ("07-02", "07-19")),
        "brasov": ({"start": "08-12", "optimal_end": "08-31", "latest": "09-12"}, ("07-09", "07-27")),
        "vatra_dornei": ({"start": "07-26", "optimal_end": "08-16", "latest": "08-27"}, ("07-25", "08-15")),
        "danube_delta": ({"start": "08-29", "optimal_end": "09-15", "latest": "09-25"}, ("06-20", "07-05")),
    }
    for key, (sowing, (h_start, h_end)) in expected.items():
        found = rapeseed(key)
        assert found["sowing"] == sowing, key
        assert (found["harvest"]["start"], found["harvest"]["end"]) == (h_start, h_end), key


def test_cool_band_rapeseed_harvest_defect_is_corrected():
    # The provisional cool band sowed rapeseed from 25 July and harvested it from 20 May.
    for key in ("brasov", "vatra_dornei"):
        legacy = crop(current_rules(key), "winter_rapeseed")
        assert legacy["harvest"]["start"] == "05-20" and legacy["sowing"]["start"] == "07-25"
        found = rapeseed(key)
        assert doy_of(found["harvest"]["start"]) > doy_of(SOUTH["harvest"]["start"])
    assert doy_of(rapeseed("brasov")["sowing"]["start"]) > doy_of("07-25")


def test_assumptions_name_each_base_temperature():
    cluj = adapted("cluj_napoca")["assumptions"]
    assert any("winter rapeseed are adapted" in a and "above 3 °C" in a for a in cluj)
    assert any("winter wheat are adapted" in a and "above 0 °C" in a for a in cluj)
    baragan = adapted("baragan_fixture")["assumptions"]
    assert any("winter rapeseed were compared" in a and "above 3 °C" in a for a in baragan)


# ---------------------------------------------------------------- frost, missing data, transitional


def _frost_climate(july: float):
    def climate(day):
        if day.month in (10, 11, 12, 1, 2, 3):
            return -4.0  # frost on every day of the cold half-year
        return {4: 10.0, 5: 15.0, 6: 19.0, 7: july, 8: 20.0, 9: 15.0}[day.month]

    return climate


def _rules_for(env: dict) -> dict:
    return apply_regional_calendars(load_provisional_romania_rules(env["location"], env), env, agroclimate_profile(env, env["location"]))


def test_rapeseed_overwintering_frost_does_not_make_it_unsuitable():
    env = daily_env(years=12, tmean=_frost_climate(21.0), cell_m=400, point_m=400)
    env["location"] = {"latitude": 47.0, "longitude": 24.0}
    found = crop(_rules_for(env), "winter_rapeseed")
    assert "climate_unsuitable" not in found
    assert found["regional_calendar"]["maturity_before_autumn_frost_share"] == 1.0


def test_frost_before_maturity_makes_rapeseed_unsuitable():
    # A frosty July: rapeseed would mature only in August, after that frost.
    env = daily_env(years=12, tmean=_frost_climate(3.0), cell_m=400, point_m=400)
    env["location"] = {"latitude": 47.0, "longitude": 24.0}
    found = crop(_rules_for(env), "winter_rapeseed")
    assert "climatically unsuitable" in found["climate_unsuitable"]
    assert found["regional_calendar"]["maturity_before_autumn_frost_share"] == 0.0


def test_too_cold_a_climate_makes_rapeseed_unsuitable_in_plans_and_the_crop_screen():
    env = cold_environment()
    rules = apply_regional_calendars(current_rules("vatra_dornei"), env, agroclimate_profile(env, location("vatra_dornei")))
    found = crop(rules, "winter_rapeseed")
    assert "climatically unsuitable" in found["climate_unsuitable"]
    assert found["sowing"] == SOUTH["sowing"] and found["harvest"] == SOUTH["harvest"]  # never a mixed window
    request = make_request(location("vatra_dornei"))
    outcome = evaluate(["pea", "winter_rapeseed", "potato"], request, env, rules)
    assert outcome["feasibility"] == "infeasible"
    assert any("Winter rapeseed is climatically unsuitable" in v for v in outcome["violations"])
    screen = assess_crops({**request, "assessment_crops": ["winter_rapeseed"]}, env, rules, evaluate)
    assert screen["selected"][0]["status"] == "not_recommended"


def test_unclassified_location_restores_the_southern_rapeseed_calendar():
    rules = apply_regional_calendars(current_rules("brasov"), env_with_location("brasov"), {"status": "unclassified"})
    found = crop(rules, "winter_rapeseed")
    assert found["sowing"] == SOUTH["sowing"] and found["harvest"] == SOUTH["harvest"]
    assert any("winter rapeseed" in gap and "Too little usable weather" in gap for gap in rules["data_gaps"])


def test_missing_field_elevation_uses_the_grid_cell_for_rapeseed_too():
    env = env_with_location("brasov")
    del env["static"]["point_elevation_m"]
    rules = apply_regional_calendars(current_rules("brasov"), env, agroclimate_profile(env, location("brasov")))
    found = crop(rules, "winter_rapeseed")["regional_calendar"]
    assert found["shift_range_days"] == {}
    assert found["shift_days"]["harvest_start"] > rapeseed("brasov")["regional_calendar"]["shift_days"]["harvest_start"]
    assert any("field elevation is unknown" in gap and "winter rapeseed" in gap for gap in rules["data_gaps"])


def test_transitional_and_elevation_uncertain_locations_disclose_it():
    for key in ("vatra_dornei", "brasov"):
        assert any("near an agroclimatic boundary" in gap for gap in adapted(key)["data_gaps"]), key
    low, high = rapeseed("brasov")["regional_calendar"]["shift_range_days"]["harvest_start"]
    assert high > low


# ---------------------------------------------------------------- interaction with the cereal calendars


def test_rapeseed_after_wheat_follows_both_adapted_calendars():
    request = make_request(location("cluj_napoca"))
    outcome = evaluate(["winter_wheat", "winter_rapeseed", "pea"], request, env_with_location("cluj_napoca"), adapted("cluj_napoca"))
    wheat, rape = outcome["calendar"][0], outcome["calendar"][1]
    wheat_end = date.fromisoformat(wheat["harvest_window"]["end"])
    rape_start = date.fromisoformat(rape["sowing_window"]["start"])
    assert (rape_start - wheat_end).days >= 7  # turnaround after the adapted wheat harvest
    assert rape_start.year == wheat_end.year  # Cluj: rapeseed still fits after wheat in the same summer
    # Vatra Dornei: wheat (harvest to 26 August) ends after the rapeseed optimal window (16 August).
    vatra = evaluate(["winter_wheat", "winter_rapeseed", "pea"], make_request(location("vatra_dornei")), env_with_location("vatra_dornei"), adapted("vatra_dornei"))
    v_wheat_end = date.fromisoformat(vatra["calendar"][0]["harvest_window"]["end"])
    v_rape_start = date.fromisoformat(vatra["calendar"][1]["sowing_window"]["start"])
    assert v_rape_start > v_wheat_end
    assert any("winter rapeseed" in w["message"].lower() and ("after its optimal window" in w["message"] or "months" in w["message"]) for w in vatra["warnings"])


# ---------------------------------------------------------------- integration


def test_southern_recommendations_are_unchanged_by_the_rapeseed_group():
    key = "baragan_fixture"
    request = make_request(location(key))
    request["preferred_crop"] = "winter_rapeseed"
    env = env_with_location(key)
    group1 = copy.deepcopy(adapted(key))
    legacy = crop(load_rules(location(key)), "winter_rapeseed")
    group1["crops"] = [copy.deepcopy(legacy) if c["id"] == "winter_rapeseed" else c for c in group1["crops"]]
    before = pipeline.computed_result(request, "r", env, group1, evaluate)
    after = pipeline.computed_result(request, "r", env, copy.deepcopy(adapted(key)), evaluate)
    assert [[s["crop_id"] for s in p["steps"]] for p in before["plans"]] == [[s["crop_id"] for s in p["steps"]] for p in after["plans"]]
    for old, new in zip(before["plans"], after["plans"]):
        assert old["scores"] == new["scores"] and old["confidence"] == new["confidence"]
        assert old.get("economics") == new.get("economics")
        assert [(s["sowing_window"], s["harvest_window"]) for s in old["steps"]] == [(s["sowing_window"], s["harvest_window"]) for s in new["steps"]]


def test_computed_mode_uses_the_adapted_rapeseed_calendar_end_to_end(monkeypatch):
    env = env_with_location("cluj_napoca")
    env.update({"data_gaps": [], "assumptions": [], "monthly_climate": []})
    monkeypatch.setenv("ENGINE_MODE", "computed")
    monkeypatch.setattr(pipeline, "build_environment", lambda request: copy.deepcopy(env))
    request = make_request(location("cluj_napoca"))
    request["preferred_crop"] = "winter_rapeseed"
    result = pipeline._recommend_mode(request, "req-rape")
    steps = [s for p in result["plans"] for s in p["steps"] if s["crop_id"] == "winter_rapeseed"]
    assert steps, "the preferred crop should appear in a plan"
    assert all(s["harvest_window"]["end"][5:] == "07-17" for s in steps)
    assert {p["confidence"] for p in result["plans"]} == {"low"}  # confidence unchanged in M3
    assert result["climate_context"]["years"] and all("economics" in p for p in result["plans"])
